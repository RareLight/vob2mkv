"""Recovery permissions apply only to completed, classified checks."""
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from dvd_remux import diagnostics, summary
from dvd_remux.analysis import RecoveryError


class Policy(unittest.TestCase):
    def test_findings_render_consistently(self):
        events = diagnostics.locations(["packet|2|1", "[error] CRC mismatch",
                                        "[error] CRC mismatch", "frame", "[error] failure"],
                                       dict(streams=[dict(index=2, codec_type="audio")]))
        crc, other = diagnostics.describe_errors(Path("archive.mkv"), events)
        self.assertEqual((crc.category, crc.track, crc.seconds), ("audio_crc", 2, 1))
        self.assertEqual((other.category, other.seconds), ("decoder", None))
        self.assertEqual(len(events[0]["messages"]), 1)
        self.assertEqual(summary.console_messages([crc, other]), [str(crc), str(other)])
        self.assertEqual(json.loads(json.dumps([crc], default=str)), [str(crc)])
        self.assertIn("2 review points", summary.decode_totals(events))

    def test_failed_scan_is_never_media_damage(self):
        for exit_code, message in ((1, b"Unknown decoder"), (-9, b""), (1, b"No space left")):
            def fail(*args, **kwargs):
                kwargs["stderr"].write(message)
                return subprocess.CompletedProcess([], exit_code)
            with patch("subprocess.run", side_effect=fail), self.assertRaises(RecoveryError):
                diagnostics.decode(Path("bad.mkv"), {"streams": []})
