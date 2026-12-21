"""A shared manager is an optional reconstruction, never an inferred original."""
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from dvd_remux.fixity import check_manifest
from dvd_remux.indexes import audit, SECTOR
from .test_indexes import index, part
from .test_placement import manager, pair, title
from .test_recovery import CLI


def commands(*codes):
    pgc = bytearray(244)
    struct.pack_into(">H", pgc, 228, 236)
    struct.pack_into(">HHHH", pgc, 236, len(codes), 0, 0, 7+8*len(codes))
    return pgc + bytes.fromhex("".join(codes))


def menus(entry, chain):
    data = bytearray(32)+chain
    struct.pack_into(">HHI2sHI", data, 0, 1, 0, len(data)-1, b"en", 0x80, 16)
    struct.pack_into(">HHIII", data, 16, 1, 0, len(data)-17, entry<<24, 16)
    return data.ljust(SECTOR, b"\0")


def shared_pair(root, video=b""):
    root.mkdir(parents=True, exist_ok=True)
    size = len(video)//SECTOR
    for folder, nav in (("A", [0, 2, 6, 9]), ("B", [0, 3, 6, 10])):
        vts = title(nav, length=12+size)
        pair(root/folder, "VTS_01_0", vts)
        (root/folder/"part.VOB").write_bytes(part(0, 12, nav)+video)
    info = manager(vts, starts=[100])
    first = commands("7100000100000000", "3006000000420000")
    struct.pack_into(">II", info, 128, 1023+len(first), 1024)
    info[1024:1024+len(first)] = first
    info += menus(0x82, commands("3002000000010000"))
    info += index(2+size, [0])[SECTOR:]
    for offset, value in ((12, 13+size), (28, 5), (192, 6), (200, 3), (216, 4), (220, 5)):
        struct.pack_into(">I", info, offset, value)
    pair(root, "VIDEO_TS", info)
    (root/"VIDEO_TS.VOB").write_bytes(part(0, 2, [0])+video)
    return info


class SharedManagerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.video = subprocess.check_output([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=320x240:duration=1",
            "-c:v", "mpeg2video", "-f", "vob", "-"])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dest = self.root/"organized"
        self.info = shared_pair(self.root, self.video)

    def run_cli(self, *args, answer="y\ny\n"):
        proc = subprocess.run([sys.executable, str(CLI), str(self.root), "--recover", *args],
                              input=answer, capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stdout+proc.stderr)
        return proc.stdout+proc.stderr

    def test_strict_shared_ownership_warning_precedes_copy(self):
        for options in (["--dry-run"], []):
            result = subprocess.run([sys.executable, str(CLI), str(self.root), "--strict", *options],
                                    input="y\ny\n", capture_output=True, text=True)
            self.assertEqual(result.returncode, 1)
            self.assertIn("original ownership", result.stderr)
            self.assertNotIn("Reorganize files?", result.stdout)
            self.assertFalse(self.dest.exists())

    def test_optional_copy_and_hashes(self):
        log = self.run_cli("--dry-run")
        self.assertIn("Shared manager", log)
        self.assertNotIn("(Y)es", log)
        self.assertFalse(self.dest.exists())
        self.run_cli(answer="y\nn\n")
        self.assertFalse(self.dest.exists())
        log = self.run_cli("--report", "--include-menus")
        self.assertIn("Inferred reconstruction", log)
        for folder in ("A", "B"):
            for p in self.root.glob("VIDEO_TS.*"):
                self.assertEqual(p.read_bytes(), (self.dest/folder/p.name).read_bytes())
            self.assertEqual(audit(self.dest/folder).status, "passed")
        self.assertFalse((self.dest/"VIDEO_TS.IFO").exists())
        report = json.loads((self.root/"output.report.json").read_text())
        self.assertEqual(sum(Path(p).name == "VIDEO_TS.VOB" for p in report["inputs"]), 1)
        result = report["index_audit"]
        self.assertEqual(result["managers"][0]["inferred_destinations"], ["A", "B"])
        coverage = result["organization"]
        self.assertEqual((coverage["covered_files"], coverage["planned_files"]), (9, 12))
        self.assertEqual(coverage["missing_manager_folders"], [])
        self.assertTrue(coverage["verified"])
        check_manifest(self.root/"output.sha256")

    def test_copy_estimate_tracks_shared_manager_choice(self):
        original = sum(p.stat().st_size for p in self.root.rglob("*") if p.is_file())
        manager_bytes = sum(p.stat().st_size for p in self.root.glob("VIDEO_TS.*"))
        for answer, size in (("n", original), ("y", original + manager_bytes)):
            log = self.run_cli(answer=answer+"\nn\n")
            self.assertIn(f"Selected organized copies: {size:,} bytes", log)
            self.assertFalse(self.dest.exists())

    def test_decline_preserves_parent(self):
        self.run_cli("--report", answer="\ny\n")
        self.assertTrue((self.dest/"VIDEO_TS.IFO").exists())
        self.assertFalse((self.dest/"A/VIDEO_TS.IFO").exists())

    def test_unverified_targets_and_unsupported_commands(self):
        for code in ("3002000000020000", "3006000101830000", "20d4000400310002",
                     "0001000000000002", "ffffffffffffffff"):
            with self.subTest(code=code):
                self.info[3*SECTOR:4*SECTOR] = menus(0x82, commands(code))
                pair(self.root, "VIDEO_TS", self.info)
                self.assertNotIn("shared_candidates", audit(self.root).managers[0])

    def test_interactive_menu_or_incomplete_pair_is_never_offered(self):
        self.assertIn("shared_candidates", audit(self.root).managers[0])
        menu = self.root/"VIDEO_TS.VOB"
        data = bytearray(menu.read_bytes())
        data[0x8e] = 1
        menu.write_bytes(data)
        self.assertNotIn("shared_candidates", audit(self.root).managers[0])
        data[0x8e] = 0
        menu.write_bytes(data)
        (self.root/"VIDEO_TS.BUP").unlink()
        self.assertNotIn("shared_candidates", audit(self.root).managers[0])

    def test_root_menu_jump_needs_an_entry_on_every_disc(self):
        self.info[3*SECTOR:4*SECTOR] = menus(0x82, commands("3006000101830000"))
        pair(self.root, "VIDEO_TS", self.info)
        for folder, nav in (("A", [0, 1, 3]), ("B", [0, 2, 3])):
            disc = self.root/folder
            data = bytearray((disc/"VTS_01_0.IFO").read_bytes())
            data += menus(0x83, commands("3001000000000000"))
            data += index(4, nav)[SECTOR:]
            struct.pack_into(">I", data, 12, 31+len(self.video)//SECTOR)
            struct.pack_into(">I", data, 28, 7)
            struct.pack_into(">II", data, 192, 8, 12)
            struct.pack_into(">I", data, 208, 5)
            struct.pack_into(">II", data, 216, 6, 7)
            pair(disc, "VTS_01_0", data)
            (disc/"VTS_01_0.VOB").write_bytes(part(0, 4, nav))
        self.assertIn("shared_candidates", audit(self.root).managers[0])
        data[5*SECTOR+24] = 0x87
        pair(disc, "VTS_01_0", data)
        self.assertNotIn("shared_candidates", audit(self.root).managers[0])

    def test_existing_disc_manager_rules_out_sharing(self):
        pair(self.root/"A", "VIDEO_TS", self.info)
        (self.root/"A/VIDEO_TS.VOB").write_bytes((self.root/"VIDEO_TS.VOB").read_bytes())
        self.assertFalse(any("shared_candidates" in m for m in audit(self.root).managers))
