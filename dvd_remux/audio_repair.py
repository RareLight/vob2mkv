"""Frame alignment and sample-domain repair. No external tool execution."""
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
