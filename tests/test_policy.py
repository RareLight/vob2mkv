"""Recovery permissions apply only to completed, classified checks."""
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from dvd_remux import diagnostics, summary
from dvd_remux.analysis import RecoveryError


class Policy(unittest.TestCase):
    def test_probe_requires_positive_evidence_of_invalid_media(self):
        from dvd_remux.analysis import probe
        for data in (b'{"error":{"code":-5,"string":"Input/output error"}}',
                     b'{}', b'{"error":', b''):
            result = subprocess.CompletedProcess([], 1, data, b"")
            with self.subTest(data=data), patch("subprocess.run", return_value=result), \
                    self.assertRaisesRegex(RecoveryError, "ffprobe.*part.vob"):
                probe([Path("part.vob")])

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

    def test_missing_decoder_or_unclassified_failure_with_diagnostics(self):
        for message in (b"Decoder (codec ac3) not found for input stream #0:1",
                        b"Failed to initialize output", b"Decoder unavailable",
                        b"corrupt decoded frame\nError opening output file"):
            for events in ([], [{"category": "audio_crc"}]):
                def fail(*args, **kwargs):
                    kwargs["stderr"].write(message)
                    return subprocess.CompletedProcess([], 1)
                with self.subTest(message=message, events=events), \
                        patch("subprocess.run", side_effect=fail), \
                        patch.object(diagnostics, "inspect_errors", return_value=events), \
                        self.assertRaises(RecoveryError):
                    diagnostics.decode(Path("bad.mkv"), {"streams": []})

    def test_fatal_scan_error_anywhere_in_long_damage_log(self):
        damage = b"[ac3] frame CRC mismatch\n" * 3000
        failure = b"Decoder (codec ac3) not found for input stream #0:2\n"
        for offset in (0, 65536 - failure.index(b"not found") - 3, len(damage)):
            def fail(*args, **kwargs):
                kwargs["stderr"].write(damage[:offset] + failure + damage[offset:])
                return subprocess.CompletedProcess([], 1)
            with self.subTest(offset=offset), patch("subprocess.run", side_effect=fail), \
                    patch.object(diagnostics, "inspect_errors") as inspect:
                with self.assertRaisesRegex(RecoveryError, "not found") as caught:
                    diagnostics.decode(Path("bad.mkv"), {"streams": []})
                inspect.assert_not_called()
                self.assertLess(len(str(caught.exception)), 4096)

    def test_damage_after_long_log_prefix_is_still_located(self):
        def fail(*args, **kwargs):
            kwargs["stderr"].write(b"decoder context\n" * 5000 + b"CRC mismatch\n")
            return subprocess.CompletedProcess([], 1)
        events = [{"category": "audio_crc"}]
        with patch("subprocess.run", side_effect=fail), \
                patch.object(diagnostics, "inspect_errors", return_value=events):
            self.assertEqual(diagnostics.decode(Path("bad.mkv"), {"streams": []}), events)

    def test_mode_matrix(self):
        from dvd_remux.findings import Finding, decide
        advisory = Finding("source_drift", "review")
        damage = Finding("audio_crc", "CRC", severity="damage")
        for recover, force in ((False, False), (True, False), (True, True)):
            self.assertEqual(decide([advisory], recover, force).status, "passed")
            if recover:
                self.assertEqual(decide([damage], recover, force).status, "damaged")
            else:
                with self.assertRaises(RecoveryError):
                    decide([damage], recover, force)
            exceptions = []
            for code in ("packet_count", "packet_hash", "ordinal_loss", "audio_timing"):
                item = Finding(code, code, severity="mismatch")
                exceptions.append(item)
                if not force:
                    with self.assertRaises(RecoveryError):
                        decide([item], recover, force)
                for fatal in ("scan", "anchors", "video_timing", "pcm", "manifest", "copy"):
                    with self.assertRaises(RecoveryError):
                        decide([item, Finding(fatal, fatal, severity="fatal")], recover, force)
            if force:
                result = decide(exceptions + [damage], recover, force)
                self.assertEqual(result.status, "damaged")
                self.assertEqual(result.accepted, tuple(exceptions))
                with self.assertRaises(RecoveryError):
                    decide([Finding("unknown", "unknown", severity="mismatch")], recover, force)
        with self.assertRaises(RecoveryError):
            decide([advisory], strict=True)
