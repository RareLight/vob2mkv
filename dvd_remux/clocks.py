"""Plan timestamp changes in source packet order, before Matroska rounding."""
from collections import defaultdict
from dataclasses import dataclass, replace
from typing import Optional

from .analysis import RecoveryError, media, seconds

from .timebase import HZ

TAPER = 8  # Recover one frame of overlap over eight subsequent frames.


@dataclass(frozen=True)
class Jump:
    packet: int
    expected: int
    dts: int
    duration: int
    pts: Optional[int]


@dataclass(frozen=True)
class Correction:
    stream: int
    kind: str
    first: int
    last: int
    ticks: int
    dts_only: bool = False
    step: int = 0
    reference: Optional[int] = None

    def expressions(self, base):
        """Return additive PTS and DTS terms for FFmpeg's setts filter."""
        first = base + self.first
        window = fr"between(N\,{first}\,{base + self.last})"
        if self.kind != "overlap":
            term = f"{self.ticks:+d}*{window}"
            return ("" if self.dts_only else term), term

        # Decay by presentation order for PTS, decode order for DTS.
        def decay(reorder):
            elapsed = f"(N-{first + 1})*{self.step}{reorder}"
            return fr"+{window}*max(0\,{self.ticks}-max(0\,{elapsed})/{TAPER})"

        pts = decay("+PTS-DTS")
        if self.reference is not None:
            delay = (self.first - self.reference) * self.step
            pts += fr"+eq(N\,{base + self.reference})*(DTS-PTS+{delay})"
        return pts, decay("")


@dataclass(frozen=True)
class ClockPlan:
    corrections: tuple
    repaired_duration: Optional[float]
    findings: tuple


