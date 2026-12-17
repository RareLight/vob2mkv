"""Compare the reconstructed inputs with staged Matroska files."""
from contextlib import ExitStack
import hashlib
import json
import subprocess

from .analysis import RecoveryError, media, scan, seconds, signature
from .clocks import ClockScan, HZ
from .authored import markers, common_languages, palette
from .timing import Timing
from .review import SourceReview, Timeline
from .remux import archive_codec
from .diagnostics import decode, describe_errors, origin_ms
from .findings import Finding, decide
from .summary import console_messages, decode_totals


def extend_duration(title, tail):
    # MPEG probing can stop at the last explicitly timestamped PES, even
    # when many more frames follow it. Allow for the final reordered frame.
    start = seconds(title.info, "start_time")
    if start is None or title.repaired_duration is not None:
        return
    for stream in media(title.info):
        idx = stream["index"]
        if idx not in tail or stream.get("time_base") != "1/90000":
            continue
        pts, dts, step = tail[idx]
        step = int(step)
        end = int(dts) + step
        if stream.get("has_b_frames"):
            end += step
        if pts != "N/A":
            end = max(end, int(pts) + step)
        duration = end / HZ - start
        if duration > (title.duration or 0):
            title.repaired_duration = duration


def inventory(titles, repair_clocks, notes):
    digests = [hashlib.sha256() for _ in media(titles[0].info)]
    for title in titles:
        label = title.label
        print(f"Scanning {label} ({len(title.paths)} parts)", flush=True)
        clocks = ClockScan(title) if repair_clocks else None
        review = SourceReview(title)
        tail = {}
        title.packets = scan(title.url, title.info, label, digests, clocks=clocks, tail=tail, review=review)
        if clocks and (clocks.jumps or clocks.local):
            clocks.finish(notes)
        review.finish(notes)
        if len(titles) > 1:
            extend_duration(title, tail)
    return digests


def pcm_hash(sources):
    # Matroska has no pcm_dvd encapsulation. Compare canonical 32-bit PCM,
    # including all bits of the original, independently of DVD packet headers.
    sha = hashlib.sha256()
    for url, idx in sources:
        cmd = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist",
               "file,concat,pipe", "-i", url, "-map", f"0:{idx}", "-c:a", "pcm_s32le",
               "-f", "s32le", "-"]
        with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
            for chunk in iter(lambda: proc.stdout.read(1024**2), b""):
                sha.update(chunk)
            if proc.wait():
                raise RecoveryError("Could not decode LPCM for verification")
    return sha.hexdigest()


def check_container(path, titles, chapters):
    info = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-show_format",
        "-show_chapters", "-show_data_hash", "sha256", "-of", "json", str(path)], timeout=90))
    duration = seconds(info, "duration")
    if not duration or duration <= 0 or "matroska" not in info["format"]["format_name"]:
        raise RecoveryError(f"{path.name}: invalid container or duration")
    expected_streams = [dict(s, codec_name=archive_codec(s)) for s in media(titles[0].info)]
    private = palette(titles)
    for original, expected, found in zip(media(titles[0].info), expected_streams, media(info)):
        if private and expected["codec_name"] == "dvd_subtitle":
            video = next(s for s in expected_streams if s["codec_type"] == "video")
            expected.update(width=video["width"], height=video["height"])
        if original["codec_name"] == "pcm_dvd" and found.get("channel_layout") in (None, "unknown"):
            if found.get("tags", {}).get("DVD_CHANNEL_LAYOUT") != original.get("channel_layout", "unknown"):
                raise RecoveryError("Missing DVD PCM layout metadata")
            expected["channel_layout"] = found.get("channel_layout")
    if list(map(signature, media(info))) != list(map(signature, expected_streams)):
        raise RecoveryError(f"{path.name}: media layout changed")
    if private:
        for stream in media(info):
            if (stream["codec_name"] == "dvd_subtitle" and
                    stream.get("extradata_hash") != "SHA256:" + hashlib.sha256(private).hexdigest()):
                raise RecoveryError("DVD subtitle palette changed")
    for i, code in common_languages(titles).items():
        if media(info)[i].get("tags", {}).get("language") != code:
            raise RecoveryError("Output language tag changed")
    if chapters:
        found, expected = info.get("chapters", []), markers(titles)
        if len(found) != len(expected):
            raise RecoveryError("Chapter count changed")
        for marker, (start,end,label) in zip(found, expected):
            if max(abs(float(marker["start_time"]) - start/1e6),
                   abs(float(marker["end_time"]) - end/1e6)) > .01:
                raise RecoveryError("Chapter timestamp mismatch")
    return info, duration, bool(private)


def check_payload(path, titles, info, counts, expected_hashes, hashes):
    wanted = [sum(row) for row in zip(*(t.packets for t in titles))]
    mismatches = []
    if counts != wanted:
        mismatches.append(Finding("packet_count", f"{path.name}: packet counts changed from {wanted} to {counts}", severity="mismatch"))
    pcm = {}
    for i, (a, b) in enumerate(zip(expected_hashes, hashes)):
        if media(titles[0].info)[i]["codec_name"] == "pcm_dvd":
            pcm[i] = pcm_hash([(t.url, media(t.info)[i]["index"]) for t in titles])
            if pcm_hash([(str(path),media(info)[i]["index"])]) != pcm[i]:
                raise RecoveryError(f"DVD PCM samples changed on track {i}")
        elif a.digest() != b.digest():
            mismatches.append(Finding("packet_hash", f"{path.name}: packet SHA-256 mismatch on track {i}", severity="mismatch", track=i))
    return wanted, pcm, mismatches


