"""FFprobe metadata for local MPEG program streams."""
import json
import math
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple, Optional

from .timebase import WRAP_TICKS, ticks_to_seconds


class RecoveryError(Exception):
    pass


@dataclass
class Title:
    paths: list[Path]
    reason: str
    info: dict
    packets: list = field(default_factory=list)
    clock_repairs: list = field(default_factory=list)
    repaired_duration: Optional[float] = None
    events: list = field(default_factory=list)
    sectors: list = field(default_factory=list)
    accounting: dict = field(default_factory=dict)
    authored: dict = field(default_factory=dict)
    label: str = ""
    folder: Optional[Path] = None
    excursions: list = field(default_factory=list)

    @property
    def url(self):
        return concat_url(self.paths)

    @property
    def duration(self):
        return self.repaired_duration or seconds(self.info, "duration")


def concat_url(paths):
    return "concat:" + "|".join(str(path) for path in paths)


def seconds(info, key) -> Optional[float]:
    value = info.get("format", {}).get(key)
    if value in (None, "N/A"):
        return None
    stamp = float(value)
    if not math.isfinite(stamp):
        raise RecoveryError(f"Invalid {key} in media probe")
    return stamp


# libavutil/error.h defines AVERROR_EOF and AVERROR_INVALIDDATA as FFERRTAGs.
MEDIA_ERRORS = (-int.from_bytes(b"EOF ", "little"), -int.from_bytes(b"INDA", "little"))


def probe(paths):
    url = concat_url(paths)
    result = subprocess.run([
        "ffprobe", "-v", "fatal", "-protocol_whitelist", "file,concat",
        "-f", "mpeg", "-probesize", "100M", "-analyzeduration", "100M",
        "-show_streams", "-show_format", "-show_error", "-of", "json", url
    ], capture_output=True, timeout=90)
    failure = f"ffprobe failed for {url} (exit {result.returncode})"
    if result.returncode < 0:
        raise RecoveryError(failure)
    try:
        info = json.loads(result.stdout)
    except ValueError as exc:
        raise RecoveryError(f"{failure}: invalid probe output") from exc
    if not isinstance(info, dict):
        raise RecoveryError(f"{failure}: invalid probe output")
    if not result.returncode and "error" not in info and isinstance(info.get("streams"), list):
        return info
    error = info.get("error")
    if not isinstance(error, dict):
        raise RecoveryError(f"{failure}: missing probe evidence")
    if result.returncode == 1 and error.get("code") in MEDIA_ERRORS:
        # A fragment can still belong to the surrounding MPEG program.
        return {}
    raise RecoveryError(f"{failure}: {error.get('string', 'unknown probe error')}")


CLOCK = ticks_to_seconds(WRAP_TICKS)  # MPEG PTS wrap period, in seconds
MEDIA = ("video", "audio", "subtitle")
PARAMETERS = ("codec_type", "codec_name", "width", "height", "sample_aspect_ratio",
              "sample_rate", "channels", "channel_layout", "pix_fmt")


def media(info):
    return [s for s in info.get("streams", []) if s["codec_type"] in MEDIA]


def signature(stream):
    return tuple(stream.get(k) for k in PARAMETERS)


def source_parameters(stream):
    # DVD PCM precision selects the archive codec. Repacked PCM may report
    # a different storage depth, so this applies only to source comparisons.
    if stream.get("codec_name") == "pcm_dvd":
        return (*PARAMETERS, "bits_per_raw_sample")
    return PARAMETERS


def layout_difference(first, other):
    """The concat demuxer matches by position, including discarded NAV data."""
    left, right = first.get("streams", []), other.get("streams", [])
    if len(left) != len(right):
        return f"{len(left)} streams versus {len(right)}"
    if [s["codec_type"] for s in left] != [s["codec_type"] for s in right]:
        def order(streams):
            return ", ".join("DVD navigation" if s.get("codec_name") == "dvd_nav_packet"
                             else s["codec_type"] for s in streams)
        return f"stream order differs ({order(left)} versus {order(right)})"
    for i, (a, b) in enumerate(zip(left, right), 1):
        for key in ("id", "time_base", "r_frame_rate", *source_parameters(a)):
            if a.get(key) != b.get(key):
                label = "DVD PCM bit depth" if key == "bits_per_raw_sample" else key.replace("_", " ")
                return (f"stream {i} {label} differs "
                        f"({a.get(key)} versus {b.get(key)})")
    return None


def boundary(last, end, start):
    if last is None:
        return None
    if end is not None and abs(start + CLOCK - end) <= 1:
        return None
    if start <= last:
        return "clock reset"
    if end is not None and abs(start - end) > 1:
        return f"timestamp discontinuity ({start - end:+.3f}s)"
    return None