class ClockScan:
    """Retain discontinuities and the last packet of each track, not the film."""

    def __init__(self, title):
        self.title = title
        self.label = title.label
        self.tracks = {s["index"]: s for s in media(title.info)}
        self.previous = {}
        self.references = {}
        self.overlaps = {}
        self.decode_only = {}
        self.local = []
        self.jumps = defaultdict(list)

    def continue_decode(self, idx, n, now, step, presentation, expected):
        position = self.decode_only[idx]
        active = self.local[position]
        if self.previous[idx][0] != n-1 or not self.previous[idx][2] or not step:
            raise RecoveryError(f"{self.label}: missing decode-clock anchor on stream {idx}")
        if abs(now - expected) <= 1:
            del self.decode_only[idx]
        elif (abs(now + active.ticks - expected) <= 1 and
              presentation is not None and presentation >= expected-1 and
              presentation-expected <= 16*step):
            now += active.ticks
            self.local[position] = replace(active, last=n)
        else:
            raise RecoveryError(f"{self.label}: ambiguous decode-clock repair on stream {idx}")
        return now

    def packet(self, idx, n, pts, dts, duration, flags):
        if dts == "N/A":
            return
        now = int(dts)
        step = int(duration) if duration != "N/A" else 0
        presentation = int(pts) if pts != "N/A" else None
        track = self.tracks[idx]
        if idx in self.previous:
            packet, before, length, old_pts = self.previous[idx]
            # An intact presentation cadence can outlive a damaged run of
            # DTS values. Correct decoding alone until the old clock resumes.
            expected = before + length
            active = idx in self.decode_only
            if active:
                now = self.continue_decode(idx, n, now, step, presentation, expected)
            delta = now - before
            # In a reordered GOP, intact B pictures can present at the
            # corrected decode time, and references can present later. Only
            # use this evidence when the damaged DTS is off the reorder grid.
            reordered = (track.get("has_b_frames") and presentation is not None and step
                         and 0 <= presentation - expected <= 16*step
                         and (presentation - expected) % step == 0
                         and presentation - now > 3*step)
            if (not active and track["codec_name"] == "mpeg2video" and
                    -HZ <= delta <= 0 and step and length and packet == n-1 and
                    presentation is not None and old_pts is not None and
                    (reordered or (abs(presentation - old_pts - length) <= 1 and
                                   abs(presentation - expected - step) <= 1))):
                if track.get("time_base") != "1/90000":
                    raise RecoveryError(f"{self.label}: uncertain decode time base")
                fix = Correction(idx, "glitch", n, n, expected-now, dts_only=True)
                self.decode_only[idx] = len(self.local)
                self.local.append(fix)
                now = expected
                delta = length
            prior = self.overlaps.pop(idx, None)
            if prior is not None and n == packet + 1 and delta == length + self.local[prior].ticks:
                # One bad timestamp, followed immediately by the original cadence.
                self.local[prior] = replace(self.local[prior], last=self.local[prior].first)
            overlap = -HZ <= delta <= 0 and track["codec_name"] == "mpeg2video"
            if abs(delta) > HZ or overlap:
                if (track.get("time_base") != "1/90000" or packet != n - 1
                        or not length or not step):
                    raise RecoveryError(f"{self.label}: uncertain clock on stream {idx} at packet {n}")
                shift = before + length - now
                if overlap:
                    # Ease out the overlap locally at 1/8 frame per frame.
                    # A reordered reference picture is displayed after its B frames.
                    span = (TAPER * shift + step - 1) // step
                    ref = self.references.get(idx) if presentation is None else None
                    self.overlaps[idx] = len(self.local)
                    self.local.append(Correction(
                        idx, "overlap", n, n + span, shift, step=step, reference=ref))
                else:
                    self.jumps[idx].append(Jump(n, before + length, now, step, presentation))
        if "K" in flags or presentation is None:
            self.references[idx] = n
        self.previous[idx] = (n, now, step, presentation)

    def classify(self, idx, jumps, corrections):
        """A jump that promptly returns to the old cadence is a local glitch."""
        resets = []
        i = 0
        while i < len(jumps):
            jump = jumps[i]
            i += 1
            shift = jump.expected - jump.dts
            if i < len(jumps):
                back = jumps[i]
                span = (back.packet - jump.packet) * jump.duration
                if span <= HZ and abs(back.dts - jump.expected - span) <= 2 * jump.duration:
                    # A damaged video DTS can have an intact presentation timestamp.
                    keep_pts = (jump.pts is not None and abs(jump.pts - jump.expected) < HZ)
                    corrections.append(Correction(
                        idx, "glitch", jump.packet, back.packet - 1, shift, keep_pts))
                    i += 1
                    continue
            if shift <= 0:
                raise RecoveryError(f"{self.label}: unexplained forward gap on stream {idx}")
            resets.append(jump)
        return resets

    def plan(self):
        title = self.title
        corrections = list(self.local)
        notes = []
        duration = None
        resets = [self.classify(idx, self.jumps.get(idx, ()), corrections) for idx in self.tracks]
        if any(resets):
            # Only rebase a sustained reset shared by all continuous tracks.
            # Use the longest interval so no track overlaps the preceding part.
            if (len({len(r) for r in resets}) != 1 or
                    any(s["codec_type"] == "subtitle" for s in self.tracks.values())):
                raise RecoveryError(f"{self.label}: clock resets disagree across tracks")
            total = 0
            for group in zip(*resets):
                offsets = [j.expected - j.dts for j in group]
                times = [j.expected for j in group]
                if max(times) - min(times) > HZ or max(offsets) - min(offsets) > HZ:
                    raise RecoveryError(f"{self.label}: ambiguous clock reset across tracks")
                shift = max(offsets)
                total += shift
                for idx, jump, count in zip(self.tracks, group, title.packets):
                    corrections.append(Correction(
                        idx, "reset", jump.packet, count - 1, shift))
            start = seconds(title.info, "start_time")
            if start is None:
                raise RecoveryError(f"{self.label}: unknown starting clock")
            end = max((pts if pts is not None else dts) + step
                      for _, dts, step, pts in self.previous.values())
            duration = (end + total) / HZ - start

        limits = dict(zip(self.tracks, title.packets))
        corrections = tuple(replace(c, last=min(c.last, limits[c.stream] - 1))
                            for c in corrections)
        for idx in self.tracks:
            changes = [c for c in corrections if c.stream == idx]
            if changes:
                notes.append(f"{self.label}: stream {idx} clock repair: "
                             f"{sum(c.kind == 'glitch' for c in changes)} glitches, "
                             f"{sum(c.kind == 'reset' for c in changes)} resets, "
                             f"{sum(c.kind == 'overlap' for c in changes)} overlaps")
        return ClockPlan(corrections, duration, tuple(notes))

    def finish(self, notes):
        plan = self.plan()
        self.title.clock_repairs = list(plan.corrections)
        if plan.repaired_duration is not None:
            self.title.repaired_duration = plan.repaired_duration
        notes.extend(plan.findings)


def clock_filters(titles):
    """setts counts from zero per mapped output track, across all titles."""
    if not any(t.clock_repairs for t in titles):
        return
    for index in range(len(media(titles[0].info))):
        base = 0
        pts, dts = "PTS", "DTS"
        for title in titles:
            idx = media(title.info)[index]["index"]
            for c in title.clock_repairs:
                if c.stream == idx:
                    pt, dt = c.expressions(base)
                    pts += pt
                    dts += dt
            base += title.packets[index]
        if dts != "DTS":
            yield f"-bsf:{index}"
            yield f"setts=pts={pts}:dts={dts}"
