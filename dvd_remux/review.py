"""Map source evidence to actual playback positions without retiming media."""
from collections import Counter, deque
import heapq
from itertools import groupby, zip_longest
from pathlib import Path
import re

from .discovery import digest
from .fixity import report_digest, write_manifest
from .evidence import Rows, rows, write_json
from .analysis import media, seconds, RecoveryError
from .timebase import HZ, ticks_to_ms
from .timing import expected_pts
from .diagnostics import timestamp
from .sectors import inspect, reconcile, SIZE


def event(kind, seconds, **details):
    return dict(kind=kind, seconds=seconds,
                timestamp=None if seconds is None else timestamp(round(seconds*1000)), **details)


class Cadence:
    """Sparse deviations from elapsed presentation time, in MPEG ticks."""

    def __init__(self, video):
        self.window = 16 if video else 0
        self.buffer = []
        self.elapsed = self.error = self.samples = 0
        self.last = self.expected = None
        self.changes = []
        self.incomplete = False

    def add(self, pts, step):
        if pts == "N/A" or step == "N/A" or int(step) <= 0:
            self.flush()
            self.incomplete = True
            self.expected = self.last = None
            self.changes.append((self.elapsed, None))
            if step != "N/A":
                self.elapsed += int(step)
            return
        now = int(pts)
        if self.last is not None and abs(now-self.last) > HZ:
            self.flush()
        self.last = now
        heapq.heappush(self.buffer, (now, int(step)))
        if len(self.buffer) > self.window:
            self.observe()

    def flush(self):
        while self.buffer:
            self.observe()

    def observe(self):
        now, step = heapq.heappop(self.buffer)
        if self.expected is not None:
            diff = now - self.expected
            if abs(diff) > HZ:
                self.changes.append((self.elapsed, None))
            elif diff:
                self.error += diff
                self.changes.append((self.elapsed, self.error))
            self.samples += 1
        self.expected = now + step
        self.elapsed += step


def excursions(video, audio, track):
    """Compare changes on the common elapsed clock. Ignore constant delay."""
    end = min(video.elapsed, audio.elapsed)
    values = [0, 0]
    baseline = 0
    start = None
    peak = 0
    confidence = "limited" if audio.incomplete or video.incomplete else "observed"
    changes = heapq.merge(((t, 0, v) for t, v in video.changes),
                          ((t, 1, v) for t, v in audio.changes), key=lambda x: x[0])
    for t, simultaneous in groupby(changes, key=lambda change: change[0]):
        if t >= end:
            break
        rebase = False
        for _, side, value in simultaneous:
            if value is None:
                rebase = True
            else:
                values[side] = value
        delta = abs(values[1] - values[0] - baseline)
        if rebase or delta <= 1800:
            if start is not None and t > start:
                yield dict(track=track, peak_ms=round(ticks_to_ms(peak), 3), start_ms=ticks_to_ms(start),
                           end_ms=ticks_to_ms(t), confidence=confidence)
            if rebase:
                baseline = values[1] - values[0]
            start, peak = None, 0
        elif delta >= 7200 or start is not None:
            if start is None:
                start = t
            peak = max(peak, delta)
    if start is not None:
        yield dict(track=track, peak_ms=round(ticks_to_ms(peak), 3), start_ms=ticks_to_ms(start),
                   end_ms=ticks_to_ms(end), confidence=confidence)


