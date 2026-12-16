"""Locate decoder failures on the finished Matroska playback timeline."""
import re
import subprocess
import tempfile

from .analysis import seconds


def timestamp(ms):
    hours, rest = divmod(ms, 3600000)
    minutes, rest = divmod(rest, 60000)
    seconds, fraction = divmod(rest, 1000)
    return f"{hours:02}:{minutes:02}:{seconds:02}.{fraction:03}"


def locations(lines, info):
    streams = {s["index"]: s for s in info["streams"]}
    origin = seconds(info, "start_time") or 0
    errors = {}
    idx = ms = None
    for line in lines:
        if line.startswith("packet|"):
            _, index, pts, *_ = line.strip().split("|")
            idx = int(index)
            ms = None if pts == "N/A" else max(0, round((float(pts) - origin) * 1000))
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
                "codec": stream.get("codec_name"), "messages": [],
                "seconds": ms / 1000 if ms is not None else None,
                "timestamp": timestamp(ms) if ms is not None else None,
            })
            message = match[1].strip()
            if message not in event["messages"]:
                event["messages"].append(message)
    return sorted(errors.values(), key=lambda e: (e["seconds"] is None, e["seconds"] or 0))


def inspect_errors(path, info):
    # ffprobe prints each packet before decoding it. Share one descriptor
    # and parallelize only slices so errors stay beside the input packet,
    # even for reordered pictures or rejected packets that produce no frame.
    cmd = ["ffprobe", "-v", "repeat+level+error", "-threads", "0", "-thread_type", "slice",
           "-show_packets", "-show_frames", "-show_entries", "packet=stream_index,pts_time:frame=",
           "-of", "compact=p=1:nk=1", str(path)]
    with tempfile.TemporaryFile(mode="w+", encoding="utf8", errors="replace") as log:
        result = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, timeout=7200)
        log.seek(0)
        errors = locations(log, info)
    if result.returncode:
        errors.append({"stream_index": None, "type": "unknown", "codec": None,
                       "seconds": None, "timestamp": None,
                       "messages": [f"Incomplete diagnostic scan (ffprobe exit {result.returncode})"]})
    return errors


def decode(path, info):
    """Keep strict verification. Only damaged outputs need a diagnostic pass."""
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(path),
           "-map", "0:v", "-map", "0:a?", "-f", "null", "-"]
    with tempfile.TemporaryFile() as log:
        result = subprocess.run(cmd, stderr=log, timeout=7200)
        log.seek(0)
        error = log.read(2048).decode(errors="replace").strip()
    if not result.returncode and not error:
        return []
    print(f"Scanning {path.name} for playback locations of decode errors", flush=True)
    events = inspect_errors(path, info)
    if not events:
        events.append({"stream_index": None, "type": "unknown", "codec": None,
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
        yield f"{path.name}: decode error{location}: {event['messages'][0]}"
