"""Prepare a separate listening MKV from a clock-corrected DVD archive."""
import argparse
from array import array
import hashlib
import json
import math
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile

from .analysis import RecoveryError
from .diagnostics import audio_options, origin_ms
from .remux import destination, preflight, staging
from .fixity import write_manifest
from .discovery import digest
from .evidence import spool, write_json
from .review import event, inherit_timeline
from .summary import count

RATE = 48000
FRAME = 1536  # 32 ms AC-3
MS = RATE // 1000
WINDOW = 4 * MS


def features(samples):
    # First differences emphasize abrupt changes and high-frequency energy.
    changes = [x - y for x, y in zip(samples[1:], samples)]
    return (max(map(abs, changes)),
            math.sqrt(sum(v*v for v in changes) / len(changes)),
            math.sqrt(sum(v*v for v in samples) / len(samples)))


def detect(samples, neighbors, channels):
    """Return suspect sample ranges only within a rejected, decodable frame."""
    length = len(samples)//channels
    flagged = set()
    for channel in range(channels):
        data = samples[channel::channels]
        baseline = [features(n[channel::channels]) for n in neighbors]
        # Require both an absolute level and a large jump from nearby sound.
        peak, hf, rms = (map(statistics.median, zip(*baseline)) if baseline
                         else (.08, .015, .08))
        for start in range(0, length, WINDOW):
            part = data[max(0, start-1):start+WINDOW]
            jump, noise, level = features(part)
            if (not all(math.isfinite(x) for x in part) or max(map(abs, part)) > 1
                    or jump > max(.08, 4 * peak)
                    or noise > max(.012, 4 * hf) and noise > .3 * level
                    or level > max(.1, 6 * rms)):
                flagged.add(start)
    return [(start, min(length, start + WINDOW)) for start in sorted(flagged)]


def smooth_join(file, position, channels):
    """Bridge an isolated step at a decoder boundary over one millisecond."""
    half = MS // 2
    offset = (position - half) * channels * 4
    file.seek(offset)
    data = array("f", file.read(MS * channels * 4))
    changed = False
    for c in range(channels):
        x = data[c::channels]
        step = abs(x[half] - x[half - 1])
        typical = statistics.median(abs(x[j] - x[j-1]) for j in range(1, MS) if j != half)
        if step > max(.025, min(.1, 6 * typical)):
            for j in range(1, MS - 1):
                blend = .5 - .5 * math.cos(math.pi * j / (MS - 1))
                data[j * channels + c] = x[0] * (1 - blend) + x[-1] * blend
            changed = True
    if changed:
        file.seek(offset)
        file.write(data.tobytes())
    return changed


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


