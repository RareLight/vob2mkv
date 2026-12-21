"""Prepare a separate listening MKV from a clock-corrected DVD archive."""
import argparse
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from .analysis import RecoveryError
from .diagnostics import audio_options, origin_ms
from .remux import destination, preflight, staging
from .discovery import digest
from .evidence import spool
from .review import event, finish_derivative
from .summary import count, heading, row

from .audio_repair import align_frames, detect, edited_samples, prepare, RATE, FRAME


def ffmpeg(*args):
    return ["ffmpeg", "-nostdin", "-n", "-v", "error", *map(str, args)]


def decode(src, folder, name, channels, strict, codec, rate):
    # The tee muxer records the exact PCM frame positions and timing from the
    # same decode. Corrupt packets can leave holes, even in the tolerant pass.
    options = audio_options([{"codec_type": "audio", "codec_name": codec}]) if strict else []
    if strict and not options:
        options = ["-err_detect", "crccheck+explode"]
    if codec == "ac3":
        options.extend(["-drc_scale", "0"])
    # Do not fail merely because many frames failed to decode (exit 69).
    # Both ledgers still have to pass the byte, timestamp and sample checks.
    cmd = ffmpeg("-copyts", "-max_error_rate", "1", *options, "-i", src, "-map", "0:a:0",
                 "-c:a", "pcm_f32le", "-f", "tee",
                 f"[f=f32le]{name}.pcm|[f=framecrc]{name}.crc")
    with tempfile.TemporaryFile() as errors:
        result = subprocess.run(cmd, cwd=folder, stderr=errors, timeout=7200)
        if result.returncode:
            errors.seek(0)
            raise RecoveryError(f"{name} decode failed: {errors.read(512).decode(errors='replace')}")
    offsets = {}
    size = 0
    time_base = False
    previous = None
    with (folder / f"{name}.crc").open() as log:
        for line in log:
            if line.startswith("#"):
                if line.startswith("#tb"):
                    time_base = line.strip().split()[-1] == f"1/{rate}"
                    if not time_base:
                        raise RecoveryError("Unexpected PCM time base")
                continue
            _, _, pts, length, count, *_ = line.split(",")
            if (not time_base or int(length) <= 0 or int(count) != int(length)*channels*4
                    or (previous is not None and int(pts) <= previous)):
                raise RecoveryError("Unexpected decoded audio frame layout")
            previous = int(pts)
            offsets[previous] = (size, int(length))
            size += int(count)
    if not time_base or (folder / f"{name}.pcm").stat().st_size != size:
        raise RecoveryError(f"Incomplete {name} audio")
    return offsets


def video_hash(path):
    cmd = ["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries",
           "packet=pts_time,dts_time,data_hash", "-show_data_hash", "sha256",
           "-of", "compact=p=0:nk=1", str(path)]
    digest = hashlib.sha256()
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        count = 0
        for line in proc.stdout:
            count += line.count(b"SHA256:")
            digest.update(line)
        if proc.wait() or not count:
            raise RecoveryError("Unable to verify video")
    return digest.hexdigest()


def audio_storage(samples, channels, bits, packets):
    # Strict, tolerant and aligned float PCM, prepared integer PCM, two
    # frame ledgers and an uncompressed estimate for the FLAC track.
    raw = samples * channels
    return raw * (bits // 8), raw * (12 + bits // 8) + 192 * packets


def subtitle_hash(path):
    """Hash subtitle packets separately so interleaving cannot mask track changes."""
    streams = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "s", "-show_streams", "-show_data_hash",
        "sha256", "-of", "json", str(path)], timeout=90))["streams"]
    result = []
    for i, stream in enumerate(streams):
        cmd = ["ffprobe", "-v", "error", "-select_streams", f"s:{i}", "-show_entries",
               "packet=pts_time,data_hash", "-show_data_hash", "sha256", "-of", "compact", str(path)]
        sha = hashlib.sha256()
        with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
            for line in proc.stdout:
                sha.update(line)
            if proc.wait():
                raise RecoveryError("Failed to verify playback subtitles")
        result.append((stream["codec_name"], stream.get("extradata_hash"), sha.digest()))
    return result


