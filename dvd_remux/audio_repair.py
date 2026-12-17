"""Frame alignment and sample-domain repair. No external tool execution."""
from array import array
from dataclasses import dataclass
import math
import statistics

from .analysis import RecoveryError

RATE = 48000
FRAME = 1536  # 32 ms AC-3


def align_frames(times, clean, alt, codec, rate):
    """Decode ledgers are keyed by absolute sample position, including priming."""
    ms = rate // 1000
    if not times or any(b < a or (a == b and not codec.startswith("pcm"))
                        for a, b in zip(times, times[1:])):
        raise RecoveryError("Missing or overlapping audio timestamps")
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
    return times, lengths


MS = RATE // 1000
WINDOW = 4 * MS


def features(samples):
    # First differences emphasize abrupt changes and high-frequency energy.
    changes = [x - y for x, y in zip(samples[1:], samples)] or [0]
    return (max(map(abs, changes)),
            math.sqrt(sum(v*v for v in changes) / len(changes)),
            math.sqrt(sum(v*v for v in samples) / len(samples)))


def assess_window(samples, baseline):
    if not samples or any(not math.isfinite(x) or abs(x) > 1 for x in samples):
        return "invalid samples"
    peak, hf, rms = baseline or (.08, .015, .08)
    jump, noise, level = features(samples)
    if jump > max(.08, 4 * peak):
        return "isolated step"
    if noise > max(.012, 4 * hf) and noise > .3 * level:
        return "high frequency burst"
    if level > max(.1, 6 * rms):
        return "level spike"
    return None


def detect(samples, neighbors, channels):
    """Apply the existing 48 kHz compressed-frame detector only on fallback."""
    length = len(samples)//channels
    flagged = set()
    for channel in range(channels):
        data = samples[channel::channels]
        nearby = [features(n[channel::channels]) for n in neighbors]
        baseline = tuple(map(statistics.median, zip(*nearby))) if nearby else None
        for start in range(0, length, WINDOW):
            if assess_window(data[max(0, start-1):start+WINDOW], baseline):
                flagged.add(start)
    return [(start, min(length, start + WINDOW)) for start in sorted(flagged)]


@dataclass(frozen=True)
class AudioEdit:
    action: str
    start: int
    end: int
    channels: tuple
    reason: str


def edited_samples(edits, channels):
    def union(ranges):
        end = total = 0
        for span in ranges:
            total += max(0, span.end - max(span.start, end))
            end = max(end, span.end)
        return total

    ordered = sorted(edits, key=lambda e: e.start)
    return union(ordered), [union(e for e in ordered if c in e.channels) for c in range(channels)]


def window(file, first, length, channels):
    file.seek(first * channels * 4)
    samples = array("f", file.read(length * channels * 4))
    if len(samples) != length * channels:
        raise RecoveryError("Truncated PCM window")
    return samples


def plan_edits(out, holes, first, stop, channels, ms, bridge):
    """Resolve half-open holes and both fade shoulders on the output grid."""
    scope = tuple(range(channels))
    remaining = []
    for a, b in holes:
        if bridge and b-a <= 4*ms and first < a and b < stop:
            left = window(out, a-first-1, 1, channels)
            right = window(out, b-first, 1, channels)
            if all(math.isfinite(x) and abs(x) <= 1 for x in [*left,*right]):
                yield AudioEdit("interpolate", a-first, b-first, scope, "bounded hole")
                continue
        remaining.append((a-first, b-first))
    for i, (a, b) in enumerate(remaining):
        left = remaining[i-1][1] if i else 0
        right = remaining[i+1][0] if i+1 < len(remaining) else stop-first
        before, after = min(2*ms, (a-left)//2), min(2*ms, (right-b)//2)
        if before:
            yield AudioEdit("fade_out", a-before, a, scope, "silence boundary")
        yield AudioEdit("silence", a, b, scope, "missing or disruptive samples")
        if after:
            yield AudioEdit("fade_in", b, b+after, scope, "silence boundary")


def render_audio(out, edit, channels):
    start, length = edit.start, edit.end-edit.start
    if start < 0 or length <= 0:
        raise RecoveryError("Invalid audio edit")
    if edit.action == "silence":
        out.seek(start*channels*4)
        while length:
            n = min(length, 65536)
            out.write(bytes(n*channels*4))
            length -= n
        return
    if edit.action == "interpolate":
        left = window(out, start-1, 1, channels)
        right = window(out, edit.end, 1, channels)
        data = array("f")
        for j in range(1, length+1):
            mix = .5-.5*math.cos(math.pi*j/(length+1))
            data.extend(x+(y-x)*mix for x,y in zip(left,right))
    elif edit.action in ("fade_in", "fade_out"):
        data = window(out, start, length, channels)
        for j in range(length):
            position = length-1-j if edit.action == "fade_out" else j
            gain = math.sin(math.pi * position / (2*length))**2
            for k in edit.channels:
                data[j*channels+k] *= gain
    else:
        raise RecoveryError("Unknown audio edit")
    out.seek(start*channels*4)
    out.write(data.tobytes())


def smooth_join(file, position, channels):
    """Bridge an isolated step at a decoder boundary over one millisecond."""
    half = MS // 2
    offset = (position - half) * channels * 4
    file.seek(offset)
    data = array("f", file.read(MS * channels * 4))
    changed = []
    for c in range(channels):
        x = data[c::channels]
        step = abs(x[half] - x[half - 1])
        typical = statistics.median(abs(x[j] - x[j-1]) for j in range(1, MS) if j != half)
        if step > max(.025, min(.1, 6 * typical)):
            for j in range(1, MS - 1):
                blend = .5 - .5 * math.cos(math.pi * j / (MS - 1))
                data[j * channels + c] = x[0] * (1 - blend) + x[-1] * blend
            changed.append(c)
    if changed:
        file.seek(offset)
        file.write(data.tobytes())
    return tuple(changed)


def prepare(folder, times, channels, good, fallback, lengths=None, bridges=None, rate=RATE, overlaps=None, edits=None):
    edits = [] if edits is None else edits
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
                edits.append(AudioEdit("blend", at-times[0], previous-times[0],
                                       tuple(range(channels)), "overlapping PCM"))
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

        spans = list(plan_edits(out, muted, times[0], previous, channels, ms, bridges is not None))
        muted = []
        for edit in sorted(spans, key=lambda e: e.action != "interpolate"):
            render_audio(out, edit, channels)
            edits.append(edit)
            a, b = edit.start+times[0], edit.end+times[0]
            if edit.action == "silence":
                muted.append((a,b))
            elif edit.action == "interpolate":
                bridges.append({"start_ms": a/ms, "end_ms": b/ms})
        joins = []
        for ts in sorted(edges):
            if (ts-times[0] < MS//2 or previous-ts < MS//2 or
                    any(a <= ts <= b for a,b in muted)):
                continue
            changed = smooth_join(out, ts-times[0], channels)
            if changed:
                first = ts-times[0]-MS//2
                edits.append(AudioEdit("smooth", first+1, first+MS-1, changed, "decoder transition"))
                joins.append(ts/ms)
    edits.sort(key=lambda edit: edit.start)
    return kept, [{"start_ms": a/ms, "end_ms": b/ms} for a,b in muted], joins
