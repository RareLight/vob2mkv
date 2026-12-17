"""Check every A/V presentation timestamp against the planned input timeline."""
from contextlib import ExitStack
import struct
import subprocess
import tempfile

from .analysis import RecoveryError, media
from .clocks import TAPER
from .timebase import HZ
from .remux import playlist

STAMP = struct.Struct("<dd")
# Independent millisecond rounding at two points plus 90 kHz tick rounding.
TOLERANCE_MS = 1 + 2000 / HZ


def expected_pts(pts, dts, n, changes):
    """All setts terms use the original timestamps, even where repairs overlap."""
    delta = 0
    for c in changes:
        if c.reference == n:
            delta += dts - pts + (c.first - n) * c.step
        if c.first <= n <= c.last and not c.dts_only:
            if c.kind == "overlap":
                elapsed = (n - c.first - 1) * c.step + pts - dts
                delta += max(0, c.ticks - max(0, elapsed) / TAPER)
            else:
                delta += c.ticks
    return (pts + delta) / HZ


class Timing:
    """Allow one common origin change. Independent track origins would hide drift."""

    def __init__(self, titles, stack: ExitStack):
        tracks = media(titles[0].info)
        self.checked = [0] * len(tracks)
        self.low = self.high = None
        self.video = {i for i, s in enumerate(tracks) if s["codec_type"] == "video"}
        self.video_low = self.video_high = None
        self.complete = True
        self.anchors = 0
        self.anchor_low = self.anchor_high = None
        self.intentional = 0.0
        self.files = [stack.enter_context(tempfile.SpooledTemporaryFile(max_size=1024**2))
                      for _ in tracks]
        # A second demux pass generates missing PTS (including B frames), using
        # the title durations established during inventory. No output is read here.
        by_index = {s["index"]: i for i, s in enumerate(tracks) if s["codec_type"] != "subtitle"}
        positions = {idx: (0, 0) for idx in by_index}
        changes = {(j, idx): [c for c in t.clock_repairs if c.stream == idx]
                   for j, t in enumerate(titles) for idx in by_index}
        cmd = ["ffprobe", "-v", "fatal", "-fflags", "+genpts", "-protocol_whitelist",
               "file,pipe,concat", "-f", "concat", "-safe", "0", "-show_entries",
               "packet=stream_index,pts,dts", "-of", "compact=p=0:nk=1", "pipe:0"]
        with tempfile.TemporaryFile() as plan:
            plan.write("".join(playlist(titles)).encode())
            plan.seek(0)
            with subprocess.Popen(cmd, stdin=plan, stdout=subprocess.PIPE, text=True) as proc:
                try:
                    for line in proc.stdout:
                        fields = line.strip().split("|")
                        if not fields[0].isdigit() or int(fields[0]) not in by_index:
                            continue
                        idx = int(fields[0])
                        i = by_index[idx]
                        j, n = positions[idx]
                        if j == len(titles) or fields[1] == "N/A":
                            raise RecoveryError(f"Unverifiable source presentation timing on track {i}")
                        pts = int(fields[1])
                        dts = int(fields[2]) if fields[2] != "N/A" else pts
                        stamp = expected_pts(pts, dts, n, changes[j, idx])
                        # Compare untouched positions (including DTS-only edits)
                        # directly to observed input PTS, independent of setts.
                        # The concat probe has already applied title offsets.
                        trusted = not any(not c.dts_only and (c.first <= n <= c.last or
                                          c.reference == n) for c in changes[j, idx])
                        raw = pts / HZ
                        if not trusted:
                            self.intentional = max(self.intentional, abs(stamp-raw)*1000)
                        self.files[i].write(STAMP.pack(stamp, raw if trusted else float("nan")))
                        positions[idx] = (j + 1, 0) if n + 1 == titles[j].packets[i] else (j, n + 1)
                except BaseException:
                    proc.kill()
                    raise
                if proc.wait() or any(j != len(titles) for j, _ in positions.values()):
                    raise RecoveryError("Incomplete source presentation timing scan")
        for f in self.files:
            f.seek(0)

    def check(self, track, pts):
        raw = self.files[track].read(STAMP.size)
        if not raw:
            self.complete = False
            return
        if pts == "N/A":
            raise RecoveryError(f"Missing presentation timing on track {track}")
        target, anchor = STAMP.unpack(raw)
        offset = (float(pts) - target) * 1000
        if anchor == anchor:  # NaN marks an intentional presentation edit.
            delta = (float(pts)-anchor)*1000
            self.anchors += 1
            self.anchor_low = delta if self.anchor_low is None else min(self.anchor_low, delta)
            self.anchor_high = delta if self.anchor_high is None else max(self.anchor_high, delta)
        self.low = offset if self.low is None else min(self.low, offset)
        self.high = offset if self.high is None else max(self.high, offset)
        if track in self.video:
            self.video_low = offset if self.video_low is None else min(self.video_low, offset)
            self.video_high = offset if self.video_high is None else max(self.video_high, offset)
        self.checked[track] += 1

    def report(self):
        if self.low is None or self.video_low is None:
            raise RecoveryError("Incomplete presentation timing comparison")
        return {"complete": self.complete and not any(f.read(1) for f in self.files),
                "trusted_packets": self.anchors,
                "anchor_error_ms": self.anchor_high-self.anchor_low if self.anchors else None,
                "max_intentional_shift_ms": self.intentional,
                "checked_packets": self.checked, "max_relative_error_ms": self.high - self.low,
                "video_error_ms": self.video_high - self.video_low,
                "tolerance_ms": TOLERANCE_MS}