def prepare(folder, times, channels, good, fallback, lengths=None, bridges=None, rate=RATE, overlaps=None):
    lengths = lengths or dict.fromkeys(times, FRAME)
    ms = rate // 1000
    muted = []
    edges = set()
    kept = 0
    # DVD PCM packetization and Matroska's millisecond clock can each
    # round the sample position. Prefer continuous samples within the same
    # 2 ms bound used to verify duration. Compare against cumulative samples
    # so repeated small errors cannot accumulate unchecked.
    pcm = overlaps is not None

    def read(file, offset, t):
        file.seek(offset)
        return array("f", file.read(lengths[t]*channels*4))

    def mute(start, end):
        if end > start:
            if muted and start == muted[-1][1]:
                muted[-1][1] = end
            else:
                muted.append([start, end])

    with (folder / "strict.pcm").open("rb") as clean, (folder / "fallback.pcm").open("rb") as alt, \
            (folder / "aligned.pcm").open("w+b") as out:
        previous = times[0]
        for i, ts in enumerate(times):
            frame = lengths[ts]
            size = frame*channels*4
            tolerance = 2*ms if pcm else (ms if frame != FRAME else 0)
            at = previous if abs(ts-previous) <= tolerance else ts
            if (at < previous and overlaps is not None and ts in good and
                    previous-at <= min(frame,20*ms) and at >= times[0]):
                # PCM packets can straddle the same samples. Blend the two
                # overlapping decodes on their original sample grid.
                n = previous-at
                out.seek((at-times[0])*channels*4)
                prior = array("f", out.read(n*channels*4))
                current = read(clean, good[ts], ts)
                for j in range(n):
                    mix = .5-.5*math.cos(math.pi*(j+1)/(n+1))
                    for k in range(j*channels,(j+1)*channels):
                        current[k] = prior[k]*(1-mix) + current[k]*mix
                out.seek((at-times[0])*channels*4)
                out.write(current.tobytes())
                overlaps.append({"start_ms": at/ms, "end_ms": previous/ms})
                previous = at + frame
                continue
            if at < previous or at - previous > rate:
                raise RecoveryError("Overlapping audio or gap over one second. Check archive timing.")
            mute(previous, at)
            out.write(bytes((at - previous) * channels * 4))
            if ts in good:
                clean.seek(good[ts])
                out.write(clean.read(size))
            elif ts in fallback:
                data = read(alt, fallback[ts], ts)
                edges.update((at, at + frame))
                surrounding = [read(clean, good[t], t) for t in times[max(0, i-5):i+6]
                               if t in good and abs(t-ts) <= 5 * FRAME]
                kept += frame
                for a, b in detect(data, surrounding, channels):
                    mute(at + a, at + b)
                    kept -= b - a
                out.write(data.tobytes())
            else:
                out.write(bytes(size))
                mute(at, at + frame)
            previous = at + frame

        # Short bounded holes can be bridged without moving neighboring sound.
        if bridges is not None:
            remaining = []
            for a, b in muted:
                if b-a <= 4*ms and times[0] < a and b < previous:
                    offset = (a-times[0])*channels*4
                    out.seek(offset-channels*4)
                    left = array("f", out.read(channels*4))
                    out.seek(offset+(b-a)*channels*4)
                    right = array("f", out.read(channels*4))
                    if all(math.isfinite(x) and abs(x) <= 1 for x in [*left,*right]):
                        patch = array("f")
                        for j in range(1,b-a+1):
                            mix = .5-.5*math.cos(math.pi*j/(b-a+1))
                            patch.extend(x+(y-x)*mix for x,y in zip(left,right))
                        out.seek(offset)
                        out.write(patch.tobytes())
                        bridges.append({"start_ms": a/ms, "end_ms": b/ms})
                        continue
                remaining.append([a,b])
            muted = remaining
        # Fade only at actual holes and detected bursts. Never close up the
        # timeline. Limit each fade to half the available intervening sound.
        for i, (a, b) in enumerate(muted):
            left = muted[i-1][1] if i else times[0]
            right = muted[i+1][0] if i+1 < len(muted) else previous
            out.seek((a - times[0]) * channels * 4)
            out.write(bytes((b - a) * channels * 4))
            for edge, n, entering in [(a, min(2*ms, (a-left)//2), True),
                                      (b, min(2*ms, (right-b)//2), False)]:
                if not n:
                    continue
                offset = (edge - times[0] - (n if entering else 0)) * channels * 4
                out.seek(offset)
                fade = array("f", out.read(n * channels * 4))
                for j in range(n):
                    gain = math.sin(math.pi * (n-1-j if entering else j) / (2*n))**2
                    for k in range(channels):
                        fade[j*channels + k] *= gain
                out.seek(offset)
                out.write(fade.tobytes())
        # Fades already meet silence at zero. Only inspect the remaining
        # transitions into and out of the less reliable decoder's samples.
        joins = [t/ms for t in sorted(edges) if times[0] < t < previous
                 and not any(a <= t <= b for a, b in muted)
                 and smooth_join(out, t - times[0], channels)]
    return kept, [{"start_ms": a/ms, "end_ms": b/ms} for a, b in muted], joins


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
    if times[0] < 0:
        # Matroska encoder priming may trim the first AC-3 packet.
        if (codec != "ac3" or len(clean) != len(times) or list(clean) != list(alt)
                or next(iter(clean), None) != 0 or not -FRAME < times[0] < 0
                or any(abs(a-b)>ms for a,b in zip(times[1:],list(clean)[1:]))):
            raise RecoveryError("Uncertain audio priming")
        times = list(clean)
    if codec.startswith("pcm"):
        # FFmpeg reconstructs fractional-millisecond PCM starts. Pair only
        # equal-length, ordered lists within Matroska rounding tolerance.
        for frames in (clean, alt):
            if len(frames) != len(times) or any(abs(t-u) > ms for t,u in zip(times,frames)):
                raise RecoveryError("PCM frame timing does not match the archive")
        if list(clean) != list(alt) or any(b <= a for a,b in zip(clean,list(clean)[1:])):
            raise RecoveryError("Ambiguous PCM frame order")
        times = list(clean)
    if not alt or (set(clean) | set(alt)) - set(times):
        raise RecoveryError("Decoded frame timestamps do not match the archive")
    lengths = {}
    for t in times:
        sizes = {d[t][1] for d in (clean,alt) if t in d}
        if len(sizes) > 1 or (not sizes and codec.startswith("pcm")):
            raise RecoveryError("Uncertain audio sample count")
        lengths[t] = sizes.pop() if sizes else (1536 if codec == "ac3" else 1152)
    bridges, overlaps = [], []
    kept, mutes, joins = prepare(folder, times, channels, {t:v[0] for t,v in clean.items()},
                                 {t:v[0] for t,v in alt.items()}, lengths, bridges, rate,
                                 overlaps if codec.startswith("pcm") else None)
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
                          "-af", f"asetpts=PTS+{times[0]}", dst), check=True, timeout=7200)
    output_audio = json.loads(subprocess.check_output(["ffprobe","-v","error","-select_streams","a:0",
                             "-show_streams","-of","json",str(dst)]))["streams"][0]
    if (output_audio["channels"] != channels or int(output_audio["sample_rate"]) != rate
            or (channels > 2 and output_audio.get("channel_layout") != layout)):
        raise RecoveryError("Audio channel layout or sample rate changed")
    if video_hash(src) != video_hash(dst):
        raise RecoveryError("Playback video payload or timestamps changed")
    with sound.open("rb") as pcm:
        digest = hashlib.sha256()
        for block in iter(lambda: pcm.read(1024**2), b""):
            digest.update(block)
    decoded = subprocess.check_output(ffmpeg("-xerror", "-i", dst, "-map", "0:a",
                                             "-c:a", f"pcm_{fmt}", "-f", "hash", "-"), timeout=7200)
    if decoded.strip() != b"SHA256=" + digest.hexdigest().encode():
        raise RecoveryError("FLAC samples changed during encoding")
    now = times[0] // ms
    for line in subprocess.check_output(probe + [str(dst)], text=True).splitlines():
        start, length = map(int, line.split(","))
        if abs(start - now) > 1:
            raise RecoveryError("Playback audio timing mismatch")
        now = start + length
    if abs(now * ms - times[-1] - lengths[times[-1]]) > 2*ms:
        raise RecoveryError("Playback audio duration changed")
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
    return {"archive": str(src), "timeline": sorted(timeline, key=lambda x: x["seconds"]),
            "interpolations": bridges, "sample_rate": rate, "channels": channels, "file": dst.name, "bits": bits, "start_ms": max(0, times[0] // ms - origin), "origin_ms": origin,
            "strict_rejected_frames": len(times)-len(clean),
            "undecodable_frames": len(set(times)-set(clean)-set(alt)),
            "retained_suspect_samples": kept, "mutes": mutes,
            "silence_ms": sum(m["end_ms"] - m["start_ms"] for m in mutes),
            "smoothed_joins_ms": joins,
            "video_verified": True, "pcm_verified": True, "pcm_sha256": digest.hexdigest()}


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
            inherit_timeline(src, baseline, result)
            result["sha256"] = digest(output, False).hex()
            with sidecar.open("x", encoding="utf8") as fp:
                write_json(fp, result)
                fp.write("\n")
            if digest(src, False).hex() != baseline:
                raise RecoveryError("Archive changed during preparation")
            write_manifest(receipt, manifest, {src: baseline, dst: result["sha256"]}, [(sidecar,report)])
        print(f"Created {dst}. Verified video, audio samples and timing.")
        print(f"\nRun summary — {args.bits}-bit FLAC listening copy, archive unchanged")
        print(f"  Strict decoding rejected {count(result['strict_rejected_frames'], 'audio frame')}, "
              f"{result['undecodable_frames']:,} undecodable on both attempts.")
        print(f"  Audio edits  {count(len(result['interpolations']), 'interpolation')}, "
              f"{count(len(result['mutes']), 'muted interval')} ({result['silence_ms']:,.2f} ms silence)")
        print(f"  Transitions  {count(len(result['smoothed_joins_ms']), 'smoothed join')}, "
              + count(overlaps, "PCM crossfade"))
        return 0
    except (RecoveryError, subprocess.SubprocessError, ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