def check_timing(path, info, timing_result, counts, wanted, hashes, expected_hashes):
    mismatches = []
    error = timing_result["max_relative_error_ms"]
    tolerance = timing_result["tolerance_ms"]
    anchor_error = timing_result["anchor_error_ms"]
    if anchor_error is None:
        raise RecoveryError("No reliable presentation anchors")
    if anchor_error > tolerance and error <= tolerance:
        raise RecoveryError("Trusted source presentation timestamps changed during repair")
    if not timing_result["complete"]:
        if counts == wanted:
            raise RecoveryError("Incomplete timing scan with intact packet counts")
        mismatches.append(Finding("ordinal_loss", f"{path.name}: incomplete presentation timing comparison",
                                  severity="mismatch"))
    if error > tolerance:
        # A lost video packet shifts subsequent ordinal comparisons. A pure
        # video timing change with intact packets remains a hard failure.
        if timing_result["video_error_ms"] > tolerance and all(
                counts[i] == wanted[i] and hashes[i].digest() == expected_hashes[i].digest()
                for i, s in enumerate(media(info)) if s["codec_type"] == "video"):
            raise RecoveryError(f"{path.name}: changed video presentation timing")
        category = "ordinal_loss" if timing_result["video_error_ms"] > tolerance else "audio_timing"
        mismatches.append(Finding(category, f"{path.name}: changed presentation timing ({error:.3f} ms spread)",
                                  severity="mismatch", measurements=(("spread_ms", error),)))
    return mismatches


def verify(path, titles, chapters, expected_hashes, recover, notes, force=False):
    print(f"Checking streams, timestamps and decoding {path.name}", flush=True)
    info, duration, private = check_container(path, titles, chapters)
    defects = []
    if all(t.duration and t.duration > 0 for t in titles):
        expected = sum(t.duration for t in titles)
        if abs(duration - expected) > 1:
            defects.append(Finding("duration", f"{path.name}: expected {expected:.3f}s, found {duration:.3f}s",
                                   severity="damage"))
    hashes = [hashlib.sha256() for _ in expected_hashes]
    timeline = Timeline(titles, origin_ms(info)/1000)
    with ExitStack() as stack:
        timing = Timing(titles, stack)
        counts = scan(str(path), info, path.name, hashes, output=True, timing=timing, review=timeline)
        timing_result = timing.report()
    wanted, pcm, mismatches = check_payload(path, titles, info, counts, expected_hashes, hashes)
    payload_ok = not mismatches
    mismatches.extend(check_timing(path, info, timing_result, counts, wanted, hashes, expected_hashes))
    error, tolerance = timing_result["max_relative_error_ms"], timing_result["tolerance_ms"]
    if not mismatches:
        print(f"SHA-256 matched. Maximum relative timing change {error:.3f} ms", flush=True)
    errors = decode(path, info)
    timeline_events, sync = timeline.report(errors, payload_ok)
    offset_warning = timeline.offset_warnings
    cadence_ok = all(t.accounting["cadence_complete"] for t in titles)
    if offset_warning:
        notes.append(f"{path.name}: review audio/video offsets of 80 ms or more")
    defects.extend(describe_errors(path, errors))
    checks = {
        "source_bytes": "passed" if all(t.accounting["reconciled"] for t in titles) else "warning",
        "cadence_complete": cadence_ok and bool(sync),
        "payload": "passed" if payload_ok else "mismatch",
        "pcm_samples": "passed" if pcm else "not_applicable",
        "planned_timing": ("incomplete" if not timing_result["complete"] else
                           "mismatch" if error > tolerance else "passed"),
        "source_timing": ("warning" if offset_warning or any(t.excursions for t in titles)
                          else "unavailable" if not sync else "passed" if cadence_ok else "incomplete"),
        "offset_warnings": offset_warning,
        "decode": "damaged" if errors else "passed",
    }
    try:
        decision = decide(mismatches + defects, recover, force)
    except RecoveryError:
        if mismatches:
            raise RecoveryError("\n".join(map(str, mismatches))) from None
        messages = console_messages(defects)
        if errors:
            messages.append(decode_totals(errors))
        raise RecoveryError("\n".join(messages)) from None
    status = decision.status
    mismatches = [str(item) for item in decision.accepted]
    checks["forced"] = bool(mismatches)
    defects.extend(f"Forced recovery: {msg}" for msg in mismatches)
    notes.extend(defects)
    print(f"Verification {status}: {duration:.3f}s, packets {counts}")
    return {"file": path.name, "duration": duration, "status": status,
            "checks": checks, "packets": counts, "decode_ok": not errors, "decode_errors": errors,
            "subtitle_palette_verified": bool(private), "pcm_sample_hashes": pcm, "source_packets": wanted, "defects": list(map(str, defects)),
            "timeline": timeline_events, "av_sync": sync, "timing": timing_result, "forced_mismatches": mismatches,
            "source_hashes": [d.hexdigest() for d in expected_hashes],
            "output_hashes": [d.hexdigest() for d in hashes]}
