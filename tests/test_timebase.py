"""Pristine clocks and raw FFprobe rows, independent of the filter builder."""
from dataclasses import FrozenInstanceError
import unittest

from dvd_remux.analysis import RecoveryError, Title


class TimeTests(unittest.TestCase):
    def test_time_domains(self):
        from dvd_remux.timebase import (HZ, WRAP_TICKS, playback_ms, samples_to_ms,
                                        ticks_to_seconds)
        self.assertEqual(ticks_to_seconds(90000), 1)
        self.assertEqual(ticks_to_seconds(WRAP_TICKS), 2**33/90000)
        self.assertEqual(ticks_to_seconds(-1), -1/HZ)
        for rate in (48000, 96000):
            self.assertEqual(samples_to_ms(rate//1000, rate), 1)
            self.assertEqual(samples_to_ms(1, rate), 1000/rate)
        self.assertEqual(playback_ms(5.0123, 5000), 12)
        self.assertEqual(playback_ms(-.01, 0), 0)

    def test_packet_identity(self):
        from dvd_remux.analysis import packets
        info = dict(streams=[dict(index=0, codec_type="data"),
                             dict(index=3, codec_type="audio"),
                             dict(index=1, codec_type="video")])
        sha = "SHA256:" + "ab"*32
        lines = ["0|N/A", "3|N/A|-5|90|25|N/A|K_|"+sha, "1|2|1|3|8|12|__|"+sha]
        a, v = packets(lines, info, "test", False)
        self.assertEqual((a.index, a.track, a.number, a.pts_ticks), (3, 0, 0, "N/A"))
        self.assertEqual((v.track, v.position, v.size), (1, "12", "8"))
        self.assertEqual(v.digest, bytes.fromhex("ab"*32))
        for bad in ("3|1|2|3", "3|1|2|3|4|5|K|SHA256:aa", "4|0|0|0|"+sha):
            with self.assertRaises(RecoveryError):
                list(packets([bad], info, "test", False))
