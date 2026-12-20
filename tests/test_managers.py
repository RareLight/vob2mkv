"""Archival organization is independent of the tracks selected for the MKV."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from dvd_remux.analysis import RecoveryError
from dvd_remux.fixity import check_manifest
from dvd_remux.indexes import SECTOR, audit, organize
from .test_indexes import index, part
from .test_recovery import CLI


def manager(chapters, nav=(), length=0):
    data = bytearray((4 if nav else 2)*SECTOR)
    data[:12] = b"DVDVIDEO-VMG"
    struct.pack_into(">I", data, 28, len(data)//SECTOR-1)
    struct.pack_into(">H", data, 62, 1)
    struct.pack_into(">I", data, 196, 1)
    struct.pack_into(">HHIBBHHBBI", data, SECTOR, 1, 0, 19, 0, 1, chapters, 0, 1, 1, 50)
    if nav:
        struct.pack_into(">I", data, 192, 4)
        struct.pack_into(">II", data, 216, 2, 3)
        data[2*SECTOR:] = index(length, nav)[SECTOR:]
    return data


class ManagerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.video = subprocess.check_output([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=320x240:duration=1",
            "-c:v", "mpeg2video", "-f", "vob", "-"])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dest = self.root/"organized"

    def disc(self, folder, chapters=2, menu=True, misnamed=True):
        folder.mkdir(exist_ok=True)
        nav = [0, 1, 4, chapters+5]
        data = index(12+len(self.video)//SECTOR, nav) + bytes(SECTOR)
        struct.pack_into(">I", data, 200, 3)
        struct.pack_into(">HHII", data, 3*SECTOR, 1, 0, 11+4*chapters, 12)
        for i in range(chapters):
            struct.pack_into(">HH", data, 3*SECTOR+12+4*i, 1, i+1)
        name = "part.VOB" if misnamed else "VTS_01_1.VOB"
        (folder/name).write_bytes(part(0, 12, nav)+self.video)
        info = manager(chapters, [0] if menu else [], 2+len(self.video)//SECTOR)
        for ext in ("IFO", "BUP"):
            (folder/f"VTS_01_0.{ext}").write_bytes(data)
            (folder/f"VIDEO_TS.{ext}").write_bytes(info)
        if menu:
            (folder/"VIDEO_TS.VOB").write_bytes(part(0, 2, [0])+self.video)

    def run_cli(self, *args, answer="y\n"):
        proc = subprocess.run([sys.executable, str(CLI), str(self.root), *args], input=answer,
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stdout+proc.stderr)
        return proc.stdout + proc.stderr

    def test_preserve_without_muxing_menus(self):
        self.disc(self.root)
        self.assertIn("3 manager files", self.run_cli("--dry-run"))
        self.assertFalse(self.dest.exists())
        self.run_cli(answer="n\n")
        self.assertFalse(self.dest.exists())
        log = self.run_cli("--report")
        self.assertIn("6/6 source files", log)
        for p in self.root.glob("VIDEO_TS.*"):
            self.assertEqual(p.read_bytes(), (self.dest/p.name).read_bytes())
        report = json.loads((self.root/"output.report.json").read_text())
        self.assertEqual([Path(p).name for p in report["inputs"]], ["VTS_01_1.VOB"])
        self.assertEqual([Path(p).name for p in report["excluded"]], ["VIDEO_TS.VOB"])
        result = report["index_audit"]
        self.assertTrue(result["organization"]["verified"])
        self.assertEqual(result["managers"][0]["status"], "matched")
        self.assertEqual(audit(self.dest).status, "passed")
        manifest = self.root/"output.sha256"
        check_manifest(manifest)
        (self.dest/"VIDEO_TS.BUP").write_bytes(b"changed")
        with self.assertRaises(RecoveryError):
            check_manifest(manifest)

    def test_menu_selection_only_affects_remux(self):
        self.disc(self.root)
        self.run_cli("--include-menus", "--report")
        report = json.loads((self.root/"output.report.json").read_text())
        self.assertEqual(len(report["inputs"]), 2)
        self.assertEqual(len(list(self.dest.iterdir())), 6)

    def test_repair_missing_and_invalid_manager_in_either_direction(self):
        self.disc(self.root, menu=False, misnamed=False)
        for ext in ("IFO", "BUP"):
            target = self.root/f"VIDEO_TS.{ext}"
            target.unlink()
            result = audit(self.root)
            self.assertEqual(result.status, "misplaced")
            self.assertEqual(result.index_repairs, 1)
            target.write_bytes(manager(2))
        broken = self.root/"VIDEO_TS.IFO"
        broken.write_bytes(b"truncated")
        self.run_cli("--report")
        self.assertEqual((self.dest/"VIDEO_TS.IFO").read_bytes(), manager(2))
        self.assertEqual((self.dest/".originals/VIDEO_TS.IFO").read_bytes(), broken.read_bytes())
        self.assertEqual(broken.read_bytes(), b"truncated")
        self.assertFalse((self.dest/"VIDEO_TS.VOB").exists())
        check_manifest(self.root/"output.sha256")

    def test_conflict_and_out_of_range_title(self):
        self.disc(self.root, menu=False)
        (self.root/"VIDEO_TS.BUP").write_bytes(manager(3))
        self.assertFalse(audit(self.root).plan)
        (self.root/"VIDEO_TS.IFO").write_bytes(manager(3))
        self.assertEqual(audit(self.root).status, "unresolved")
        self.run_cli("--report")
        self.assertFalse(self.dest.exists())
        r = json.loads((self.root/"output.report.json").read_text())["index_audit"]
        self.assertFalse(r["organization"]["verified"])
        self.assertEqual(r["managers"][0]["status"], "conflict")

    def test_unique_titles_identify_misplaced_manager(self):
        a, b=self.root/"A", self.root/"B"
        self.disc(a, 2)
        self.disc(b, 3)
        for p in a.glob("VIDEO_TS.*"):
            p.rename(self.root/p.name)
        result = audit(self.root)
        self.assertEqual(result.plan[Path("A/VIDEO_TS.IFO")][0], Path("VIDEO_TS.IFO"))
        self.assertEqual(result.plan[Path("A/VIDEO_TS.VOB")][0], Path("VIDEO_TS.VOB"))
        self.assertEqual(result.plan[Path("B/VIDEO_TS.IFO")][0], Path("B/VIDEO_TS.IFO"))

    def test_ambiguous_parent_set_stays_unassigned(self):
        a, b=self.root/"A", self.root/"B"
        self.disc(a, 2)
        self.disc(b, 3)
        for p in b.glob("VIDEO_TS.*"):
            p.unlink()
        for p in a.glob("VIDEO_TS.*"):
            p.rename(self.root/p.name)
        for ext in ("IFO", "BUP"):
            p=b/f"VTS_01_0.{ext}"
            data=bytearray(p.read_bytes())
            struct.pack_into(">I", data, 3*SECTOR+4, 19)
            p.write_bytes(data)
        result = audit(self.root)
        self.assertEqual(result.managers[0]["status"], "unassigned")
        self.assertEqual(result.plan[Path("VIDEO_TS.IFO")][0], Path("VIDEO_TS.IFO"))
        self.assertNotIn(Path("A/VIDEO_TS.IFO"), result.plan)
        self.assertNotIn(Path("B/VIDEO_TS.IFO"), result.plan)

    def test_menu_mismatch_or_missing_is_reported(self):
        self.disc(self.root)
        menu = self.root/"VIDEO_TS.VOB"
        menu.write_bytes(part(0, 2, [0]))
        self.assertEqual(audit(self.root).managers[0]["status"], "conflict")
        menu.unlink()
        result = audit(self.root)
        self.assertEqual(result.managers[0]["status"], "incomplete")
        self.assertNotIn(Path("VIDEO_TS.VOB"), result.plan)

    def test_manager_changed_after_audit_fails_copy(self):
        self.disc(self.root)
        result = audit(self.root)
        (self.root/"VIDEO_TS.VOB").write_bytes(b"changed")
        with patch("builtins.input", return_value="yes"), redirect_stdout(StringIO()):
            with self.assertRaises(RecoveryError):
                organize(self.root, result.plan)
        self.assertFalse(self.dest.exists())

    def test_organization_never_replaces_late_file(self):
        self.disc(self.root)
        result = audit(self.root)
        incoming = self.dest/"VTS_01_1.VOB"
        mkdir = Path.mkdir

        def add_file(path, *args, **kwargs):
            mkdir(path, *args, **kwargs)
            if path == self.dest:
                incoming.write_bytes(b"another copy")

        with patch("builtins.input", return_value="yes"), patch.object(Path, "mkdir", add_file), \
                redirect_stderr(StringIO()) as errors:
            with self.assertRaises(FileExistsError):
                organize(self.root, result.plan)
        self.assertEqual(list(self.dest.iterdir()), [incoming])
        self.assertEqual(incoming.read_bytes(), b"another copy")
        self.assertIn("incomplete", errors.getvalue().lower())

    def test_rollback_preserves_additions_and_replacements(self):
        from dvd_remux.discovery import Collection
        self.disc(self.root/"A")
        result = audit(self.root)
        original = Collection(self.root)
        check = original.check
        incoming = self.dest/"A/other.txt"
        replacement = self.dest/"A/VIDEO_TS.IFO"

        def change_after_publication():
            check()
            if replacement.exists():
                incoming.write_bytes(b"unrelated")
                replacement.unlink()
                replacement.write_bytes(b"replacement")
                raise KeyboardInterrupt

        with patch("builtins.input", return_value="yes"), \
                patch.object(original, "check", change_after_publication), \
                redirect_stderr(StringIO()) as errors, self.assertRaises(KeyboardInterrupt):
            organize(self.root, result.plan, original)
        self.assertEqual(incoming.read_bytes(), b"unrelated")
        self.assertEqual(replacement.read_bytes(), b"replacement")
        self.assertEqual(set(incoming.parent.iterdir()), {incoming, replacement})
        self.assertIn("incomplete", errors.getvalue().lower())

    def test_interrupted_organization_cleans_own_files_and_directories(self):
        self.disc(self.root/"A")
        result = audit(self.root)
        link = os.link

        def interrupt(source, target):
            if any((self.dest/"A").iterdir()):
                raise KeyboardInterrupt
            link(source, target)

        with patch("builtins.input", return_value="yes"), patch("os.link", interrupt), \
                self.assertRaises(KeyboardInterrupt):
            organize(self.root, result.plan)
        self.assertFalse(self.dest.exists())
        self.assertEqual(list(self.root.iterdir()), [self.root/"A"])

    def test_preview_accounts_for_organized_files_and_existing_destination(self):
        from dvd_remux import cli
        from types import SimpleNamespace
        self.disc(self.root)
        copy = sum(p.stat().st_size for p in self.root.iterdir())
        media = (self.root/"part.VOB").stat().st_size
        separate = self.root/"elsewhere"
        separate.mkdir()
        stat = Path.stat

        def other_device(path, *args, **kwargs):
            if path == separate:
                return SimpleNamespace(st_dev=-1, st_mode=stat(path).st_mode)
            return stat(path, *args, **kwargs)

        with patch("shutil.disk_usage") as usage, redirect_stdout(StringIO()), \
                redirect_stderr(StringIO()) as errors, patch("builtins.input", side_effect=AssertionError):
            usage.return_value.free = 1024**2 + copy + media//2
            self.assertEqual(cli.main([str(self.root), "--dry-run"]), 1)
            with patch.object(Path, "stat", other_device):
                self.assertEqual(cli.main([str(self.root), str(separate/"movie.mkv"), "--dry-run"]), 0)
        self.assertIn("Insufficient space", errors.getvalue())
        self.assertFalse(self.dest.exists())
        self.dest.mkdir()
        log = self.run_cli("--dry-run")
        self.assertIn("already exists", log)
        self.assertFalse(list(self.dest.iterdir()))

    def test_exact_stray_backup_reunited_without_rebuild(self):
        self.disc(self.root, menu=False, misnamed=False)
        other = self.root/"extras"
        other.mkdir()
        (self.root/"VIDEO_TS.BUP").rename(other/"video_ts.bup")
        result = audit(self.root)
        self.assertEqual(result.status, "misplaced")
        self.assertEqual(result.index_repairs, 0)
        self.assertEqual(result.plan[Path("VIDEO_TS.BUP")][0], Path("extras/video_ts.bup"))

    def test_loose_menu_blocks_manager_rebuild_in_either_folder_order(self):
        disc = self.root/"M"
        self.disc(disc, menu=False, misnamed=False)
        backup = disc/"VIDEO_TS.BUP"
        backup.unlink()
        loose = self.root/"A"
        loose.mkdir()
        (loose/"VIDEO_TS.VOB").write_bytes(self.video)
        for name in ("A", "Z"):
            if loose.name != name:
                loose = loose.rename(self.root/name)
            with self.subTest(name=name), self.assertRaisesRegex(RecoveryError, "unambiguously"):
                audit(self.root)
        backup.write_bytes(manager(2))
        self.assertEqual(audit(self.root).status, "passed")

    def test_manager_only_cannot_certify_a_disc(self):
        (self.root/"VIDEO_TS.IFO").write_bytes(manager(2))
        result = audit(self.root)
        self.assertFalse(result.plan)
        self.assertEqual(result.managers[0]["status"], "unassigned")
        self.assertFalse(result.organization["verified"])

    def test_preserve_displaced_title_index(self):
        self.disc(self.root, menu=False, misnamed=False)
        bad = self.root/"VTS_01_0.IFO"
        bad.write_bytes(b"damaged")
        self.run_cli("--report")
        self.assertEqual((self.dest/".originals"/bad.name).read_bytes(), bad.read_bytes())
        self.assertEqual((self.dest/bad.name).read_bytes(), (self.root/"VTS_01_0.BUP").read_bytes())
        self.assertIn("organized/.originals/VTS_01_0.IFO", (self.root/"output.sha256").read_text())

    def test_changed_excluded_menu_never_becomes_checksum_baseline(self):
        from contextlib import redirect_stderr
        from dvd_remux import cli

        self.disc(self.root)
        actual = cli.organize

        def tamper(*args):
            folder = actual(*args)
            (folder/"VIDEO_TS.VOB").write_bytes(b"changed after staging")
            return folder

        with patch.object(cli, "organize", tamper), patch("builtins.input", return_value="yes"), \
                redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()) as error:
            self.assertEqual(cli.main([str(self.root), "--report"]), 1)
        self.assertIn("original changed", error.getvalue())
        self.assertNotIn("verified copies", output.getvalue())
        self.assertIn("Copy verification failed", output.getvalue())
        self.assertFalse((self.root/"output.mkv").exists())
        self.assertFalse((self.root/"output.sha256").exists())
        self.assertFalse((self.root/"output.report.json").exists())

    def test_changed_copy_after_manifest_invalidates_summary(self):
        from contextlib import redirect_stderr
        from dvd_remux import cli, workflow

        self.disc(self.root)
        write_manifest = workflow.write_manifest

        def change_menu(*args, **kwargs):
            write_manifest(*args, **kwargs)
            (self.dest/"VIDEO_TS.VOB").write_bytes(b"edited")

        with patch.object(workflow, "write_manifest", change_menu), \
                patch("builtins.input", return_value="yes"), \
                redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()) as error:
            self.assertEqual(cli.main([str(self.root), "--report"]), 1)
        self.assertIn("Input changed", error.getvalue())
        self.assertNotIn("Organization verified", output.getvalue())
        self.assertNotIn("verified copies", output.getvalue())
        self.assertIn("Copy verification failed", output.getvalue())
        self.assertFalse((self.root/"output.mkv").exists())
        self.assertFalse((self.root/"output.sha256").exists())
        self.assertFalse((self.root/"output.report.json").exists())
