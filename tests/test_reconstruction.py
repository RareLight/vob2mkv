"""Synthetic DVD contracts independent of mount point and enumeration order."""
from pathlib import Path
import tempfile
import unittest

from dvd_remux.indexes import audit
from .test_indexes import index, part
from .test_placement import pair, manager, title
from .test_shared import shared_pair


def snapshot(root):
    result = audit(root)
    return dict(status=result.status, issues=result.issues, warnings=result.warnings,
                placements=result.title_placement, repairs=result.index_repairs,
                coverage=result.organization, offers=[m["shared_candidates"]
                for m in result.managers if m.get("shared_candidates")],
                copies={dst: (src, sha.hex()) for dst, (src, sha) in result.plan.items()})


def independent(folder, nav=(0, 4, 6, 11)):
    vts = title(nav)
    pair(folder, "VTS_01_0", vts)
    pair(folder, "VIDEO_TS", manager(vts))
    (folder/"VTS_01_1.VOB").write_bytes(part(0, 12, nav))


class Reconstruction(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_audit_contract(self):
        root = self.root
        nav = list(range(0, 120, 2))
        vob = root/"VTS_01_1.VOB"
        vob.write_bytes(part(0, 120, nav))
        self.assertEqual(snapshot(root)["status"], "unavailable")
        pair(root, "VTS_01_0", index(120, nav))
        preview = audit(root)
        self.assertFalse(preview.organization["verified"])
        self.assertEqual(preview.status, "passed")
        self.assertEqual(preview.organization["covered_files"], 3)
        vob.write_bytes(part(0, 120, nav[1:]))
        self.assertEqual(snapshot(root)["status"], "inferred")
        vob.rename(root/"stray.VOB")
        (root/"VTS_01_0.IFO").write_bytes(b"broken")
        result = snapshot(root)
        self.assertEqual((result["status"], result["repairs"]), ("misplaced", 1))
        self.assertIn(Path(".originals/VTS_01_0.IFO"), result["copies"])
        (root/"stray.VOB").write_bytes(part(0, 120, nav[:4]))
        unresolved = audit(root)
        self.assertFalse(unresolved.plan)
        self.assertEqual(unresolved.status, "unresolved")

    def test_split_backup_and_lowercase_manager(self):
        independent(self.root)
        (self.root/"other").mkdir()
        (self.root/"VTS_01_0.BUP").rename(self.root/"other/VTS_01_0.BUP")
        (self.root/"VIDEO_TS.IFO").rename(self.root/"video_ts.ifo")
        copies = snapshot(self.root)["copies"]
        self.assertEqual(copies[Path("VIDEO_TS.IFO")][0], Path("video_ts.ifo"))
        self.assertEqual(copies[Path("VTS_01_0.BUP")][0], Path("other/VTS_01_0.BUP"))

    def test_layout_baseline(self):
        root = self.root
        shared_pair(root)
        counts = [len(snapshot(root)["offers"])]
        for disc in ("A", "B"):
            folder = root/disc
            (folder/"VIDEO_TS").mkdir()
            for p in folder.glob("*.*"):
                p.rename(folder/"VIDEO_TS"/p.name)
        counts.append(len(snapshot(root)["offers"]))
        independent(root/"C")
        counts.append(len(snapshot(root)["offers"]))
        self.assertEqual(counts, [1, 1, 1])

    def test_collect_keeps_both_paths(self):
        from dvd_remux.indexes import collect_evidence
        root = self.root
        pair(root, "VTS_01_0", index(12, [0,3,6,9]))
        (root/"other").mkdir()
        (root/"VTS_01_0.BUP").rename(root/"other/VTS_01_0.BUP")
        facts = collect_evidence(root)
        self.assertEqual(len(facts.files), 2)
        self.assertEqual(len(set(facts.digests.values())), 1)
        self.assertFalse(hasattr(facts, "plan"))
        (root/"bad.IFO").write_bytes(b"broken")
        self.assertIn(Path("bad.IFO"), collect_evidence(root).invalid)

    def test_nav_thresholds_and_competitors(self):
        from dvd_remux.indexes import match_part, Map
        mapping = Map(Path("A"), False, 101, tuple(range(100)))
        blocks = tuple(n for n in mapping.addresses if n not in (17,43))
        match = match_part([mapping], 0, 101, blocks)
        self.assertEqual(match.missing_nav, (17,43))
        other = Map(Path("B"), False, 101, tuple(range(99)))
        for maps, data in (([mapping], blocks[:-1]), ([mapping], blocks+(100,)),
                           ([mapping, other], blocks)):
            self.assertIsNone(match_part(maps, 0, 101, data).mapping)
        tiny = Map(Path("A"), False, 31, tuple(range(31)))
        self.assertIsNone(match_part([tiny], 0, 31, tiny.addresses[:-1]).mapping)

    def test_coverage_boundaries(self):
        from dvd_remux.indexes import coverage_issues, Map
        mapping = Map(Path("A"), False, 10, (0, 2, 6))
        self.assertEqual(coverage_issues(mapping, [(0,5),(5,10)]), ())
        for parts in ([], [(0,11)], [(0,9)], [(0,3),(4,10)], [(0,6),(5,10)]):
            self.assertTrue(coverage_issues(mapping, parts))
        self.assertTrue(coverage_issues(Map(Path("A"), True, 10, (0,)), [(0,5),(5,10)]))

    def test_repeatable_manager_decisions(self):
        from copy import deepcopy
        from dvd_remux.indexes import collect_evidence
        from dvd_remux.managers import decide_managers
        from dvd_remux.placement import title_profile
        independent(self.root)
        (self.root/"extras").mkdir()
        (self.root/"VIDEO_TS.BUP").rename(self.root/"extras/VIDEO_TS.BUP")
        facts = collect_evidence(self.root)
        original = deepcopy(facts)
        profile = title_profile(self.root/"VTS_01_0.IFO", facts.maps)
        args = (self.root, facts.managers, {Path("."): {1: profile}}, {}, True, False)
        first = decide_managers(*args)
        self.assertEqual(first, decide_managers(*args))
        self.assertEqual(facts, original)
        self.assertEqual(first.records[0]["status"], "matched")

    def test_plan_selection_is_pure(self):
        from dvd_remux.organization import build_plan
        shared_pair(self.root)
        result = audit(self.root)
        before = build_plan(result)
        shared = build_plan(result, frozenset({Path(".")}))
        self.assertEqual(before, build_plan(result))
        self.assertEqual((len(before.actions), len(shared.actions)), (9, 12))
        self.assertEqual(len(set(a.source for a in shared.actions)), 9)

    def test_invalid_plans_never_stage(self):
        from dataclasses import replace
        from unittest.mock import patch
        from dvd_remux.analysis import RecoveryError
        from dvd_remux.organization import build_plan, validate_plan
        shared_pair(self.root)
        result = audit(self.root)
        plan = build_plan(result)
        a, *rest = plan.actions
        with patch("shutil.copyfile") as copyfile:
            for bad in (rest, [a,a]+rest, [replace(a, source=Path("unknown"))]+rest,
                        [replace(a, target=Path("../escape"))]+rest,
                        [replace(a, target=rest[0].target/"child")]+rest,
                        [replace(a, digest=b"x"*32)]+rest, [replace(a, target=Path("x")),a]+rest):
                with self.assertRaises(RecoveryError):
                    validate_plan(result, replace(plan, actions=tuple(bad)))
            copyfile.assert_not_called()

    def test_two_independent_offers(self):
        from unittest.mock import patch
        from dvd_remux.cli import choose_sharing
        shared_pair(self.root/"One")
        shared_pair(self.root/"Two")
        for folder, nav in (("A", [0, 1, 6, 10]), ("B", [0, 4, 6, 9])):
            disc = self.root/"Two"/folder
            pair(disc, "VTS_01_0", title(nav))
            (disc/"part.VOB").write_bytes(part(0, 12, nav))
        result = audit(self.root)
        self.assertEqual(sum("shared_candidates" in r for r in result.managers), 2)
        for answers in (["y","n"], ["n","y"], ["y","y"], ["",""], [EOFError,EOFError]):
            with patch("builtins.input", side_effect=answers):
                selection = choose_sharing(result, False)
            self.assertEqual(len(selection.plan), 18 + 3*answers.count("y"))
            self.assertEqual(len(selection.organization["missing_manager_folders"]),
                             4 - 2*answers.count("y"))
            self.assertEqual(len(result.plan), 18)

    def test_no_cherry_picking_recipients(self):
        shared_pair(self.root)
        disc = self.root/"C"
        nav = [0, 4, 6, 11]
        pair(disc, "VTS_01_0", title(nav, audio=b"de"))
        (disc/"part.VOB").write_bytes(part(0, 12, nav))
        self.assertFalse(snapshot(self.root)["offers"])
        pair(disc, "VIDEO_TS", manager(title(nav, audio=b"de")))
        self.assertEqual(len(snapshot(self.root)["offers"]), 1)
        pair(disc, "VTS_01_0", title([0,2,6,9], audio=b"de"))
        self.assertFalse(snapshot(self.root)["offers"])

    def test_organized_collection_reaudit(self):
        from dvd_remux.cli import choose_sharing
        from dvd_remux.indexes import organize
        from unittest.mock import patch
        shared_pair(self.root)
        with patch("builtins.input", return_value="yes"):
            result = choose_sharing(audit(self.root), False)
            dest = organize(self.root, result.plan)
        again = audit(dest)
        self.assertEqual(again.status, "passed", again.issues)
        self.assertFalse(any(m.get("shared_candidates") for m in again.managers))
        self.assertFalse((dest/"organized").exists())

    def test_layout_permutations_preserve_metadata(self):
        from dvd_remux.discovery import Collection
        independent(self.root)
        original = audit(self.root)
        for name in ("VTS_01_0.BUP", "VTS_01_1.VOB"):
            p = self.root/name
            p.rename(p.with_suffix(p.suffix.lower()))
        files = list(Collection(self.root).files)
        left = audit(self.root, files)
        right = audit(self.root, reversed(files))
        self.assertEqual(left.report(), right.report())
        self.assertEqual({p:h for p,(_,h) in original.plan.items()},
                         {p:h for p,(_,h) in left.plan.items()})

    def test_preview_and_copy_report_agree(self):
        from dvd_remux.cli import choose_sharing, organize
        from unittest.mock import patch
        shared_pair(self.root)
        original = audit(self.root)
        with patch("builtins.input", side_effect=AssertionError):
            preview = choose_sharing(original, True)
        with patch("builtins.input", side_effect=["no", "yes"]):
            chosen = choose_sharing(original, False)
            dest = organize(self.root, chosen.plan)
        self.assertFalse(preview.organization["verified"])
        self.assertEqual(preview.plan, chosen.plan)
        self.assertEqual(set(chosen.plan), {p.relative_to(dest) for p in dest.rglob("*") if p.is_file()})

    def test_dangling_organization_link_and_stale_snapshot(self):
        from unittest.mock import patch
        from dvd_remux.discovery import Collection
        from dvd_remux.analysis import RecoveryError
        from dvd_remux.cli import organize
        shared_pair(self.root)
        snapshot = Collection(self.root)
        candidate = audit(self.root, snapshot.files)
        dest = self.root/"organized"
        dest.symlink_to(self.root/"missing")
        with patch("builtins.input", side_effect=AssertionError):
            self.assertIsNone(organize(self.root, candidate.plan, snapshot))
        self.assertTrue(dest.is_symlink())
        dest.unlink()
        (self.root/"extra.VOB").write_bytes(b"added")
        with patch("builtins.input", return_value="yes"), self.assertRaises(RecoveryError):
            organize(self.root, candidate.plan, snapshot)
        self.assertFalse(dest.exists())

    def test_one_global_nav_pass(self):
        from unittest.mock import patch
        from dvd_remux import indexes
        shared_pair(self.root)
        with patch.object(indexes, "navigation", wraps=indexes.navigation) as scan:
            audit(self.root)
        self.assertEqual(scan.call_count, 2)
