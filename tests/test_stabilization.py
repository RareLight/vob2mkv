"""Regressions from the pre-release review. All recordings are generated."""
from contextlib import redirect_stdout, redirect_stderr
from io import BytesIO, StringIO
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from dvd_remux import cli, diagnostics, playback, workflow
from dvd_remux.analysis import RecoveryError, Title
from dvd_remux.authored import attach
from dvd_remux.fixity import check_manifest
from dvd_remux.indexes import audit
from dvd_remux.rebuild import compare
from dvd_remux.sectors import ZERO, SIZE
from . import test_recovery as fixtures
from .test_indexes import index, part
from .test_folders import pack, program_index


def shift(data, pos, ticks):
    """Adjust one MPEG PES timestamp, leaving its prefix and marker bits alone."""
    a, b, c, d, e = data[pos:pos+5]
    value = (((a >> 1) & 7) << 30 | b << 22 | (c >> 1) << 15 | d << 7 | e >> 1) + ticks
    data[pos:pos+5] = bytes([(a & 0xf1) | ((value >> 29) & 14), (value >> 22) & 255,
                             ((value >> 14) & 254) | 1, (value >> 7) & 255, ((value << 1) & 254) | 1])


class Stability(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.Media.setUpClass()
        cls.video = fixtures.Media.samples[0]
        # The two clock-isolation tests require a presentation anchor on
        # every picture. Variable packet packing can leave PTS to inference.
        cls.clock_video = fixtures.Media.recording(
            1, "-threads:v", "1", "-flags:v", "+bitexact", "-minrate", "6M",
            "-maxrate", "6M", "-bufsize", "1835k")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "1.vob"
        self.src.write_bytes(self.video)
        self.dst = self.root / "output.mkv"

    def run_app(self, *options, code=0, answer=""):
        proc = subprocess.run([sys.executable, str(fixtures.CLI), *options], cwd=self.root,
                              input=answer, capture_output=True, text=True, timeout=45)
        self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        return proc.stdout + proc.stderr

    def report(self, name="output"):
        return json.loads((self.root / (name+".report.json")).read_text())

    def test_interrupted_probe_cannot_skip_playable_footage(self):
        second = self.root / "2.vob"
        second.write_bytes(bytes(131072) + self.video)
        self.assertIn("Title 2", self.run_app("--recover", "--dry-run"))
        run = subprocess.run

        def interrupt_probe(cmd, **kwargs):
            if cmd[0] == "ffprobe" and cmd[-1] == "concat:" + str(second.resolve()):
                return subprocess.CompletedProcess(cmd, -9, b"", b"")
            return run(cmd, **kwargs)

        for name, options in (("normal", []), ("forced", ["--force"])):
            errors = StringIO()
            with self.subTest(options=options), patch("subprocess.run", interrupt_probe), \
                    redirect_stdout(StringIO()), redirect_stderr(errors):
                args = [str(self.root), name + ".mkv", "--recover", "--report", *options]
                self.assertEqual(cli.main(args), 1)
                self.assertRegex(errors.getvalue(), r"ffprobe.*2\.vob.*-9")
                self.assertFalse(list(self.root.glob(name + ".*")))

    def test_dts_only_run_keeps_pristine_presentation(self):
        self.src.write_bytes(self.clock_video)
        self.run_app(".", "clean.mkv")
        def stamps(path):
            return subprocess.check_output(["ffprobe", "-v", "error", "-show_entries",
                                            "packet=stream_index,pts", "-of", "csv=p=0", str(path)])
        pristine = stamps(self.src)
        self.assertNotIn(b"N/A", pristine)
        data = bytearray(self.clock_video)
        headers = [m.start() for m in re.finditer(b"\x00\x00\x01\xe0", data)
                   if data[m.start()+7] & 192 == 192]
        self.assertGreaterEqual(len(headers), 90)
        for pos in headers[30:90]:
            shift(data, pos+14, -18000)
        self.src.write_bytes(data)
        self.assertEqual(stamps(self.src), pristine)
        self.run_app("--recover", "--report")
        self.assertEqual(stamps(self.dst), stamps(self.root/"clean.mkv"))
        result = self.report()["outputs"][0]
        self.assertEqual(result["status"], "passed")
        self.assertLessEqual(result["timing"]["anchor_error_ms"], 1.023)
        self.assertEqual(result["timing"]["max_intentional_shift_ms"], 0)

    def test_simultaneous_cadence_changes(self):
        from dvd_remux.review import Cadence, excursions
        for jump in (0, 9000, 27000):
            video, audio = Cadence(True), Cadence(False)
            for clock, step in ((video, 3600), (audio, 2880)):
                for tick in range(0, 450000, step):
                    offset = 9000 if clock is audio and tick >= 72000 else 0
                    clock.add(tick + offset + (jump if tick >= 144000 else 0), step)
                clock.flush()
            events = list(excursions(video, audio, 2))
            self.assertEqual(events, [dict(track=2, peak_ms=100, start_ms=800,
                                           end_ms=5000, confidence="observed")], jump)
        video.changes = [(72000, 9000), (144000, None)]
        audio.changes = [(72000, 9000), (144000, 27000)]
        self.assertEqual(list(excursions(video, audio, 1)), [])
        audio.changes = [(72000, -9000), (144000, 27000)]
        event, = excursions(video, audio, 3)
        self.assertEqual((event["peak_ms"], event["end_ms"]), (200, 1600))

    def test_drift_returns_to_original_offset(self):
        for step in (15, 22):
            data = bytearray(self.clock_video)
            points = [m.start() for m in re.finditer(b"\x00\x00\x01\xbd", data)
                      if data[m.start()+7] & 128]
            for i, pos in enumerate(points):
                shift(data, pos+9, 90*step*min(i, len(points)-1-i))
            self.src.write_bytes(data)
            self.run_app("--strict", code=1)
            self.assertIn("drift", self.run_app(".", f"check{step}.mkv"))
            self.run_app(".", f"test{step}.mkv", "--report")
            result = self.report(f"test{step}")["outputs"][0]
            excursions = [e for e in result["timeline"] if e["kind"] == "sync_excursion"]
            self.assertEqual(len(excursions), 1)
            self.assertAlmostEqual(excursions[0]["peak_ms"], step*((len(points)-1)//2), delta=1)
            self.assertGreater(excursions[0]["end_ms"], excursions[0]["start_ms"])
            self.assertEqual(result["checks"]["source_timing"], "warning")

    def corrupt_audio(self, count, crc_only):
        audio = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(self.src),
                                         "-map", "0:a", "-c", "copy", "-f", "ac3", "-"])
        data = bytearray(self.video)
        sizes = subprocess.check_output([
            "ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
            "packet=size", "-of", "json", str(self.src)], text=True)
        sizes = [int(p["size"]) for p in json.loads(sizes)["packets"]]
        self.assertEqual(sum(sizes), len(audio))
        done = 0
        offset = sum(sizes[:2])
        for size in sizes[2:]:
            pos = data.find(audio[offset:offset+size])
            offset += size
            if pos >= 0:
                data[pos+(size-1 if crc_only else size//2)] ^= 128
                done += 1
                if done == count:
                    break
        self.assertEqual(done, count)
        self.src.write_bytes(data)

    def test_crc_damage_is_visible_in_every_mode(self):
        self.corrupt_audio(10, True)
        for flags in ([], ["--strict"], ["--report"]):
            self.run_app(*flags, code=1)
            self.assertFalse(self.dst.exists())
        self.assertIn("CRC", self.run_app("--recover", "--report"))
        r = self.report()["outputs"][0]
        self.assertEqual(r["status"], "damaged")
        self.assertEqual(r["checks"]["payload"], "passed")
        self.assertEqual(sum(e["category"] == "audio_crc" for e in r["decode_errors"]), 10)
        self.assertIn("CRC", self.run_app("output.mkv", "--report"))
        self.assertFalse(json.loads((self.root/"output.errors.json").read_text())["decode_ok"])

        subprocess.run([sys.executable, "-m", "dvd_remux.playback", str(self.dst)],
                       check=True, capture_output=True)
        listening = self.report("output.playback")
        self.assertTrue(listening["pcm_verified"])
        self.assertGreater(listening["retained_suspect_samples"], 0)
        picture = subprocess.run([sys.executable, "-m", "dvd_remux.conceal", str(self.dst)],
                                 text=True, capture_output=True)
        self.assertNotEqual(picture.returncode, 0)
        self.assertIn("No matching, timestamped video", picture.stderr)
        self.assertFalse((self.root/"output.concealed.mkv").exists())
        check_manifest(self.root/"output.playback.sha256")

    def test_tolerant_pass_survives_high_error_rate(self):
        self.corrupt_audio(98, False)
        self.run_app("--recover", "--report")
        subprocess.run([sys.executable, "-m", "dvd_remux.playback", str(self.dst)],
                       check=True, capture_output=True)
        r = self.report("output.playback")
        self.assertEqual(r["strict_rejected_frames"], 98)
        self.assertEqual(r["undecodable_frames"], 0)
        self.assertTrue(r["pcm_verified"] and r["video_verified"])
        self.assertGreater(r["retained_suspect_samples"], 0)
        self.assertEqual(self.report()["outputs"][0]["status"], "damaged")

    def test_native_timebase_decode(self):
        self.run_app()
        changed = self.root/"variable.mkv"
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(self.dst), "-map", "0", "-c", "copy",
                        "-bsf:v", r"setts=pts=PTS-24*eq(N\,45):dts=DTS-24*eq(N\,45)", str(changed)], check=True)
        self.assertIn("Decode check passed", self.run_app(str(changed)))

    def test_playback_origin(self):
        self.run_app()
        target = self.root/"offset.mkv"
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(self.dst), "-map", "0", "-c", "copy",
                        "-output_ts_offset", "5", str(target)], check=True)
        packet = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "a",
                           "-show_packets", "-of", "json", str(target)]))["packets"][32]
        data = bytearray(target.read_bytes())
        pos = data.index(b"\x0b\x77", int(packet["pos"]))
        data[pos+6:pos+100] = b"\xff"*94
        target.write_bytes(data)
        subprocess.run([sys.executable, "-m", "dvd_remux.playback", str(target)],
                       capture_output=True, check=True)
        r = self.report("offset.playback")
        self.assertTrue(r["timeline"])
        for e in r["timeline"]:
            self.assertAlmostEqual(e["seconds"], 1.024, delta=.034)
        self.assertEqual(r["start_ms"], 0)

    def test_inventory_changes_stop_publication(self):
        for owner, stage in ((cli, "audit"), (workflow, "remux")):
            other = self.root/"2.VOB"
            original = getattr(owner, stage)
            def insert(*args, **kwargs):
                other.write_bytes(self.video)
                return original(*args, **kwargs)
            with patch.object(owner, stage, insert), redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                self.assertEqual(cli.main([str(self.root), "--report"]), 1)
            other.unlink()
            self.assertFalse(self.dst.exists())
            self.assertFalse(self.dst.with_suffix(".sha256").exists())

    def test_partial_donor_veto(self):
        a, b, c = [self.root/f"{x}.vob" for x in "abc"]
        data = b"".join(pack(i) for i in range(24))
        a.write_bytes(data[:-SIZE]+ZERO)
        b.write_bytes(data)
        c.write_bytes(data[:-SIZE]+pack(99)[:1024])
        for donors in ([b,c], [c,b]):
            output = BytesIO()
            r = compare([a,*donors], output)
            self.assertEqual((r["repaired_sectors"], r["unresolved_sectors"]), (0,1))
            self.assertEqual(output.getvalue(), a.read_bytes())
        c.write_bytes(data[:-1024])
        self.assertEqual(compare([a,b,c])["repaired_sectors"], 1)

    def test_organization_keeps_requested_manager(self):
        nav = [0,2,5,9]
        self.src.unlink()
        (self.root/"VTS_01_0.IFO").write_bytes(index(10+len(self.video)//SIZE,nav))
        (self.root/"VIDEO_TS.1.VOB").write_bytes(part(0,10,nav)+self.video)
        (self.root/"VIDEO_TS.VOB").write_bytes(self.video)
        opts = ["--include-menus", "--recover", "--report"]
        self.assertIn("2 VOBs", self.run_app(*opts, "--dry-run"))
        self.run_app(*opts, answer="y\n")
        r = self.report()
        self.assertEqual([Path(f).name for f in r["inputs"]], ["VIDEO_TS.VOB", "VTS_01_1.VOB"])
        self.assertEqual(r["excluded"], [])
        check_manifest(self.dst.with_suffix(".sha256"))

    def test_interactive_chains_are_not_trusted(self):
        self.src.unlink()
        video = self.root/"VTS_01_1.VOB"
        video.write_bytes(part(0,12,[0,3,6,9]))
        for field in [2,3]:
            data = program_index()
            data[4*SIZE+16+238+field] = 1
            for ext in ("IFO", "BUP"):
                (self.root/f"VTS_01_0.{ext}").write_bytes(data)
            t = Title([video], "start", {"streams":[]})
            notes = []
            attach([t], self.root, audit(self.root), {}, notes)
            self.assertNotIn("chapter_sectors", t.authored)
            self.assertTrue(notes)

    def test_failed_diagnostic_process_is_fatal(self):
        with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 1)):
            with self.assertRaises(RecoveryError):
                diagnostics.inspect_errors(self.dst, {"streams": []})

    def test_split_report_identity(self):
        from dvd_remux.review import inherit_timeline
        from dvd_remux.discovery import digest
        second = self.root/"disc 2"
        second.mkdir()
        for path, sector in ((self.src, 24), (second/"2.VOB", 55)):
            data = bytearray(self.video)
            data[sector*SIZE:(sector+1)*SIZE] = ZERO
            path.write_bytes(data)
        self.run_app("--split-titles", "--recover", "--report")
        for output in self.report()["outputs"]:
            path = Path(output["path"])
            self.assertEqual(output["relative_path"], str(path.relative_to(self.root.resolve())))
            local = dict(seconds=None, kind="edit")
            result = {"timeline": [local]}
            self.assertTrue(output["timeline"])
            inherit_timeline(path, digest(path, False).hex(), result)
            self.assertEqual(result["timeline"], output["timeline"] + [local])
            self.assertEqual(Path(result["source_report"]), self.root.resolve()/"output.report.json")

    def test_split_manifest_and_inventory(self):
        second = self.root/"disc 2"
        second.mkdir()
        (second/"2.VOB").write_bytes(self.video)
        self.run_app("--split-titles", "--report")
        manifest = self.dst.with_suffix(".sha256")
        outputs = self.report()["outputs"]
        self.assertEqual(len(outputs), 2)
        for i, result in enumerate(outputs, 1):
            self.assertEqual(result["file"], f"output.title-{i:02}.mkv")
            self.assertEqual(result["source_hashes"], result["output_hashes"])
            self.assertEqual(result["timing"]["checked_packets"], result["packets"])
        with redirect_stdout(StringIO()):
            check_manifest(manifest)
        for line in manifest.read_text().splitlines():
            path = self.root/line.split("  ", 1)[1]
            before = path.read_bytes()
            path.write_bytes(before+b"x")
            with self.assertRaises(RecoveryError):
                check_manifest(manifest)
            path.write_bytes(before)

    def test_replacement_removal_and_organized_mutation(self):
        from dvd_remux.discovery import Collection
        index_file = self.root/"VIDEO_TS.IFO"
        index_file.write_bytes(b"abc")
        original = Collection(self.root)
        index_file.unlink()
        with self.assertRaises(RecoveryError):
            original.check()
        original = Collection(self.root)
        other = self.root/"replacement"
        other.write_bytes(self.video)
        other.replace(self.src)
        with self.assertRaises(RecoveryError):
            original.check()
        original = Collection(self.root)
        folder = self.root/"organized"
        folder.mkdir()
        copy = folder/self.src.name
        copy.write_bytes(self.video)
        organized = Collection(folder)
        copy.write_bytes(b"edited")
        original.check()
        with self.assertRaises(RecoveryError):
            organized.check()

    def test_full_disk_rolls_back_evidence_and_media(self):
        with patch.object(workflow, "write_report", side_effect=OSError(28, "No space left")), \
                redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertEqual(cli.main([str(self.root), "--report"]), 1)
        self.assertEqual(list(self.root.iterdir()), [self.src])
        self.assertEqual(self.src.read_bytes(), self.video)

    def test_disk_reserves_and_independent_volumes(self):
        from dvd_remux.remux import preflight
        from types import SimpleNamespace
        encoded, scratch = playback.audio_storage(96000, 8, 24, 100)
        self.assertEqual(encoded, 96000*8*3)
        self.assertEqual(scratch, 96000*8*15+19200)
        reserve = 1024**2
        jobs = [(self.dst, [])]
        with patch("shutil.disk_usage") as usage, redirect_stdout(StringIO()) as log:
            usage.return_value.free = encoded + scratch + reserve - 1
            with self.assertRaises(RecoveryError):
                preflight(jobs, False, {self.dst: encoded}, [(self.root, scratch)])
            usage.return_value.free += 1
            preflight(jobs, False, {self.dst: encoded}, [(self.root, scratch)])
            preflight(jobs, False, {self.dst: None})
            self.assertIn("Output size unknown", log.getvalue())
            usage.return_value.free = scratch + reserve
            with patch.object(Path, "stat", side_effect=[SimpleNamespace(st_dev=i) for i in (1,2)]):
                preflight(jobs, False, {self.dst: encoded}, [(self.root/"other", scratch)])

    def test_failed_audio_pass_or_truncated_ledger(self):
        with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 1)):
            with self.assertRaises(RecoveryError):
                playback.decode(self.src, self.root, "strict", 1, True, "ac3", 48000)
        (self.root/"strict.pcm").write_bytes(b"")
        (self.root/"strict.crc").write_text("#tb 0: 1/48000\n0, 0, 0, 1536, 6144, 0\n")
        with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0)):
            with self.assertRaises(RecoveryError):
                playback.decode(self.src, self.root, "strict", 1, True, "ac3", 48000)
        self.run_app()
        with patch.object(playback, "decode", return_value={}), self.assertRaises(RecoveryError):
            playback.convert(self.dst, self.root/"unsafe.mkv", 16)
        self.assertFalse((self.root/"unsafe.mkv").exists())

    def test_cadence_delay_reordering_shared_reset_and_one_track_gap(self):
        from dvd_remux.review import Cadence, excursions
        video, a, b = Cadence(True), Cadence(False), Cadence(False)
        for start in (0, 0):
            for i in range(0, 60, 3):
                for j in (i+2, i, i+1):
                    video.add(str(start+j*3600), "3600")
                for j in range(i, i+3):
                    a.add(str(start+j*3600+4500), "3600")
                    b.add(str(start+j*3600+9000*(j>=30)), "3600")
        for stream in (video,a,b):
            stream.flush()
        self.assertFalse(list(excursions(video,a,1)))
        points = list(excursions(video,b,2))
        self.assertEqual([(e["track"],e["peak_ms"]) for e in points], [(2,100),(2,100)])

    def test_menus_preview_refusal_and_ambiguous_placement(self):
        nav = [0,2,5,9]
        self.src.rename(self.root/"VIDEO_TS.VOB")
        (self.root/"VTS_01_0.IFO").write_bytes(index(10+len(self.video)//SIZE,nav))
        (self.root/"VIDEO_TS.1.VOB").write_bytes(part(0,10,nav)+self.video)
        self.assertIn("1 VOB in", self.run_app("--dry-run"))
        self.run_app("--include-menus", answer="n\n")
        self.assertFalse((self.root/"organized").exists())
        other = self.root/"orphan"
        other.mkdir()
        (self.root/"VIDEO_TS.VOB").rename(other/"video_ts.vob")
        self.assertIn("unambiguously", self.run_app("--include-menus", code=1, answer="y\n"))
        self.assertFalse((self.root/"organized").exists())

    def test_irregular_decode_run_is_not_forceable(self):
        data = bytearray(self.video)
        headers = [m.start() for m in re.finditer(b"\x00\x00\x01\xe0", data)
                   if data[m.start()+7] & 192 == 192]
        shift(data, headers[30]+14, -18000)
        shift(data, headers[31]+14, -12000)
        self.src.write_bytes(data)
        self.assertIn("ambiguous", self.run_app("--recover", "--force", code=1))
        self.assertFalse(self.dst.exists())

    def test_reordered_pictures_preserve_intact_pts(self):
        from dvd_remux.clocks import ClockScan
        stream = dict(index=0, codec_type="video", codec_name="mpeg2video",
                      has_b_frames=1, time_base="1/90000")
        title = Title([], "start", {"streams":[stream]}, packets=[7])
        scan = ClockScan(title)
        for n, picture in enumerate([1,4,2,3,7,5,6]):
            scan.packet(0, n, str(3600*picture), str(3600*(n-5 if 2 <= n <= 4 else n)), "3600", "")
        scan.finish([])
        self.assertEqual([(c.first,c.last,c.dts_only) for c in title.clock_repairs], [(2,4,True)])

    def test_same_media_plan_in_preview_and_execution(self):
        from dvd_remux import workflow
        from dvd_remux.discovery import Collection
        from dvd_remux.indexes import audit
        from types import SimpleNamespace
        original = Collection(self.root)
        result = audit(self.root)
        args = SimpleNamespace(dry_run=True, recover=True, include_menus=False, output=self.dst,
                               split_titles=False, strict=False, chapters=True, report=True)
        def plan():
            projected = workflow.plan_archive(original, original, result, {}, args, True, [])
            return [(job.destination, [t.paths for t in job.titles],
                     [t.clock_repairs for t in job.titles], [d.digest() for d in job.hashes])
                    for job in projected.jobs]
        preview = plan()
        args.dry_run = False
        self.assertEqual(plan(), preview)
        self.assertFalse(self.dst.exists())

    def test_bad_clock_filter_never_publishes(self):
        from dvd_remux import remux
        self.src.write_bytes(self.video*2)
        original = remux.clock_filters

        def broken(titles):
            for token in original(titles):
                if token.startswith("setts="):
                    token = token.replace("pts=PTS", "pts=PTS+900*gte(N\\,120)")
                yield token

        with patch.object(remux, "clock_filters", broken), redirect_stdout(StringIO()), \
                redirect_stderr(StringIO()) as errors:
            self.assertEqual(cli.main([str(self.root), "--recover", "--force"]), 1)
        self.assertIn("changed video presentation timing", errors.getvalue())
        self.assertFalse(self.dst.exists())