def encode_audio(src, dst, bits, rate, channels, layout, first):
    folder = dst.parent
    fmt = f"s{bits}le"
    sound = folder / "prepared.raw"
    raw = ["-ar", rate, "-ac", channels]
    if layout and layout != "unknown":
        raw.extend(["-channel_layout", layout])
    filters = ["-af", "aresample=osf=s16:dither_method=triangular"] if bits == 16 else []
    subprocess.run(ffmpeg("-f", "f32le", *raw, "-i", folder / "aligned.pcm",
                          *filters, "-f", fmt, sound), check=True, timeout=7200)
    subprocess.run(ffmpeg("-copyts", "-i", src, "-f", fmt, *raw, "-i", sound,
                          "-map", "0:v", "-map", "1:a", "-map", "0:s?", "-map_metadata:s:a:0", "0:s:a:0",
                          "-c:v", "copy", "-c:s", "copy", "-c:a", "flac",
                          "-af", f"asetpts=PTS+{first}", dst), check=True, timeout=7200)
    return sound


def verify_playback(src, dst, sound, bits, rate, channels, layout, times, lengths):
    fmt = f"s{bits}le"
    ms = rate//1000
    output_audio = json.loads(subprocess.check_output(["ffprobe","-v","error","-select_streams","a:0",
                             "-show_streams","-of","json",str(dst)]))["streams"][0]
    if (output_audio.get("codec_name") != "flac" or int(output_audio.get("bits_per_raw_sample", 0)) != bits
            or output_audio["channels"] != channels or int(output_audio["sample_rate"]) != rate
            or output_audio.get("time_base") != "1/1000"
            or (channels > 2 and output_audio.get("channel_layout") != layout)):
        raise RecoveryError("Audio channel layout, sample rate or time base changed")
    if video_hash(src) != video_hash(dst):
        raise RecoveryError("Playback video payload or timestamps changed")
    if subtitle_hash(src) != subtitle_hash(dst):
        raise RecoveryError("Playback subtitle payload or timestamps changed")
    count = (sound.parent/"aligned.pcm").stat().st_size // (4*channels)
    if sound.stat().st_size != count*channels*(bits//8):
        raise RecoveryError("Prepared audio sample count changed")
    with sound.open("rb") as pcm:
        digest = hashlib.sha256()
        for block in iter(lambda: pcm.read(1024**2), b""):
            digest.update(block)
    decoded = subprocess.check_output(ffmpeg("-xerror", "-i", dst, "-map", "0:a",
                                             "-c:a", f"pcm_{fmt}", "-f", "hash", "-"), timeout=7200)
    if decoded.strip() != b"SHA256=" + digest.hexdigest().encode():
        raise RecoveryError("FLAC samples changed during encoding")
    # Matroska rounds timestamps to milliseconds. Count actual FLAC samples
    # independently of those timestamps so rounding cannot accumulate as drift.
    frames = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
        "frame=pts,nb_samples", "-of", "csv=p=0", str(dst)], text=True, timeout=7200)
    expected = previous_end = times[0]
    for line in frames.splitlines():
        pts, samples = map(int, line.split(","))
        start = pts * ms
        if samples <= 0 or abs(start - expected) > ms or abs(start - previous_end) > ms:
            raise RecoveryError("Playback audio timing mismatch")
        previous_end = start + samples
        expected += samples
    if expected - times[0] != count or not count:
        raise RecoveryError("Incomplete playback audio timing scan")
    if abs(previous_end - times[-1] - lengths[times[-1]]) > 2*ms:
        raise RecoveryError("Playback audio duration changed")
    return count, digest.hexdigest()


