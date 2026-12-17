"""User-visible audit explanations and terminal layout."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from dvd_remux import summary
from dvd_remux.indexes import audit, coverage_issues, match_part, Map
from .test_indexes import index, part
from .test_placement import pair


class ConsoleTests(unittest.TestCase):
    def test_gap_is_actionable_without_json_or_a_successful_remux(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            disc = root/"Disc A"
            nav = list(range(0, 30, 2))
            pair(disc, "VTS_01_0", index(30, nav))
            for n in (1, 3):
                (disc/f"VTS_01_{n}.VOB").write_bytes(part((n-1)*10, 10, nav))
            with redirect_stdout(StringIO()):
                result = audit(root)
            self.assertEqual(result.status, "unresolved")
            self.assertFalse(result.plan)
            with redirect_stdout(StringIO()) as output:
                summary.organization(result, None)
            text = output.getvalue()
            for item in ("Disc A/VTS_01_0.IFO", "gap", "10–19", "20,480 bytes",
                         "VTS_01_1.VOB", "VTS_01_3.VOB", "VTS_01_2.VOB",
                         "No files reorganized", "0 inferred"):
                self.assertIn(item, text)
            self.assertEqual(len(result.report()["blockers"]), 1)
            self.assertNotIn("->", text)

    def test_duplicate_and_ambiguous_matches_name_the_sources(self):
        maps = [Map(Path(f"{folder}/disc.IFO"), False, 10, (0, 3, 7)) for folder in "AB"]
        result = match_part(maps, 0, 10, (0, 3, 7))
        self.assertIsNone(result.mapping)
        reason = " ".join(result.alternatives)
        for name in ("A/disc.IFO", "B/disc.IFO", "2 exact"):
            self.assertIn(name, reason)
        reason, = coverage_issues(maps[0], [(0, 10, Path("one.VOB")), (3, 7, Path("two.VOB"))])
        for item in ("overlap", "one.VOB", "two.VOB", "3–6"):
            self.assertIn(item, reason)

    def test_incomplete_edges_do_not_invent_part_numbers(self):
        mapping = Map(Path("set.IFO"), False, 30, (0, 3, 7))
        first, last = coverage_issues(mapping, [(10, 20, Path("partial.vob"))])
        self.assertIn("0–9", first)
        self.assertIn("20–29", last)
        for reason in (first, last):
            self.assertIn("partial.vob", reason)
            self.assertNotIn("VTS_", reason)

    def test_layout_explanation_includes_navigation_order(self):
        from dvd_remux.analysis import Title
        from dvd_remux.remux import jobs_for
        nav = dict(codec_type="data", codec_name="dvd_nav_packet")
        video = dict(codec_type="video", codec_name="mpeg2video")
        titles = [Title([], "start", {"streams": tracks}) for tracks in ([nav,video], [video,nav])]
        notes = []
        self.assertEqual(len(jobs_for(titles, Path("x.mkv"), False, True, notes)), 2)
        self.assertIn("stream order", str(notes[0]))
        self.assertIn("DVD navigation", str(notes[0]))

    def test_aligned_and_narrow_rows(self):
        for width in (44, 80, 120):
            with patch("dvd_remux.summary.columns", return_value=width), redirect_stdout(StringIO()) as out:
                summary.row("Plan", "one two three four five six seven eight nine ten eleven twelve")
                summary.row("Verification", "passed")
            lines = out.getvalue().splitlines()
            self.assertTrue(all(len(line) <= width for line in lines))
            self.assertIn("twelve", out.getvalue())
            if width >= 80:
                self.assertEqual(lines[0].index("one"), lines[-1].index("passed"))
            self.assertNotIn("\x1b", out.getvalue())