def analyze(paths, notes, recover=False, root=None, planned=None):
    planned = planned or {}
    groups = []
    last = end = None
    known = {}
    for path in paths:
        target = planned.get(path, path)
        label = str(target.relative_to(root)) if root else target.name
        info = probe([path])
        if not info.get("streams"):
            with path.open("rb") as f:
                pack = b"\x00\x00\x01\xba" in f.read(65536)
            if not pack:
                msg = f"{label}: no recognizable MPEG packs or streams"
                if not recover:
                    raise RecoveryError(msg)
                notes.append(f"Skipped {msg}")
                continue
        start = seconds(info, "start_time")
        duration = seconds(info, "duration")
        # Separate discs can have coincidentally continuous MPEG clocks.
        if groups and groups[-1].folder != target.parent:
            last = end = None
            reason = "new folder"
        else:
            reason = boundary(last, end, start) if start is not None else None
        # Compare by MPEG ID. A part can start before its first NAV pack and
        # expose streams in a different order from the complete title.
        current = {s.get("id"): s for s in media(info)}
        if not reason and start is not None:
            for key in current.keys() & known.keys():
                prior, new = known[key], current[key]
                if any(prior.get(k) and new.get(k) and prior[k] != new[k]
                       for k in source_parameters(prior)):
                    raise RecoveryError(f"{label}: incompatible stream {key} within title")
        if start is None:
            notes.append(f"{label}: no independent timestamp, testing as a fragment")
        elif reason and reason not in ("clock reset", "new folder"):
            notes.append(f"{label}: {reason}, starting a new title")
        if not groups or reason:
            known.clear()
            groups.append(Title([], reason or "start", info, label=label, folder=target.parent))
        known.update(current)
        groups[-1].paths.append(path)
        if start is not None:
            last = start
        end = start + duration if start is not None and duration else None

    if not groups:
        raise RecoveryError("No recoverable titles")
    for title in groups:
        if len(title.paths) > 1:
            title.info = probe(title.paths)
        label = title.label
        tracks = media(title.info)
        if not any(t["codec_type"] == "video" for t in tracks):
            raise RecoveryError(f"{label}: no recoverable MPEG video")
        if not title.duration or title.duration < 0:
            notes.append(f"{label}: duration unknown, timing accuracy is limited")
        if any(not t.get("codec_name") for t in tracks):
            raise RecoveryError(f"{label}: unidentified media codec")
    return groups


class SourcePacket(NamedTuple):
    index: int
    track: int
    number: int
    digest: bytes
    pts_ticks: str
    dts_ticks: str
    duration_ticks: str
    size: str
    position: str
    flags: str


class OutputPacket(NamedTuple):
    index: int
    track: int
    number: int
    digest: bytes
    pts_seconds: str
    dts_seconds: str
    duration_seconds: str


def packets(lines, info, label, output):
    """Preserve FFprobe's N/A sentinel. Never count NAV as a mapped track."""
    known = {s["index"] for s in info["streams"]}
    tracks = {s["index"]: i for i, s in enumerate(media(info))}
    counts = [0] * len(tracks)
    record = OutputPacket if output else SourcePacket
    for line in lines:
        fields = line.strip().split("|")
        if not fields[0].isdigit():
            continue
        idx = int(fields[0])
        if idx not in known:
            raise RecoveryError(f"{label}: late stream {idx} outside probe window")
        if idx not in tracks:
            continue
        track = tracks[idx]
        if len(fields) < (5 if output else 8) or not fields[-1].startswith("SHA256:"):
            raise RecoveryError(f"{label}: missing packet digest on stream {idx}")
        try:
            digest = bytes.fromhex(fields[-1][7:])
            if len(digest) != 32:
                raise ValueError
            for value in fields[1:4]:
                if value != "N/A":
                    if output:
                        if not math.isfinite(float(value)):
                            raise ValueError
                    else:
                        int(value)
            if not output:
                int(fields[4])
                if fields[5] != "N/A":
                    int(fields[5])
        except ValueError as exc:
            raise RecoveryError(f"{label}: invalid packet on stream {idx}") from exc
        yield record(idx, track, counts[track], digest, *fields[1:4 if output else 7])
        counts[track] += 1


def scan(url, info, label, hashes, output=False, clocks=None, timing=None, tail=None, review=None):
    """Scan to EOF with bounded memory. Short probing alone misses late tracks."""
    tracks = media(info)
    counts = [0] * len(tracks)
    previous = {}
    cmd = ["ffprobe", "-v", "fatal", "-protocol_whitelist", "file,concat",
           "-probesize", "100M", "-analyzeduration", "100M"]
    if not output:
        cmd += ["-f", "mpeg"]
    fields_wanted = "packet=stream_index,pts_time,dts_time,duration_time" if output else "packet=stream_index,pts,dts,duration,size,pos,flags"
    cmd += ["-show_data_hash", "sha256"]
    fields_wanted += ",data_hash"
    cmd += ["-show_entries", fields_wanted, "-of", "compact=p=0:nk=1", url]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True) as proc:
        try:
            for packet in packets(proc.stdout, info, label, output):
                idx, track = packet.index, packet.track
                stream = tracks[track]
                counts[track] += 1
                hashes[track].update(packet.digest)
                if review is not None and not output:
                    review.packet(stream, packet)
                if stream["codec_type"] == "subtitle":
                    continue
                if output:
                    pts, dts, duration = packet.pts_seconds, packet.dts_seconds, packet.duration_seconds
                    if timing is not None:
                        timing.check(track, pts)
                        if review is not None and pts != "N/A":
                            review.check(track, float(pts), float(duration) if duration != "N/A" else 0)
                else:
                    pts, dts, duration = packet.pts_ticks, packet.dts_ticks, packet.duration_ticks
                    if tail is not None and "N/A" not in (dts, duration):
                        tail[idx] = (pts, dts, duration)
                    if clocks is not None:
                        clocks.packet(idx, packet.number, pts, dts, duration, packet.flags)
                        continue
                if dts != "N/A":
                    now = float(dts) if output else ticks_to_seconds(int(dts))
                    if now < previous.get(idx, now) - (0 if output else 1):
                        hint = "" if output else ". Try --recover --dry-run"
                        raise RecoveryError(f"{label}: internal clock reset on stream {idx}{hint}")
                    if output and now > previous.get(idx, now) + 1:
                        raise RecoveryError(f"{label}: timestamp gap on stream {idx} at {now}s")
                    previous[idx] = now
        except BaseException:
            proc.kill()
            raise
        if proc.wait():
            raise RecoveryError(f"Failed to scan {label}")
    if not all(counts):
        raise RecoveryError(f"{label}: empty media track")
    return counts
