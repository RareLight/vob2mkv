"""Plan timestamp changes in source packet order, before Matroska rounding."""
from collections import defaultdict
from dataclasses import dataclass
from typing import Optional

from .analysis import RecoveryError, media, seconds

HZ = 90000  # MPEG program stream clock
TAPER = 8  # Recover one frame of overlap over eight subsequent frames.


@dataclass
class Jump:
    packet: int
    expected: int
    dts: int
    duration: int
    pts: Optional[int]


@dataclass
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


class ClockScan:
    """Retain discontinuities and the last packet of each track, not the film."""

    def __init__(self, title):
        self.title = title
        self.label = title.label
        self.tracks = {s["index"]: s for s in media(title.info)}
        self.previous = {}
        self.references = {}
        self.overlaps = {}
        self.jumps = defaultdict(list)

    def packet(self, idx, n, pts, dts, duration, flags):
        if dts == "N/A":
            return
        now = int(dts)
        step = int(duration) if duration != "N/A" else 0
        presentation = int(pts) if pts != "N/A" else None
        track = self.tracks[idx]
        if idx in self.previous:
            packet, before, length, _ = self.previous[idx]
            delta = now - before
            prior = self.overlaps.pop(idx, None)
            if prior and n == packet + 1 and delta == length + prior.ticks:
                # One bad timestamp, followed immediately by the original cadence.
                prior.last = prior.first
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
                    self.overlaps[idx] = Correction(
                        idx, "overlap", n, n + span, shift, step=step, reference=ref)
                    self.title.clock_repairs.append(self.overlaps[idx])
                else:
                    self.jumps[idx].append(Jump(n, before + length, now, step, presentation))
        if "K" in flags or presentation is None:
            self.references[idx] = n
        self.previous[idx] = (n, now, step, presentation)

    def classify(self, idx, jumps):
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
                    self.title.clock_repairs.append(Correction(
                        idx, "glitch", jump.packet, back.packet - 1, shift, keep_pts))
                    i += 1
                    continue
            if shift <= 0:
                raise RecoveryError(f"{self.label}: unexplained forward gap on stream {idx}")
            resets.append(jump)
        return resets

    def finish(self, notes):
        title = self.title
        resets = [self.classify(idx, self.jumps[idx]) for idx in self.tracks]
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
                    title.clock_repairs.append(Correction(
                        idx, "reset", jump.packet, count - 1, shift))
            start = seconds(title.info, "start_time")
            if start is None:
                raise RecoveryError(f"{self.label}: unknown starting clock")
            end = max((pts if pts is not None else dts) + step
                      for _, dts, step, pts in self.previous.values())
            title.repaired_duration = (end + total) / HZ - start

        for idx, count in zip(self.tracks, title.packets):
            changes = [c for c in title.clock_repairs if c.stream == idx]
            if changes:
                for c in changes:
                    c.last = min(c.last, count - 1)
                notes.append(f"{self.label}: stream {idx} clock repair: "
                             f"{sum(c.kind == 'glitch' for c in changes)} glitches, "
                             f"{sum(c.kind == 'reset' for c in changes)} resets, "
                             f"{sum(c.kind == 'overlap' for c in changes)} overlaps")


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
