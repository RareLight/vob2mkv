"""Independent VMG and VTS evidence for title-set placement."""
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from dvd_remux.fixity import check_manifest
from dvd_remux.indexes import audit, SECTOR
from .test_folders import program_index
from .test_indexes import part
from .test_recovery import CLI


def title(nav, video=b"\x4e\0", audio=b"en", subtitle=b"fr", chapters=2, length=12):
    data = program_index()
    struct.pack_into(">4I", data, 2*SECTOR+4, *nav)
    struct.pack_into(">I", data, SECTOR+16, length-1)
    pgc = 4*SECTOR+16
    struct.pack_into(">I", data, pgc+238+24+20, length-1)
    struct.pack_into(">I", data, 3*SECTOR+4, 11+4*chapters)
    struct.pack_into(">I", data, 12, length+9)
    struct.pack_into(">I", data, 28, 4)
    struct.pack_into(">I", data, 196, 5)
    data[512:514] = video
    data[518:520] = audio
    data[596:602] = b"\0\1\1\0"+subtitle
    return data


def manager(*titles, starts=None, attrs=True):
    data = bytearray(3*SECTOR)
    data[:12] = b"DVDVIDEO-VMG"
    n = len(titles)
    for offset, value in ((12, 5), (28, 2), (196, 1), (208, 2 if attrs else 0)):
        struct.pack_into(">I", data, offset, value)
    struct.pack_into(">H", data, 62, n)
    struct.pack_into(">HHI", data, SECTOR, n, 0, 7+12*n)
    width = 542
    struct.pack_into(">HHI", data, 2*SECTOR, n, 0, 7+(4+width)*n)
    for i, vts in enumerate(titles):
        chapters = (struct.unpack_from(">I", vts, 3*SECTOR+4)[0]-11)//4
        struct.pack_into(">BBHHBBI", data, SECTOR+8+12*i, 0, 1, chapters, 0,
                         i+1, 1, starts[i] if starts else 6+100*i)
        pos = 8+4*n+width*i
        struct.pack_into(">I", data, 2*SECTOR+8+4*i, pos)
        struct.pack_into(">I", data, 2*SECTOR+pos, width-1)
        data[2*SECTOR+pos+8:2*SECTOR+pos+width] = vts[256:256+width-8]
    return data


def pair(folder, name, data):
    folder.mkdir(exist_ok=True)
    for ext in ("IFO", "BUP"):
        (folder/f"{name}.{ext}").write_bytes(data)


class PlacementTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.a, self.b = self.root/"A", self.root/"B"
        self.left = [0, 2, 6, 9]
        self.right = [0, 3, 6, 10]

    def mixed(self, one, two, attrs=True):
        pair(self.a, "VIDEO_TS", manager(one, attrs=attrs))
        pair(self.b, "VIDEO_TS", manager(two, attrs=attrs))
        # Both complete VOBs and both pairs are together. Folder order and
        # repeated title-set numbers alone cannot identify either disc.
        pair(self.a, "VTS_01_0", two)
        pair(self.a, "VTS_01_0-2", one)
        (self.a/"first.VOB").write_bytes(part(0, 12, self.right))
        (self.a/"second.VOB").write_bytes(part(0, 12, self.left))

    def test_each_stream_attribute_can_resolve_the_mixup(self):
        for difference in (dict(video=b"\x5e\0"), dict(audio=b"de"), dict(subtitle=b"es")):
            with self.subTest(difference=difference):
                self.mixed(title(self.left), title(self.right, **difference))
                result = audit(self.root)
                self.assertEqual(result.status, "misplaced", result.issues)
                self.assertEqual(result.plan[Path("A/VTS_01_1.VOB")][0], Path("A/second.VOB"))
                self.assertEqual(result.plan[Path("B/VTS_01_1.VOB")][0], Path("A/first.VOB"))
                self.assertEqual(result.plan[Path("B/VTS_01_0.IFO")][0], Path("A/VTS_01_0.IFO"))
                self.assertEqual(result.plan[Path("B/VIDEO_TS.IFO")][0], Path("B/VIDEO_TS.IFO"))

    def test_chapters_and_programs_without_attribute_table(self):
        self.mixed(title(self.left), title(self.right, chapters=1), attrs=False)
        result = audit(self.root)
        self.assertEqual(result.status, "misplaced", result.issues)
        self.assertIn("B/VTS_01", [str(r["target"]) for r in result.report()["title_placement"]])

    def test_malformed_program_reference_never_breaks_tie(self):
        damaged = title(self.right, audio=b"de")
        struct.pack_into(">H", damaged, 3*SECTOR+12, 5)
        self.mixed(title(self.left), damaged)
        self.assertFalse(audit(self.root).plan)

    def test_title_sector_limit_and_unique_global_assignment(self):
        one, two = title(self.left), title(self.right, length=16)
        pair(self.root, "VIDEO_TS", manager(one, two, starts=[6, 28]))
        pair(self.root, "VTS_01_0", two)
        pair(self.root, "VTS_01_0-2", one)
        (self.root/"short.VOB").write_bytes(part(0, 12, self.left))
        (self.root/"long.VOB").write_bytes(part(0, 16, self.right))
        result = audit(self.root)
        self.assertEqual(result.status, "misplaced", result.issues)
        self.assertEqual(result.plan[Path("VTS_02_1.VOB")][0], Path("long.VOB"))
        pair(self.root, "VIDEO_TS", manager(one, two, starts=[6, 6]))
        self.assertFalse(audit(self.root).plan)
        # Padding between sets is permitted. Both assignments fit this time.
        pair(self.root, "VIDEO_TS", manager(one, two, starts=[6, 40]))
        self.assertFalse(audit(self.root).plan)

    def test_tied_and_malformed_manager_evidence_is_not_used(self):
        one, two = title(self.left), title(self.right)
        self.mixed(one, two)
        self.assertFalse(audit(self.root).plan)
        corrupt = manager(two)
        struct.pack_into(">I", corrupt, 2*SECTOR+8, 0xffffffff)
        pair(self.b, "VIDEO_TS", corrupt)
        self.assertFalse(audit(self.root).plan)

    def test_manager_cannot_fill_a_gap_in_title_footage(self):
        self.mixed(title(self.left), title(self.right, audio=b"de", length=16))
        result = audit(self.root)
        self.assertEqual(result.status, "unresolved")
        self.assertFalse(result.title_placement)
        self.assertFalse(result.plan)

    def test_equal_nav_maps_cannot_be_resolved_by_manager_alone(self):
        self.mixed(title(self.left), title(self.left, audio=b"de"))
        (self.a/"first.VOB").write_bytes(part(0, 12, self.left))
        self.assertFalse(audit(self.root).plan)

    def test_intact_crossed_disc_groups_have_no_trusted_direction(self):
        one, two = title(self.left), title(self.right, chapters=1)
        for folder, data, nav, other in ((self.a, one, self.left, two),
                                         (self.b, two, self.right, one)):
            pair(folder, "VIDEO_TS", manager(other))
            pair(folder, "VTS_01_0", data)
            (folder/"VTS_01_1.VOB").write_bytes(part(0, 12, nav))
        result = audit(self.root)
        self.assertEqual(result.status, "unresolved")
        self.assertFalse(result.plan)

        # An extra title or an unreadable manager prevents a balanced
        # slot assignment. Neither is evidence about which pair moved.
        third = self.root/"C"
        nav = [0, 4, 6, 10]
        pair(third, "VTS_01_0", title(nav, audio=b"de"))
        (third/"VTS_01_1.VOB").write_bytes(part(0, 12, nav))
        for malformed in (False, True):
            with self.subTest(malformed=malformed):
                if malformed:
                    pair(third, "VIDEO_TS", b"invalid")
                result = audit(self.root)
                self.assertEqual(result.status, "unresolved")
                self.assertFalse(result.plan)

    def test_loose_pile_can_be_split_between_manager_folders(self):
        self.mixed(title(self.left), title(self.right, chapters=1))
        loose = self.root/"loose"
        loose.mkdir()
        for p in self.a.iterdir():
            if not p.name.startswith("VIDEO_TS"):
                p.rename(loose/p.name)
        result = audit(self.root)
        self.assertEqual(result.status, "misplaced", result.issues)
        self.assertEqual(result.plan[Path("B/VTS_01_1.VOB")][0], Path("loose/first.VOB"))

    def test_swapped_vobs_follow_indexes_only_with_unique_evidence(self):
        for same in (False, True):
            for folder, data, nav in ((self.a, title(self.left), self.right),
                                      (self.b, title(self.right, chapters=2 if same else 1), self.left)):
                pair(folder, "VIDEO_TS", manager(data))
                pair(folder, "VTS_01_0", data)
                (folder/"VTS_01_1.VOB").write_bytes(part(0, 12, nav))
            result = audit(self.root)
            if same:
                self.assertFalse(result.plan)
            else:
                self.assertEqual(result.status, "misplaced", result.issues)
                self.assertEqual(result.plan[Path("B/VTS_01_1.VOB")][0], Path("A/VTS_01_1.VOB"))

    def test_program_chain_playback_breaks_chapter_tie(self):
        one, two = title(self.left), title(self.right)
        two[4*SECTOR+16+163] = 1
        self.mixed(one, two)
        other = manager(two)
        other[SECTOR+8] = 0x40
        pair(self.b, "VIDEO_TS", other)
        result = audit(self.root)
        self.assertEqual(result.status, "misplaced", result.issues)
        self.assertEqual(result.plan[Path("B/VTS_01_1.VOB")][0], Path("A/first.VOB"))

    def test_missing_programs_or_invalid_extent_cannot_drive_reassignment(self):
        for field, value in ((204, 0), (28, 9), (12, 0), (196, 0)):
            with self.subTest(field=field):
                two = title(self.right, audio=b"de")
                struct.pack_into(">I", two, field, value)
                self.mixed(title(self.left), two)
                self.assertFalse(audit(self.root).plan)

    def test_confirmed_copy_remux_and_report(self):
        video = subprocess.check_output([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=320x240:duration=1",
            "-c:v", "mpeg2video", "-f", "vob", "-"])
        length = 12+len(video)//SECTOR
        self.mixed(title(self.left, length=length), title(self.right, length=length, audio=b"de"))
        for vob in self.a.glob("*.VOB"):
            vob.write_bytes(vob.read_bytes()+video)
        originals = {p: p.read_bytes() for p in self.root.glob("*/*")}
        dest = self.root/"organized"
        for option in ("--dry-run", "--report"):
            proc = subprocess.run([sys.executable, str(CLI), str(self.root), "--recover", option],
                                  input="y\n", capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stdout+proc.stderr)
            self.assertIn("Title placement", proc.stdout)
            self.assertEqual(dest.exists(), option == "--report")
        report = json.loads((self.root/"output.report.json").read_text())["index_audit"]
        self.assertTrue(report["organization"]["verified"])
        self.assertEqual({r["target"] for r in report["title_placement"]}, {"A/VTS_01", "B/VTS_01"})
        self.assertEqual((dest/"B/VTS_01_1.VOB").read_bytes(), originals[self.a/"first.VOB"])
        self.assertEqual(originals, {p: p.read_bytes() for p in originals})
        self.assertEqual(audit(dest).status, "passed")
        check_manifest(self.root/"output.sha256")

    def test_assignment_agrees_with_enumeration(self):
        from itertools import permutations
        from dvd_remux.placement import unique_assignment
        for n in range(1,5):
            items = range(n)
            perms = list(permutations(items))
            for mask in range(1 << (n*n)):
                matrix = {i: {j for j in items if mask & (1 << (i*n+j))} for i in items}
                valid = [p for p in perms if all(v in matrix[k] for k,v in enumerate(p))]
                expected = dict(enumerate(valid[0])) if len(valid) == 1 else None
                self.assertEqual(unique_assignment(matrix), expected)

    def test_unrelated_disc_does_not_change_placement(self):
        from .test_reconstruction import independent
        self.mixed(title(self.left), title(self.right, audio=b"de"))
        before = audit(self.root)
        independent(self.root/"C")
        after = audit(self.root)
        self.assertEqual(before.plan, {p:v for p,v in after.plan.items() if p.parts[0] != "C"})
        self.assertEqual(before.title_placement, [r for r in after.title_placement
                                                 if r["index"].parts[0] != "C"])

    def test_cross_folder_competitor_blocks_local_guess(self):
        from .test_reconstruction import independent
        self.mixed(title(self.left), title(self.right, audio=b"de"))
        independent(self.root/"C", self.left)
        self.assertFalse(audit(self.root).plan)

    def test_unresolved_group_blocks_publication(self):
        from .test_reconstruction import independent
        self.mixed(title(self.left), title(self.right, audio=b"de"))
        independent(self.root/"C")
        (self.root/"C/VTS_01_1.VOB").unlink()
        result = audit(self.root)
        self.assertFalse(result.plan)
        self.assertTrue(any("target" in r for r in result.title_placement))
