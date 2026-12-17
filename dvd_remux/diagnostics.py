"""Locate decoder failures on the finished Matroska playback timeline."""
import re
import subprocess
import tempfile

from .timebase import playback_ms
from .analysis import RecoveryError, seconds
from .findings import Finding


def origin_ms(info):
    return round((seconds(info, "start_time") or 0) * 1000)


def audio_options(streams):
    options = []
    audio = (s for s in streams if s["codec_type"] == "audio")
    for n, stream in enumerate(audio):
        if stream.get("codec_name") == "ac3":
            options += [f"-err_detect:a:{n}", "crccheck+explode"]
    return options


def timestamp(ms):
    hours, rest = divmod(ms, 3600000)
    minutes, rest = divmod(rest, 60000)
    seconds, fraction = divmod(rest, 1000)
    return f"{hours:02}:{minutes:02}:{seconds:02}.{fraction:03}"


def locations(lines, info):
    streams = {s["index"]: s for s in info["streams"]}
    origin = origin_ms(info)
    errors = {}
    idx = ms = None
    for line in lines:
        if line.startswith("packet|"):
            _, index, pts, *_ = line.strip().split("|")
            idx = int(index)
            ms = None if pts == "N/A" else playback_ms(float(pts), origin)
        elif line.startswith("frame"):
            # Diagnostics after a frame (e.g. at EOF) have no reliable packet.
            idx = ms = None
        else:
            match = re.search(r"\[(?:error|fatal|panic)\] (.+)", line)
            if not match:
                continue
            stream = streams.get(idx, {})
            event = errors.setdefault((idx, ms), {
                "stream_index": idx, "type": stream.get("codec_type", "unknown"),
                "codec": stream.get("codec_name"), "messages": [], "category": "decoder",
                "seconds": ms / 1000 if ms is not None else None,
                "timestamp": timestamp(ms) if ms is not None else None,
            })
            message = match[1].strip()
            if "crc mismatch" in message.lower():
                event["category"] = "audio_crc" if event["type"] == "audio" else "crc"
            if message not in event["messages"]:
                event["messages"].append(message)
    # Probing the headers can emit the first CRC complaint again before
    # the packet list. Preserve unlocated complaints only if unique.
    located = {m for (idx, _), e in errors.items() if idx is not None for m in e["messages"]}
    unknown = errors.get((None, None))
    if unknown and unknown["category"] == "crc":
        unknown["messages"] = [m for m in unknown["messages"] if m not in located]
        if not unknown["messages"]:
            del errors[None, None]
    return sorted(errors.values(), key=lambda e: (e["seconds"] is None, e["seconds"] or 0))


def inspect_errors(path, info):
    # ffprobe prints each packet before decoding it. Share one descriptor
    # and parallelize only slices so errors stay beside the input packet,
    # even for reordered pictures or rejected packets that produce no frame.
    cmd = ["ffprobe", "-v", "repeat+level+error", "-threads", "0", "-thread_type", "slice",
           *audio_options(info["streams"]), "-show_packets", "-show_frames", "-show_entries", "packet=stream_index,pts_time:frame=",
           "-of", "compact=p=1:nk=1", str(path)]
    with tempfile.TemporaryFile(mode="w+", encoding="utf8", errors="replace") as log:
        result = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, timeout=7200)
        log.seek(0)
        errors = locations(log, info)
        log.seek(0)
        if not any(line.startswith("packet|") for line in log):
            raise RecoveryError("Incomplete diagnostic scan: no packets")
    if result.returncode:
        raise RecoveryError(f"Incomplete diagnostic scan (ffprobe exit {result.returncode})")
    return errors


def decode(path, info):
    """Keep strict verification. Only damaged outputs need a diagnostic pass."""
    # Using the nominal frame rate as the null encoder's time base can
    # collapse two valid variable-rate pictures onto the same timestamp.
    streams = info["streams"]
    video = [s for s in streams if s["codec_type"] == "video"]
    timing = []
    for i, stream in enumerate(video):
        timing += [f"-fps_mode:v:{i}", "passthrough", f"-enc_time_base:v:{i}", stream["time_base"]]
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", *audio_options(streams),
           "-i", str(path), "-map", "0:v", "-map", "0:a?", *timing, "-f", "null", "-"]
    with tempfile.TemporaryFile() as log:
        result = subprocess.run(cmd, stderr=log, timeout=7200)
        log.seek(0)
        error = log.read(2048).decode(errors="replace").strip()
    if not result.returncode and not error:
        return []
    detail = error.lower()
    if result.returncode < 0 or any(x in detail for x in (
            "error opening", "not found", "no space left", "input/output error",
            "permission denied", "unknown decoder", "unrecognized option")):
        raise RecoveryError(f"Decode check failed (exit {result.returncode}): {error}")
    # A separate probe may find genuine damage even when this required
    # scan failed to start. Classify the scan itself before using any events.
    damage = any(x in detail for x in (
        "error while decoding", "error decoding", "corrupt decoded frame",
        "error processing packet in decoder", "error submitting packet to decoder",
        "invalid data found when processing input", "crc mismatch"))
    if not damage and ("non monoton" in detail or "non-monoton" in detail):
        raise RecoveryError(f"Unverified decoder output timestamps: {error}")
    if not damage:
        raise RecoveryError(f"Unconfirmed decode failure (exit {result.returncode}): {error}")
    print(f"Scanning {path.name} for playback locations of decode errors", flush=True)
    events = inspect_errors(path, info)
    if not events:
        events.append({"stream_index": None, "type": "unknown", "codec": None, "category": "decoder",
                       "seconds": None, "timestamp": None,
                       "messages": [error or f"FFmpeg exit {result.returncode}"]})
    return events


def describe_errors(path, events):
    for event in events:
        location = " (time unavailable)"
        if event["timestamp"]:
            location = f" near {event['timestamp']}"
        if event["stream_index"] is not None:
            location += f" ({event['type']} stream {event['stream_index']}, {event['codec']})"
        yield Finding(event["category"], f"{path.name}: decode error{location}: {event['messages'][0]}",
                      stage="decode", severity="damage", file=path.name,
                      track=event["stream_index"], seconds=event["seconds"])
