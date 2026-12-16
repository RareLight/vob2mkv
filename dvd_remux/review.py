"""Map source evidence to actual playback positions without retiming media."""
from collections import Counter, defaultdict, deque

from .analysis import media, seconds
from .timing import expected_pts
from .diagnostics import timestamp
from .sectors import inspect, reconcile, SIZE


def event(kind, seconds, **details):
    return dict(kind=kind, seconds=seconds,
                timestamp=None if seconds is None else timestamp(round(seconds*1000)), **details)


class SourceReview:
    def __init__(self, title):
        self.title = title
        self.demux = Counter()
        self.last = {}
        self.residual = Counter()
        self.pending = deque()
        self.chapters = deque(title.authored.get("chapter_sectors", [])[1:])
        self.stamps = []
        missing = [e for e in title.events if e["kind"] == "missing_nav"]
        title.events = [e for e in title.events if e["kind"] != "missing_nav"]
        offset = 0
        title.sectors = [inspect(p) for p in title.paths]
        for file in title.sectors:
            ranges = file["ranges"] + [e for e in missing if e["file"] == file["path"]]
            for item in sorted(ranges, key=lambda e: e["first_sector"]):
                self.pending.append((offset + item["first_sector"] * SIZE, dict(
                    item, file=file["path"], location="next media packet")))
            offset += file["size"]

    def packet(self, stream, number, fields):
        idx = stream["index"]
        size, pos = fields[4:6]
        self.demux[stream.get("id", str(idx))] += int(size)
        if stream["codec_type"] == "subtitle":
            return
        if pos != "N/A":
            if (self.chapters and stream["codec_type"] == "video" and fields[1] != "N/A"
                    and self.chapters[0]*SIZE <= int(pos)):
                self.chapters.popleft()
                self.stamps.append((idx, number, int(fields[1]), int(fields[2]) if fields[2] != "N/A" else int(fields[1])))
            while self.pending and self.pending[0][0] <= int(pos):
                _, item = self.pending.popleft()
                self.title.events.append(dict(item, stream=idx, packet=number))
        if fields[2] == "N/A" or fields[3] == "N/A":
            self.last.pop(idx, None)
            return
        now = int(fields[2])
        if idx in self.last:
            diff = now - self.last[idx]
            if abs(diff) >= 1800:  # Flag at least 20 ms of unaccounted decode time.
                self.title.events.append(dict(kind="source_clock_step", stream=idx,
                                              packet=number, change_ms=round(diff/90, 3)))
                self.residual[idx] = 0
            else:
                self.residual[idx] += diff
                if abs(self.residual[idx]) >= 7200:
                    self.title.events.append(dict(kind="source_cadence_drift", stream=idx,
                                                  packet=number, change_ms=round(self.residual[idx]/90, 3)))
                    self.residual[idx] = 0
        self.last[idx] = now + int(fields[3])

    def finish(self, notes):
        t = self.title
        t.events.extend(dict(item, location="no following packet") for _, item in self.pending)
        t.events.extend(dict(kind="clock_" + c.kind, stream=c.stream, packet=c.first,
                             shift_ms=round(c.ticks/90, 3), last_packet=c.last)
                        for c in t.clock_repairs)
        if t.authored.get("chapter_sectors"):
            times = [0]
            for idx,n,pts,dts in self.stamps:
                changes = [c for c in t.clock_repairs if c.stream == idx]
                times.append(expected_pts(pts,dts,n,changes) - (seconds(t.info, "start_time") or 0))
            if not self.chapters and times == sorted(set(times)) and t.duration and times[-1] < t.duration:
                t.authored["chapter_times"] = times
            else:
                notes.append(f"{t.label}: unreliable chapter times, using title boundary")
        t.accounting = reconcile(t.sectors, self.demux)
        suspect = sum(len(f["ranges"]) for f in t.sectors)
        print(f"{t.label}: {suspect} suspect sector ranges, "
              f"{t.accounting['unparsed_bytes']} unparsed bytes")
        if suspect or not t.accounting["reconciled"]:
            notes.append(f"{t.label}: review {suspect} sector ranges, "
                         f"raw minus demux bytes by stream {t.accounting['raw_minus_demux']}")


class Timeline:
    def __init__(self, titles):
        self.titles = titles
        self.points = defaultdict(list)
        self.events = []
        self.spans = {}
        self.pos = [[0, 0] for _ in media(titles[0].info)]
        for j, title in enumerate(titles):
            for item in title.events:
                if "packet" in item:
                    self.points[j, item["stream"], item["packet"]].append(item)
                else:
                    self.events.append(event(seconds=None, title=j+1, **item))

    def check(self, track, pts, duration):
        j, n = self.pos[track]
        if j >= len(self.titles):
            return
        title = self.titles[j]
        idx = media(title.info)[track]["index"]
        for item in self.points.pop((j, idx, n), []):
            self.events.append(event(seconds=pts, title=j+1, track=track, **item))
        start, end = self.spans.get((j, track), (pts, pts))
        self.spans[j, track] = min(pts, start), max(end, pts + duration)
        self.pos[track] = [j+1, 0] if n+1 == title.packets[track] else [j, n+1]

    def report(self, errors, aligned):
        sync = []
        if not aligned:
            self.events = [event(seconds=None, title=j+1, **item)
                           for j,t in enumerate(self.titles) for item in t.events]
        else:
            for j, title in enumerate(self.titles):
                tracks = media(title.info)
                v = next(i for i,s in enumerate(tracks) if s["codec_type"] == "video")
                start, end = self.spans[j, v]
                self.events.append(event("title_start", start, title=j+1, file=title.label))
                if j:
                    gap = round((start-self.spans[j-1, v][1])*1000, 3)
                    self.events.append(event("video_join", start, title=j+1, gap_ms=gap))
                for i, stream in enumerate(tracks):
                    if stream["codec_type"] != "audio":
                        continue
                    a, b = self.spans[j, i]
                    first, last = round((a-start)*1000, 3), round((b-end)*1000, 3)
                    check = dict(title=j+1, track=i, start_offset_ms=first,
                                 end_offset_ms=last, change_ms=round(last-first, 3))
                    if j:
                        check["join_gap_ms"] = round((a-self.spans[j-1, i][1])*1000, 3)
                        self.events.append(event("audio_join", a, title=j+1, track=i, gap_ms=check["join_gap_ms"]))
                    sync.append(check)
                    if max(abs(first), abs(last), abs(last-first), abs(check.get("join_gap_ms",0))) >= 80:
                        self.events.append(event("review_av_offset", a, **check))
        for error in errors:
            self.events.append(dict(error, kind="decode_error"))
        return sorted(self.events, key=lambda e: (e["seconds"] is None, e["seconds"] or 0)), sync


def inherit_timeline(src, sha, result):
    """Combine edits with a matching archive report, never a namesake's notes."""
    import json
    report = src.with_suffix(".report.json")
    if report.is_symlink() or not report.is_file():
        return
    try:
        data = json.loads(report.read_text(encoding="utf8"))
        for candidate in data.get("outputs", [data]):
            if candidate.get("sha256") != sha:
                continue
            events = candidate.get("timeline", [])
            if not isinstance(events, list) or any(
                    not isinstance(e, dict) or (e.get("seconds") is not None
                    and not isinstance(e["seconds"], (float,int))) for e in events):
                return
            result["timeline"] = sorted(events + result["timeline"],
                                        key=lambda e: (e.get("seconds") is None, e.get("seconds") or 0))
            result["source_report"] = str(report)
            return
    except (ValueError, OSError, TypeError, AttributeError):
        print(f"Could not read prior timeline from {report}")
