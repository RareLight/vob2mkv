import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from .test_recovery import CLI
from dvd_remux.indexes import audit


def index(sectors, nav):
    data = bytearray(3 * 2048)
    data[:12] = b"DVDVIDEO-VTS"
    struct.pack_into(">II", data, 224, 1, 2)
    struct.pack_into(">HHIHHII", data, 2048, 1, 0, 19, 1, 256, 0, sectors - 1)
    struct.pack_into(">I", data, 4096, 4 * len(nav) + 3)
    for i, sector in enumerate(nav):
        struct.pack_into(">I", data, 4100 + 4*i, sector)
    return data


def part(start, length, nav):
    data = bytearray(2048 * length)
    for n in nav:
        if not start <= n < start + length:
            continue
        pos = (n - start) * 2048
        data[pos:pos+4] = b"\0\0\1\xba"
        struct.pack_into(">7sI", data, pos+38, b"\0\0\1\xbf\x03\xd4\0", n)
        struct.pack_into(">7sII", data, pos+1024, b"\0\0\1\xbf\x03\xfa\1", 0, n)
    return data


class IndexAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Append a playable, sector-aligned stream to each synthetic NAV region.
        cls.video = subprocess.check_output([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i",
            "color=size=320x240:rate=25:duration=1", "-c:v", "mpeg2video",
            "-f", "vob", "-"])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "original"
        self.dest = self.root / "organized"
        self.a = self.root / "A"
        self.b = self.root / "B"
        self.a.mkdir(parents=True)
        self.b.mkdir()
        for folder, nav in [(self.a, [0,2,4,7,10,12,14,17]),
                            (self.b, [0,1,5,9,11,13,15,18])]:
            length = 10 + len(self.video) // 2048
            nav = [n if n < 10 else n + length - 10 for n in nav]
            (folder / "VTS_01_0.IFO").write_bytes(index(length * 2, nav))
            (folder / "VTS_01_0.BUP").write_bytes(index(length * 2, nav))
            (folder / "VTS_01_1.VOB").write_bytes(part(0, 10, nav) + self.video)
            other = self.b if folder == self.a else self.a
            (other / "VTS_01_2.VOB").write_bytes(part(length, 10, nav) + self.video)

    def audit(self, *args, answer="", status=0):
        result = subprocess.run([sys.executable, str(CLI), str(self.root), *args], input=answer, text=True,
                                capture_output=True, timeout=20)
        self.assertEqual(result.returncode, status, result.stdout+result.stderr)
        return result.stdout+result.stderr

    def test_cross_folder_confirmation_and_no_overwrite(self):
        original = {p: hashlib.sha256(p.read_bytes()).digest()
                    for p in self.root.rglob("*") if p.is_file()}
        log = self.audit("--dry-run", answer="Y\n")
        self.assertIn("Corrections proposed only  2 VOB name or location changes, 0 IFO/BUP rebuilds", log)
        self.assertIn("B/VTS_01_2.VOB -> A/VTS_01_2.VOB", log)
        self.assertNotIn("(Y)es", log)
        # Preview reads original bytes in the proposed, corrected order.
        self.assertIn("organized/A/VTS_01_2.VOB (from B/VTS_01_2.VOB)", log)
        self.assertIn("(Y)es", self.audit())
        self.assertFalse(self.dest.exists())
        cancelled = self.audit(answer="no\n")
        self.assertIn("Run summary — stopped, no files written", cancelled)
        self.assertIn("Corrections proposed only", cancelled)
        self.assertFalse(self.dest.exists())
        log = self.audit(answer="yEs\n")
        self.assertIn("Corrections made in verified copies  2 VOB name or location changes, 0 IFO/BUP rebuilds", log)
        self.assertIn("Organized copies  8 files", log)
        self.assertTrue((self.root / "output.mkv").exists())
        for folder, other in [(self.a,self.b), (self.b,self.a)]:
            out = self.dest / folder.name
            self.assertEqual((out/"VTS_01_2.VOB").read_bytes(), (other/"VTS_01_2.VOB").read_bytes())
            self.assertEqual((out/"VTS_01_0.IFO").read_bytes(), (folder/"VTS_01_0.IFO").read_bytes())
        before = (self.dest / "A/VTS_01_2.VOB").stat().st_ino
        self.assertIn("already exists", self.audit(answer="Y\n"))
        self.assertEqual((self.dest / "A/VTS_01_2.VOB").stat().st_ino, before)
        self.assertEqual(original, {p: hashlib.sha256(p.read_bytes()).digest()
                                    for p in self.root.rglob("*") if p.is_file() and self.dest not in p.parents and p.suffix not in (".mkv", ".sha256")})

    def test_swapped_ifos_and_scattered_vobs(self):
        a, b = (p / "VTS_01_0.IFO" for p in (self.a, self.b))
        first, second = a.read_bytes(), b.read_bytes()
        a.write_bytes(second)
        b.write_bytes(first)
        self.audit(answer="Y\n")
        self.assertEqual((self.dest / "A/VTS_01_0.IFO").read_bytes(), first)
        self.assertEqual((self.dest / "B/VTS_01_0.IFO").read_bytes(), second)
        self.assertEqual((self.dest / "A/VTS_01_2.VOB").read_bytes(),
                         (self.b / "VTS_01_2.VOB").read_bytes())
        self.assertEqual(a.read_bytes(), second)
        self.assertEqual(b.read_bytes(), first)

    def test_indexes_together_away_from_complete_vob_sets(self):
        a, b = (p / "VTS_01_2.VOB" for p in (self.a, self.b))
        first, second = a.read_bytes(), b.read_bytes()
        a.write_bytes(second)
        b.write_bytes(first)
        for ext in ("IFO", "BUP"):
            (self.b / f"VTS_01_0.{ext}").rename(self.a / f"VTS_01_0-2.{ext}")
        result = audit(self.root)
        self.assertEqual(result.status, "misplaced")
        self.assertEqual(result.plan[Path("B/VTS_01_0.IFO")][0], Path("A/VTS_01_0-2.IFO"))

    def test_both_discs_vobs_in_one_folder(self):
        for part_number in (1, 2):
            (self.b / f"VTS_01_{part_number}.VOB").rename(self.a / f"extra-{part_number}.VOB")
        result = audit(self.root)
        self.assertEqual(result.status, "misplaced")
        self.assertEqual(result.plan[Path("B/VTS_01_1.VOB")][0], Path("A/extra-1.VOB"))
        self.assertEqual(result.plan[Path("B/VTS_01_2.VOB")][0], Path("A/VTS_01_2.VOB"))

    def test_missing_or_ambiguous_never_copied(self):
        (self.b / "VTS_01_2.VOB").unlink()
        for args, status in [(("--dry-run",), 0), (("--strict",), 1)]:
            log = self.audit(*args, status=status)
            summary = log.split("Run summary — ")[-1]
            self.assertIn("Why the index audit stopped", summary)
            self.assertIn("A/VTS_01_0.IFO", summary)
            self.assertIn("gap", summary)
            self.assertIn("No files reorganized", summary)
        (self.b / "duplicate.vob").write_bytes((self.a/"VTS_01_2.VOB").read_bytes())
        self.audit(answer="Y\n")
        self.assertFalse(self.dest.exists())

    def test_invalid_index_falls_back_to_backup_but_conflicts_stop(self):
        bad = self.b / "VTS_01_0.IFO"
        bad.write_bytes(b"DVDVIDEO-VTS")
        self.assertIn("1 IFO/BUP rebuild", self.audit())
        bad.write_bytes((self.a/"VTS_01_0.IFO").read_bytes())
        self.assertIn("Index audit unresolved", self.audit(answer="Y\n"))
        self.assertFalse(self.dest.exists())

    def test_partial_match_is_reported_but_not_copied(self):
        (self.a / "VTS_01_1.VOB").write_bytes(part(0, 10, [0,2,7]) + self.video)
        log = self.audit(answer="Y\n")
        self.assertIn("3/4", log)
        self.assertNotIn("(Y)es", log)
        self.assertFalse(self.dest.exists())

    def test_good_collection_is_audited_without_prompt(self):
        self.audit(answer="Y\n")
        log = self.audit("--dry-run")
        self.assertIn("NAV blocks matched", log)
        proc = subprocess.run([sys.executable, str(CLI), str(self.dest)], input="Y\n",
                              capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("Index audit: passed", proc.stdout)
        self.assertIn("No file organization or IFO/BUP corrections indicated.", proc.stdout)
        self.assertNotIn("(Y)es", proc.stdout)
        self.assertFalse((self.dest / "organized").exists())

    def test_parent_audit_report_records_evidence_and_join(self):
        self.audit(answer="Y\n")
        target = self.root.parent / "check.mkv"
        subprocess.run([sys.executable, str(CLI), str(self.dest), "--report", str(target)],
                       capture_output=True, check=True, timeout=20)
        self.assertTrue(target.exists())
        report = json.loads(target.with_suffix(".report.json").read_text())
        self.assertEqual(report["index_audit"]["status"], "passed")
        self.assertEqual(len(report["index_audit"]["matches"]), 4)
        self.assertEqual(len(report["inputs"]), 4)
        self.assertEqual(len(report["outputs"]), 1)
        self.assertEqual(report["outputs"][0]["status"], "passed")