def convert(src, dst, bits):
    info = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-show_format",
                                               "-of", "json", str(src)]))
    streams = info["streams"]
    audio = [s for s in streams if s["codec_type"] == "audio"]
    if len(audio) != 1 or len([s for s in streams if s["codec_type"] == "video"]) != 1:
        raise RecoveryError("Expected one video and one audio track")
    track = audio[0]
    codec, channels = track["codec_name"], track["channels"]
    rate = int(track["sample_rate"])
    ms = rate//1000
    if (codec not in ("ac3", "mp2", "mp3", "pcm_s16be", "pcm_s16le", "pcm_s24be", "pcm_s24le")
            or rate not in (48000,96000) or not 1 <= channels <= 8
            or track["time_base"] != "1/1000" or sys.byteorder != "little"):
        raise RecoveryError("Expected DVD AC-3, MPEG audio or linear PCM in MKV")
    layout = track.get("channel_layout") or track.get("tags", {}).get("DVD_CHANNEL_LAYOUT")
    if channels > 2 and layout in (None, "unknown"):
        raise RecoveryError("Cannot infer multichannel speaker order")
    probe = ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
             "packet=pts,duration", "-of", "csv=p=0"]
    packets = subprocess.check_output(probe + [str(src)], text=True).splitlines()
    times = [int(p.split(",")[0]) * ms for p in packets]
    if not times or any(b < a or (a == b and not codec.startswith("pcm")) for a,b in zip(times, times[1:])):
        raise RecoveryError("Missing or overlapping audio timestamps")
    folder = dst.parent
    last = packets[-1].split(",")[1]
    tail = int(last)*ms if last.isdigit() else FRAME
    samples = max(times[-1] - times[0] + tail, len(times) * (FRAME if codec == "ac3" else 1))
    encoded, scratch = audio_storage(samples, channels, bits, len(times))
    preflight([(dst, [])], False, {dst: src.stat().st_size + encoded}, [(folder, scratch)])
    clean = decode(src, folder, "strict", channels, True, codec, rate)
    alt = decode(src, folder, "fallback", channels, False, codec, rate)
    times, lengths = align_frames(times, clean, alt, codec, rate)
    bridges, overlaps, edits = [], [], []
    kept, mutes, joins = prepare(folder, times, channels, {t:v[0] for t,v in clean.items()},
                                 {t:v[0] for t,v in alt.items()}, lengths, bridges, rate,
                                 overlaps if codec.startswith("pcm") else None, edits)
    sound = encode_audio(src, dst, bits, rate, channels, layout, times[0])
    sample_count, pcm_sha = verify_playback(src, dst, sound, bits, rate, channels,
                                            layout, times, lengths)
    origin = origin_ms(info)
    for intervals in (bridges, overlaps, mutes):
        for item in intervals:
            for key in ("start_ms", "end_ms"):
                item[key] = max(0, item[key]-origin)
    joins = [max(0, j-origin) for j in joins]
    timeline = [event("interpolation", b["start_ms"]/1000, **b) for b in bridges]
    timeline += [event("pcm_overlap", b["start_ms"]/1000, **b) for b in overlaps]
    timeline += [event("silence", b["start_ms"]/1000, **b) for b in mutes]
    timeline += [event("smoothed_join", t/1000) for t in joins]
    affected, per_channel = edited_samples(edits, channels)
    return {"sample_edits": [asdict(edit) for edit in edits], "edited_samples": affected,
            "edited_samples_by_channel": per_channel, "archive": str(src), "timeline": sorted(timeline, key=lambda x: x["seconds"]),
            "interpolations": bridges, "sample_rate": rate, "channels": channels, "file": dst.name, "bits": bits, "start_ms": max(0, times[0] // ms - origin), "origin_ms": origin,
            "strict_rejected_frames": len(times)-len(clean),
            "undecodable_frames": len(set(times)-set(clean)-set(alt)),
            "retained_suspect_samples": kept, "mutes": mutes,
            "silence_ms": sum(m["end_ms"] - m["start_ms"] for m in mutes),
            "smoothed_joins_ms": joins,
            "sample_count": sample_count, "video_verified": True, "subtitles_verified": True,
            "pcm_verified": True, "pcm_sha256": pcm_sha}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", nargs="?", help="MKV name beside the archive or explicit path")
    parser.add_argument("--bits", type=int, choices=(16, 24), default=16,
                        help="FLAC bit depth (default: %(default)s)")
    args = parser.parse_args()
    src = args.archive.resolve()
    dst = destination(args.output or src.stem + ".playback.mkv", src.parent)
    report = dst.with_suffix(".report.json")
    if src.suffix.lower() != ".mkv" or dst.suffix.lower() != ".mkv":
        parser.error("Use MKV paths")
    manifest = dst.with_suffix(".sha256")
    if dst.exists() or report.exists() or manifest.exists():
        parser.error("Playback file or report already exists")
    try:
        baseline = digest(src, False).hex()
        with spool(), staging([(dst, []), (report, []), (manifest, [])]) as (output, sidecar, receipt):
            result = convert(src, output, args.bits)
            overlaps = sum(e["kind"] == "pcm_overlap" for e in result["timeline"])
            finish_derivative(src, baseline, dst, result, output, sidecar, receipt)
        print(f"Created {dst}. Verified video, audio samples and timing.")
        heading(f"{args.bits}-bit FLAC listening copy, archive unchanged")
        row("Strict decoding", f"rejected {count(result['strict_rejected_frames'], 'audio frame')}, "
              f"{result['undecodable_frames']:,} undecodable on both attempts.")
        row("Audio edits", f"{count(len(result['interpolations']), 'interpolation')}, "
              f"{count(len(result['mutes']), 'muted interval')} ({result['silence_ms']:,.2f} ms silence)")
        row("Transitions", f"{count(len(result['smoothed_joins_ms']), 'smoothed join')}, "
              + count(overlaps, "PCM crossfade"))
        return 0
    except (RecoveryError, subprocess.SubprocessError, ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
