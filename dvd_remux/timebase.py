"""Unit conversions shared by packet inspection and player-facing diagnostics."""

HZ = 90000
WRAP_TICKS = 2**33


def ticks_to_seconds(ticks):
    return ticks / HZ


def ticks_to_ms(ticks):
    return ticks / (HZ // 1000)


def samples_to_ms(samples, rate):
    return samples * 1000 / rate


def playback_ms(pts_seconds, origin_ms):
    return max(0, round(pts_seconds * 1000) - origin_ms)