class SourceReview:
    def __init__(self, title):
        self.title = title
        self.demux = Counter()
        self.last = {}
        self.residual = Counter()
        self.cadence = {}
        self.steps = 0
        self.chapters = deque(title.authored.get("chapter_sectors", [])[1:])
        self.stamps = []
        missing = [e for e in title.events if e["kind"] == "missing_nav"]
        original = title.events
        title.events = rows()
        title.events.extend(e for e in original if e["kind"] != "missing_nav")
        title.sectors = [inspect(p) for p in title.paths]
        self.pending = self.ranges(title.sectors, missing)
        self.next_range = next(self.pending, None)

    @staticmethod
    def ranges(files, missing):
        offset = 0
        for file in files:
            gaps = sorted((e for e in missing if e["file"] == file["path"]),
                          key=lambda e: e["first_sector"])
            for item in heapq.merge(file["ranges"], gaps, key=lambda e: e["first_sector"]):
                yield offset + item["first_sector"] * SIZE, dict(
                    item, file=file["path"], location="next media packet")
            offset += file["size"]

    def packet(self, stream, packet):
        number = packet.number
        idx = stream["index"]
        size, pos = packet.size, packet.position
        self.demux[stream.get("id", str(idx))] += int(size)
        if stream["codec_type"] == "subtitle":
            return
        if idx not in self.cadence:
            self.cadence[idx] = Cadence(stream["codec_type"] == "video")
        self.cadence[idx].add(packet.pts_ticks, packet.duration_ticks)
        if pos != "N/A":
            if (self.chapters and stream["codec_type"] == "video" and packet.pts_ticks != "N/A"
                    and self.chapters[0]*SIZE <= int(pos)):
                self.chapters.popleft()
                self.stamps.append((idx, number, int(packet.pts_ticks), int(packet.dts_ticks) if packet.dts_ticks != "N/A" else int(packet.pts_ticks)))
            while self.next_range and self.next_range[0] <= int(pos):
                _, item = self.next_range
                self.next_range = next(self.pending, None)
                self.title.events.append(dict(item, stream=idx, packet=number))
        if packet.dts_ticks == "N/A" or packet.duration_ticks == "N/A":
            self.last.pop(idx, None)
            return
        now = int(packet.dts_ticks)
        if idx in self.last:
            diff = now - self.last[idx]
            if abs(diff) >= 1800:  # Flag at least 20 ms of unaccounted decode time.
                self.steps += 1
                self.title.events.append(dict(kind="source_clock_step", stream=idx,
                                              packet=number, change_ms=round(ticks_to_ms(diff), 3)))
                self.residual[idx] = 0
            else:
                self.residual[idx] += diff
                if abs(self.residual[idx]) >= 7200:
                    self.title.events.append(dict(kind="source_cadence_drift", stream=idx,
                                                  packet=number, change_ms=round(ticks_to_ms(self.residual[idx]), 3)))
                    self.residual[idx] = 0
        self.last[idx] = now + int(packet.duration_ticks)

    def finish(self, notes):
        t = self.title
        if self.next_range:
            t.events.append(dict(self.next_range[1], location="no following packet"))
        t.events.extend(dict(item, location="no following packet") for _, item in self.pending)
        t.events.extend(dict(kind="clock_" + c.kind, stream=c.stream, packet=c.first,
                             shift_ms=round(ticks_to_ms(c.ticks), 3), last_packet=c.last)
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
        for clock in self.cadence.values():
            clock.flush()
        tracks = media(t.info)
        video = next((self.cadence[s["index"]] for s in tracks if s["codec_type"] == "video"), None)
        complete = bool(video and video.samples and not video.incomplete)
        for i, stream in enumerate(tracks):
            if stream["codec_type"] == "audio" and video:
                audio = self.cadence[stream["index"]]
                complete &= bool(audio.samples and not audio.incomplete)
                t.excursions.extend(excursions(video, audio, i))
        t.accounting["cadence_complete"] = complete
        t.accounting["clock_steps"] = self.steps
        if t.excursions:
            worst = max(t.excursions, key=lambda e: e["peak_ms"])
            notes.append(f"{t.label}: {len(t.excursions)} A/V drift interval{'s' if len(t.excursions) != 1 else ''}, "
                         f"peak {worst['peak_ms']:.1f} ms on track {worst['track']}")
        suspect = sum(len(f["ranges"]) for f in t.sectors)
        print(f"{t.label}: {suspect} suspect sector ranges, "
              f"{t.accounting['unparsed_bytes']} unparsed bytes")
        if suspect or not t.accounting["reconciled"]:
            notes.append(f"{t.label}: review {suspect} sector ranges, "
                         f"raw minus demux bytes by stream {t.accounting['raw_minus_demux']}")


class Timeline:
    def __init__(self, titles, origin=0):
        self.origin = origin
        self.titles = titles
        self.points = {}
        self.events = rows(timeline=True)
        self.spans = {}
        self.offset_warnings = 0
        self.pos = [[0, 0] for _ in media(titles[0].info)]
        for j, title in enumerate(titles):
            items = self.ordered(title.events)
            for stream in media(title.info):
                idx = stream["index"]
                it = items(idx)
                self.points[j, idx] = it, next(it, None)
            for item in items(-1):
                self.events.append(event(seconds=None, title=j+1, **item))

    @staticmethod
    def ordered(data):
        if isinstance(data, Rows):
            return data.track

        def items(idx):
            return iter(sorted((e for e in data if (e["stream"] if "packet" in e else -1) == idx),
                               key=lambda e: e.get("packet", 0)))
        return items

    def check(self, track, pts, duration):
        j, n = self.pos[track]
        if j >= len(self.titles):
            return
        title = self.titles[j]
        idx = media(title.info)[track]["index"]
        pts -= self.origin
        it, item = self.points[j, idx]
        while item and item["packet"] == n:
            self.events.append(event(seconds=max(0, pts), title=j+1, track=track, **item))
            item = next(it, None)
        self.points[j, idx] = it, item
        start, end = self.spans.get((j, track), (pts, pts))
        self.spans[j, track] = min(pts, start), max(end, pts + duration)
        self.pos[track] = [j+1, 0] if n+1 == title.packets[track] else [j, n+1]

    def report(self, errors, aligned):
        sync = []
        if not aligned:
            self.events = rows(timeline=True)
            self.events.extend(event(seconds=None, title=j+1, **item)
                               for j,t in enumerate(self.titles) for item in t.events)
        else:
            for j, title in enumerate(self.titles):
                tracks = media(title.info)
                v = next(i for i,s in enumerate(tracks) if s["codec_type"] == "video")
                start, end = self.spans[j, v]
                self.events.append(event("title_start", start, title=j+1, file=title.label))
                for e in title.excursions:
                    first = max(0, start + e["start_ms"]/1000)
                    self.events.append(event("sync_excursion", first, title=j+1,
                        **dict(e, start_ms=round(first*1000, 3),
                               end_ms=round(start*1000+e["end_ms"], 3))))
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
                        self.offset_warnings += 1
                        self.events.append(event("review_av_offset", a, **check))
        for error in errors:
            self.events.append(dict(error, kind="decode_error"))
        if isinstance(self.events, Rows):
            return self.events, sync
        return sorted(self.events, key=lambda e: (e["seconds"] is None, e["seconds"] or 0)), sync


def report_candidates(src, sha):
    """Use standalone siblings only when there is no accompanying manifest."""
    sibling = src.with_suffix(".report.json")
    if not sibling.is_symlink() and sibling.is_file():
        manifest = src.with_suffix(".sha256")
        expected = None
        if manifest.is_symlink() or (manifest.exists() and not manifest.is_file()):
            raise ValueError(f"cannot verify sibling manifest: {manifest.name}")
        if manifest.is_file():
            expected = report_digest(manifest, src, sha, sibling)
            if not expected:
                raise ValueError(f"incomplete sibling manifest: {manifest.name}")
        yield sibling, expected
    match = re.fullmatch(r"(.+)\.title-(0[1-9]|[1-9][0-9]+)\.mkv", src.name)
    if not match:
        return
    base = match[1]
    device = src.stat().st_dev
    for folder in src.parents:
        if folder == folder.parent or folder.stat().st_dev != device:
            break
        report = folder / (base + ".report.json")
        manifest = folder / (base + ".sha256")
        expected = None
        if not manifest.is_symlink() and manifest.is_file():
            expected = report_digest(manifest, src, sha, report)
        if expected is not None:
            if expected:
                if report.is_symlink() or not report.is_file():
                    raise ValueError("missing collection report")
                yield report, expected
            break
        if folder == src.parent and not report.is_symlink() and report.is_file():
            yield report, None


def inherit_timeline(src, sha, result):
    """Attach only complete, consistent histories. Never count them as local edits."""
    from .evidence import read_history

    selected = None
    try:
        for report, expected in report_candidates(src, sha):
            events = read_history(report, expected, src, sha)
            if events is None:
                if expected:
                    raise ValueError(f"no matching output in {report.name}")
                continue
            if selected is None:
                selected, history = report, events
            elif any(a != b for a, b in zip_longest(history, events)):
                raise ValueError("conflicting archive histories")
    except (ValueError, TypeError, OSError, OverflowError, RecursionError) as exc:
        print(f"Could not inherit prior timeline for {src}: {exc}")
        return
    if selected is not None:
        history.extend(result["timeline"])
        if isinstance(history, list):
            history.sort(key=lambda e: (e.get("seconds") is None, e.get("seconds") or 0))
        result["timeline"] = history
        result["source_report"] = str(selected)


def finish_derivative(src, original, dst, result, output, sidecar, receipt):
    """Both playback tools count their own edits before importing prior history."""
    result["local_edit_count"] = len(result["timeline"])
    inherit_timeline(src, original, result)
    result["sha256"] = digest(output, False).hex()
    with sidecar.open("x", encoding="utf8") as fp:
        write_json(fp, result)
        fp.write("\n")
    if digest(src, False).hex() != original:
        raise RecoveryError("Archive changed during preparation")
    write_manifest(receipt, dst.with_suffix(".sha256"), {src: original, dst: result["sha256"]},
                   [(sidecar, dst.with_suffix(".report.json"))])
