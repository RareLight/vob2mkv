from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from dvd_remux.analysis import analyze, boundary, CLOCK
from dvd_remux.discovery import discover
from dvd_remux.findings import Finding
from dvd_remux.summary import console_messages, verification

CLI = Path(__file__).resolve().parents[1] / "vob2mkv.py"


def probe(path):
    return json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-show_format",
        "-show_chapters", "-of", "json", str(path)]))


class Planning(unittest.TestCase):
    def test_console_bounds_examples_without_trimming_the_report(self):
        messages = ["packet mismatch", "duration warning"] + [Finding("decoder", f"point {n}", stage="decode") for n in range(100)]
        examples = console_messages(messages)
        self.assertEqual(examples[:6], list(map(str, messages[:6])))
        self.assertIn("95 decode locations omitted", examples[6])
        self.assertEqual(examples[7:], ["point 99"])
        self.assertEqual(len(messages), 102)
        messages.insert(15, "must show this warning")
        self.assertIn("must show this warning", console_messages(messages))

    def test_decode_times_use_presentation_order_and_handle_unknowns(self):
        from dvd_remux.diagnostics import locations
        info = {"format": {"start_time": "2.000"},
                "streams": [{"index": 0, "codec_type": "video", "codec_name": "mpeg2video"}]}
        events = locations([
            "packet|0|3975.116000", "[mpeg2video] [error] damaged", "[mpeg2video] [error] damaged",
            "frame", "packet|0|3975.083000", "[mpeg2video] [error] bad picture",
            "frame", "[error] unrelated failure", "packet|0|N/A", "[error] no clock",
        ], info)
        self.assertEqual([e["timestamp"] for e in events], ["01:06:13.083", "01:06:13.116", None, None])
        self.assertEqual(events[1]["messages"], ["damaged"])
        self.assertIsNone(events[2]["stream_index"])

    def test_recursive_order_and_exclusions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            selected = ["intro.VOB", "Disc 2/VIDEO_TS/VTS_01_1.VOB",
                        "Disc 2/VIDEO_TS/VTS_01_2.VOB", "Disc 10/VTS_01_1.VOB"]
            for name in reversed(selected + ["Disc 2/VIDEO_TS/VIDEO_TS.VOB",
                                             "Disc 2/organized/copy.vob", ".cache/x.vob"]):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(name)
            (root / "alias").symlink_to(root / "Disc 2")
            (root / "alias.vob").symlink_to(root / "intro.VOB")
            notes = []
            self.assertEqual(discover(root, False, notes), [root / p for p in selected])
            self.assertEqual(notes, [])
            self.assertEqual(len(discover(root, True, [])), 5)
            copies = root / "Disc 2/organized"
            self.assertEqual(discover(copies, False, []), [copies / "copy.vob"])

    def test_order_menu_duplicates_gaps(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("part 10.VOB", "part 2.voB", "VIDEO_TS.VOB", "Vts_01_0.vob"):
                (root / name).write_bytes(b"same")
            notes = []
            self.assertEqual([p.name for p in discover(root, False, notes)],
                             ["part 2.voB", "part 10.VOB"])
            self.assertIn("gap", notes[0])
            self.assertIn("Identical", notes[1])
            self.assertEqual(len(discover(root, True, [])), 4)

    def test_clocks(self):
        self.assertIsNone(boundary(1, 2, 1.98))
        self.assertIsNone(boundary(CLOCK - 10, CLOCK, .01))
        self.assertEqual(boundary(1, 50, 1), "clock reset")
        self.assertIn("discontinuity", boundary(1, 50, 1.01))
        self.assertIn("discontinuity", boundary(1, 50, 75))

    def test_pcm_precision_within_continuous_title(self):
        from dvd_remux.analysis import RecoveryError

        def info(start, depth):
            return {"format": {"start_time": start, "duration": 1}, "streams": [
                dict(codec_type="video", codec_name="mpeg2video", id="0x1e0"),
                dict(codec_type="audio", codec_name="pcm_dvd", id="0xa0",
                     bits_per_raw_sample=depth)]}

        paths = [Path("1.vob"), Path("2.vob")]
        with patch("dvd_remux.analysis.probe", side_effect=[info(0, 16), info(1, 24)]):
            with self.assertRaisesRegex(RecoveryError, "incompatible stream 0xa0 within title"):
                analyze(paths, [], recover=True)
        with patch("dvd_remux.analysis.probe", side_effect=[info(0, 16), info(1, 16), info(0, 16)]):
            self.assertEqual([title.paths for title in analyze(paths, [])], [paths])


class Media(unittest.TestCase):
    @staticmethod
    def recording(tracks, *options):
        cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
               "testsrc2=size=720x480:rate=30000/1001",
               "-f", "lavfi", "-i", "sine=sample_rate=48000",
               "-t", "4", "-map", "0:v"] + ["-map", "1:a"] * tracks
        return subprocess.check_output(cmd + [
            "-c:v", "mpeg2video", "-b:v", "6M", *options, "-c:a", "ac3", "-f", "vob", "-"])

    @classmethod
    def setUpClass(cls):
        cls.samples = [cls.recording(tracks) for tracks in (1, 2)]

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.output = self.root / "output.mkv"

    def run_cli(self, *args, status=0):
        proc = subprocess.run([sys.executable, str(CLI), *args], cwd=self.root,
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, status, proc.stdout + proc.stderr)
        return proc.stdout + proc.stderr

    def test_mismatch(self):
        (self.root / "1.vob").write_bytes(self.samples[0])
        (self.root / "2.VOB").write_bytes(self.samples[1])
        self.assertIn("Incompatible", self.run_cli(status=1))
        self.assertFalse(self.output.exists())

    def test_folder_boundary_even_with_continuous_clocks(self):
        sample = self.samples[0]
        paths = [self.root / "1.vob", self.root / "disc 2/1.vob"]
        paths[1].parent.mkdir()
        paths[0].write_bytes(sample[:777*2048])
        paths[1].write_bytes(sample[777*2048:])
        self.assertEqual([t.paths for t in analyze(paths, [])], [[p] for p in paths])

    def test_recursive_recovery_joins_discs(self):
        a = self.root / "Disc 2/VIDEO_TS"
        b = self.root / "Disc 10"
        a.mkdir(parents=True)
        b.mkdir()
        sample = self.samples[0]
        (a / "VTS_01_1.VOB").write_bytes(sample[:777*2048])
        (a / "VTS_01_2.VOB").write_bytes(sample[777*2048:])
        (b / "VTS_01_1.VOB").write_bytes(sample * 2)
        log = self.run_cli("--recover", "--dry-run")
        self.assertIn("Disc 10/VTS_01_1.VOB", log)
        self.assertIn("Run summary — dry run, no files written", log)
        self.assertIn("Clock corrections planned  1 shared reset", log)
        self.assertIn("Output verification pending", log)
        self.assertFalse(self.output.exists())
        log = self.run_cli("--recover", "--chapters", "--report")
        self.assertIn("3 VOBs in 2 titles", log)
        self.assertIn("Clock corrections applied  1 shared reset", log)
        self.assertIn("2 title boundary markers", log)
        report = json.loads((self.root / "output.report.json").read_text())
        self.assertEqual([len(t["files"]) for t in report["titles"]], [2, 1])
        self.assertEqual(len(report["titles"][1]["clock_repairs"]), 2)
        result, = report["outputs"]
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["source_hashes"], result["output_hashes"])
        self.assertEqual(result["timing"]["checked_packets"], result["packets"])
        self.assertEqual(result["packets"][0], 360)
        self.assertAlmostEqual(result["duration"], 12, delta=.15)
        self.assertEqual(len(probe(self.output)["chapters"]), 2)

    def test_output_locations(self):
        collection = self.root / "show"
        for i, sample in enumerate(self.samples):
            folder = collection / f"disc {i}"
            folder.mkdir(parents=True)
            (folder / "1.vob").write_bytes(sample)
        self.run_cli("show", "--recover", "--report")
        for i in range(2):
            self.assertTrue((collection / f"disc {i}/output.title-{i+1:02}.mkv").exists())
        self.assertTrue((collection / "output.report.json").exists())
        self.run_cli("show/disc 0", "named.mkv", "--report")
        self.assertTrue((collection / "disc 0/named.mkv").exists())
        self.assertTrue((collection / "disc 0/named.report.json").exists())
        self.run_cli("show/disc 0", "./elsewhere.mkv")
        self.assertTrue((self.root / "elsewhere.mkv").exists())

    def test_tiny_fragment(self):
        data = self.samples[0]
        (self.root / "01 user's .VOB").write_bytes(data[:-2048])
        (self.root / "02.VoB").write_bytes(data[-2048:])
        log = self.run_cli("--dry-run")
        self.assertNotIn("Title 2", log)
        self.assertFalse(self.output.exists())
        self.run_cli()
        self.assertAlmostEqual(float(probe(self.output)["format"]["duration"]), 4, delta=.1)

    def test_empty_directory(self):
        self.assertIn("No usable", self.run_cli(status=1))

    def test_split_and_recover_layouts(self):
        for i, sample in enumerate(self.samples):
            (self.root / f"part {i}.vob").write_bytes(sample)
        # Encoder delay and final AC-3 padding vary across FFmpeg builds.
        packets = 0
        for source in self.root.glob("*.vob"):
            counts = subprocess.check_output([
                "ffprobe", "-v", "error", "-count_packets", "-show_entries",
                "stream=nb_read_packets", "-of", "json", str(source)], text=True)
            packets += sum(int(s["nb_read_packets"]) for s in json.loads(counts)["streams"])
        for name, flag in (("forced", "--split-titles"), ("recovered", "--recover")):
            log = self.run_cli(".", flag, name + ".mkv")
            self.assertIn("Run summary — 2 MKV files created", log)
            self.assertIn("Verification  2 passed, 0 damaged", log)
            self.assertIn(f"{packets} packets, counts and SHA-256 matched", log)
            summary = log.split("Run summary — ")[-1]
            self.assertIn("Output checks", summary)
            self.assertIn(f"{name}.title-02.mkv", summary)
            self.assertEqual("Reason for split" in summary, flag == "--recover")
            for i in (1, 2):
                info = probe(self.root / f"{name}.title-{i:02}.mkv")
                self.assertEqual(len(info["streams"]), i + 1)

    def test_skip_only_explicitly(self):
        (self.root / "1.vob").write_bytes(self.samples[0])
        (self.root / "2.vob").write_bytes(b"invalid")
        self.run_cli(status=1)
        log = self.run_cli("--recover")
        self.assertIn("Skipped", log)
        self.assertIn("1 VOB in 1 title, 1 skipped", log)
        self.assertTrue(self.output.is_file())

    def test_summary_is_independent_of_json(self):
        (self.root / "1.vob").write_bytes(self.samples[0])
        (self.root / "VIDEO_TS.VOB").write_bytes(self.samples[0])
        first = self.run_cli().split("Run summary — ")[1]
        self.assertFalse(list(self.root.glob("*.json")))
        self.assertIn("1 MKV file created", first)
        self.assertIn("1 VOB in 1 title, 0 skipped, 1 excluded", first)
        self.assertIn("File placement unknown", first)
        self.assertIn("No clock corrections applied", first)
        self.assertIn("within tolerance", first)
        self.assertIn("Decode check passed", first)
        second = self.run_cli(".", "other.mkv", "--report").split("Run summary — ")[1]
        self.assertEqual(first, second)
        self.assertIn("Run summary — SHA-256 verified", self.run_cli("output.sha256"))

    def test_chapters_strict_and_collision(self):
        for i in (1, 2):
            (self.root / f"part {i}.vob").write_bytes(self.samples[0])
        self.assertIn("Strict", self.run_cli("--strict", status=1))
        self.run_cli("--chapters")
        info = probe(self.output)
        self.assertEqual(len(info["chapters"]), 2)
        self.assertAlmostEqual(float(info["chapters"][1]["start_time"]), 4, delta=.1)
        before = self.output.stat().st_ino
        self.run_cli(status=1)
        self.assertEqual(before, self.output.stat().st_ino)

    def test_transaction(self):
        from dvd_remux.remux import staging, preflight
        from dvd_remux.analysis import RecoveryError
        from unittest.mock import patch
        jobs = [(self.output, [])]
        with patch("shutil.disk_usage") as usage:
            usage.return_value.free = 0
            with self.assertRaises(RecoveryError):
                preflight(jobs, False)
        with self.assertRaises(KeyboardInterrupt):
            with staging(jobs) as paths:
                paths[0].write_bytes(b"partial")
                raise KeyboardInterrupt
        self.assertEqual(list(self.root.iterdir()), [])
        with self.assertRaises(FileExistsError):
            with staging(jobs) as paths:
                paths[0].write_bytes(b"new")
                self.output.write_bytes(b"other")
        self.assertEqual(self.output.read_bytes(), b"other")

    def test_truncated_requires_recover(self):
        (self.root / "1.VOB").write_bytes(self.samples[0][:463 * 2048])
        log = self.run_cli("--report", status=1)
        self.assertIn("decode error near 00:00:", log)
        self.assertIn("Run summary — failed", log)
        report = self.root / "output.report.json"
        self.assertFalse(self.output.exists())
        self.assertFalse(report.exists())
        log = self.run_cli("--report", "--recover")
        self.assertIn("Verification  0 passed, 1 damaged", log)
        self.assertIn("2 review points (1 audio, 1 video)", log)
        result = json.loads(report.read_text())["outputs"][0]
        self.assertEqual(result["status"], "damaged")
        self.assertFalse(result["decode_ok"])

    def test_damage_locations_use_joined_timeline_and_rescan(self):
        # Each truncated title has both an incomplete AC-3 frame and a bad picture.
        for disc in ("Act 1", "Act 2"):
            folder = self.root / disc
            folder.mkdir()
            (folder / "1.vob").write_bytes(self.samples[0][:463 * 2048])
        log = self.run_cli("--recover", "--report")
        report = self.root / "output.report.json"
        original = report.read_bytes()
        result = json.loads(original)
        errors = result["outputs"][0]["decode_errors"]
        self.assertEqual([e["type"] for e in errors], ["audio", "video"] * 2)
        for first, second in zip(errors[:2], errors[2:]):
            self.assertAlmostEqual(second["seconds"] - first["seconds"],
                                   result["titles"][0]["duration"], delta=.002)
            self.assertIn(second["timestamp"], log)
        self.assertIn("incomplete frame", errors[0]["messages"])
        self.assertGreaterEqual(len(errors[1]["messages"]), 2)
        stat = self.output.stat()
        log = self.run_cli("output.mkv", "--report")
        self.assertIn("Run summary — MKV inspection only", log)
        self.assertIn("4 review points (2 audio, 2 video)", log)
        self.assertIn(errors[-1]["timestamp"], log)
        diagnostic = json.loads((self.root / "output.errors.json").read_text())
        self.assertEqual(diagnostic["decode_errors"], errors)
        self.assertEqual(report.read_bytes(), original)
        self.assertEqual(self.output.stat().st_mtime_ns, stat.st_mtime_ns)
        self.assertIn("Already exists", self.run_cli("output.mkv", "--report", status=1))

    def test_deep_split_packet_preservation(self):
        source = self.samples[0]
        offset = 777 * 2048
        (self.root / "Pt 1 .VOB").write_bytes(source[:offset])
        (self.root / "Pt 2.vOb").write_bytes(source[offset:])
        (self.root / "Pt 3.vob").write_bytes(source)
        self.run_cli("--chapters", "--report")
        report = json.loads((self.root / "output.report.json").read_text())
        self.assertEqual(len(report["titles"]), 2)
        result = report["outputs"][0]
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["decode_errors"], [])
        self.assertEqual(result["output_hashes"], result["source_hashes"])
        self.assertEqual(len(result["source_hashes"]), 2)
        self.assertEqual(result["timing"]["checked_packets"], result["packets"])
        self.assertEqual(result["packets"][0], 240)
        self.assertAlmostEqual(result["duration"], 8, delta=.1)

    def test_report_collision_and_dry_run(self):
        (self.root / "1.VOB").write_bytes(self.samples[0])
        self.run_cli("--dry-run", "--strict", "--report")
        self.assertEqual(len(list(self.root.iterdir())), 1)
        report = self.root / "output.report.json"
        report.write_text("keep me")
        self.run_cli("--report", status=1)
        self.assertEqual(report.read_text(), "keep me")
        self.assertFalse(self.output.exists())

    def test_menu_requires_explicit_option(self):
        (self.root / "VIDEO_TS.vob").write_bytes(self.samples[0])
        self.run_cli(status=1)
        self.run_cli("--include-menus", "--strict", ".", "my video.mkv")
        self.assertTrue((self.root / "my video.mkv").exists())

    def test_concat_control_characters(self):
        (self.root / "bad|path.vob").write_bytes(self.samples[0])
        self.assertIn("delimiter", self.run_cli(status=1))

    def test_mixed_pcm_precision_splits_in_either_order(self):
        samples = {}
        for depth, fmt in ((16, "s16"), (24, "s32")):
            samples[depth] = subprocess.check_output([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25",
                "-f", "lavfi", "-i", "sine=sample_rate=48000", "-t", "2", "-ac", "2",
                "-c:v", "mpeg2video", "-c:a", "pcm_dvd", "-sample_fmt", fmt, "-f", "vob", "-"])
        for depths in ((16, 24), (24, 16)):
            with self.subTest(depths=depths):
                root = self.root/str(depths[0])
                for i, depth in enumerate(depths, 1):
                    disc = root/f"Disc {i}"
                    disc.mkdir(parents=True)
                    (disc/"1.vob").write_bytes(samples[depth])
                preview = self.run_cli(str(root), "--recover", "--dry-run")
                self.assertIn("2 MKV files", preview)
                self.assertIn("DVD PCM bit depth", preview)
                self.assertIn("--split-titles", self.run_cli(str(root), status=1))
                self.assertFalse(list(root.rglob("*.mkv")))
                self.run_cli(str(root), "--recover", "--report")
                report = json.loads((root/"output.report.json").read_text())
                self.assertEqual(len(report["outputs"]), 2)
                for output, depth in zip(report["outputs"], depths):
                    self.assertEqual(output["checks"]["pcm_samples"], "passed")
                    audio = probe(output["path"])["streams"][1]
                    self.assertEqual(audio["codec_name"], f"pcm_s{depth}be")

    def test_pcm_reset_preview_matches_execution(self):
        data = subprocess.check_output([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=352x288:rate=25",
            "-f", "lavfi", "-i", "sine=sample_rate=48000", "-t", "3",
            "-c:v", "mpeg2video", "-c:a", "pcm_dvd", "-f", "vob", "-"])
        source = self.root/"1.vob"
        source.write_bytes(data)
        self.run_cli("--dry-run", "--recover")
        source.write_bytes(data * 2)
        for options in ([], ["--force"], ["--dry-run"], ["--force", "--dry-run"]):
            with self.subTest(options=options):
                log = self.run_cli("--recover", "--report", *options, status=1)
                self.assertIn("DVD PCM repacking cannot apply packet clock filters", log)
                self.assertEqual(list(self.root.iterdir()), [source])
        disc = self.root/"disc"
        disc.mkdir()
        (disc/"title.VOB").write_bytes(self.samples[0])
        for options in ([], ["--dry-run"]):
            log = self.run_cli("--recover", "--split-titles", *options, status=1)
            self.assertIn("DVD PCM repacking", log)
            self.assertFalse(list(self.root.rglob("*.mkv")))

    def test_internal_clock_reset(self):
        (self.root / "1.vob").write_bytes(self.samples[0] * 2)
        for flags in ((), ("--strict",)):
            log = self.run_cli(*flags, status=1)
            self.assertIn("internal clock reset", log)
            self.assertIn("--recover", log)
        self.assertFalse(self.output.exists())

    def test_repair_resets_and_join_next_title(self):
        sample = self.samples[1]
        source = self.root / "VTS_01_1.VOB"
        source.write_bytes(sample * 3)
        (self.root / "VTS_01_2.VOB").write_bytes(sample)
        log = self.run_cli("--recover", "--dry-run", "--report")
        self.assertIn("stream 2", log)
        self.assertFalse(self.output.exists())
        self.assertFalse((self.root / "output.report.json").exists())
        self.assertIn("Strict", self.run_cli("--repair-clocks", "--strict", status=1))
        self.run_cli("--recover", "--chapters", "--report")
        self.assertEqual(source.read_bytes(), sample * 3)
        report = json.loads((self.root / "output.report.json").read_text())
        self.assertEqual(len(report["titles"]), 2)
        self.assertEqual(len(report["titles"][0]["clock_repairs"]), 6)
        result = report["outputs"][0]
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["output_hashes"], result["source_hashes"])
        self.assertEqual(len(result["source_hashes"]), 3)
        self.assertEqual(result["packets"][0], 480)
        self.assertAlmostEqual(result["duration"], 16, delta=.2)
        info = probe(self.output)
        self.assertAlmostEqual(float(info["chapters"][1]["start_time"]), 12, delta=.15)
        # Check the actual clock at every join. A muxer can clamp backward
        # timestamps to equal values without changing a single payload.
        packets = json.loads(subprocess.check_output([
            "ffprobe", "-v", "error", "-show_entries", "packet=stream_index,pts_time",
            "-of", "json", str(self.output)]))["packets"]
        tracks = [[float(p["pts_time"]) for p in packets if p["stream_index"] == i]
                  for i in range(3)]
        for track in tracks:
            for a, b in zip(track, track[1:]):
                self.assertGreater(b - a, .02)
                self.assertLess(b - a, .08)
        for audio in tracks[1:]:
            for n in range(4):
                self.assertAlmostEqual(tracks[0][120*n] - audio[len(audio)//4*n],
                                       .005, delta=.002)

    def test_isolated_bad_audio_pts_and_video_dts(self):
        data = bytearray(self.samples[0])
        # Flip a high timestamp bit in one private-stream PES and one video
        # PES. The latter still has its correct, separate presentation time.
        audio = [m.start() for m in re.finditer(b"\x00\x00\x01\xbd", data)
                 if data[m.start()+7] & 128]
        video = [m.start() for m in re.finditer(b"\x00\x00\x01\xe0", data)
                 if data[m.start()+7] & 192 == 192]
        data[audio[8]+10] ^= 1
        data[video[60]+15] ^= 16
        path = self.root / "1.VOB"
        path.write_bytes(data)
        self.run_cli(status=1)
        self.run_cli("--recover", "--report")
        report = json.loads((self.root / "output.report.json").read_text())
        self.assertEqual(report["outputs"][0]["status"], "passed")
        self.assertEqual(len(report["titles"][0]["clock_repairs"]), 2)
        path.write_bytes(self.samples[0])
        self.run_cli(".", "reference.mkv")
        def times(file):
            return subprocess.check_output([
                "ffprobe", "-v", "error", "-show_entries", "packet=stream_index,pts,dts",
                "-of", "csv=p=0", str(file)])
        self.assertEqual(times(self.output), times(self.root / "reference.mkv"))

    def test_unmatched_reset_stops_even_in_recover(self):
        # Only audio jumps back. No return to the original clock and no
        # corroborating video reset, so choosing a shared offset is unsafe.
        data = bytearray(self.samples[0])
        headers = [m.start() for m in re.finditer(b"\x00\x00\x01\xbd", data)
                   if data[m.start()+7] & 128]
        for pos in headers[:len(headers)//2]:
            data[pos+10] ^= 1
        (self.root / "1.vob").write_bytes(data)
        log = self.run_cli("--recover", "--report", status=1)
        self.assertIn("disagree across tracks", log)
        self.assertFalse(self.output.exists())
        self.assertFalse((self.root / "output.report.json").exists())

    def test_video_overlap_does_not_shift_rest_of_title(self):
        data = bytearray(self.samples[0])
        headers = [m.start() for m in re.finditer(b"\x00\x00\x01\xe0", data)
                   if data[m.start()+7] & 192 == 192]
        # Simulate an edit with repeated timestamps for two adjacent frames.
        a, b = headers[49:51]
        data[b+9:b+19] = data[a+9:a+19]
        (self.root / "1.vob").write_bytes(data)
        self.run_cli("--repair-clocks", "--report")
        report = json.loads((self.root / "output.report.json").read_text())
        self.assertEqual(report["titles"][0]["clock_repairs"][0]["kind"], "overlap")
        video = subprocess.check_output([
            "ffprobe", "-v", "error", "-select_streams", "v", "-show_entries",
            "packet=pts_time", "-of", "csv=p=0", str(self.output)])
        pts = [float(p) for p in video.splitlines()]
        self.assertGreater(pts[50] - pts[49], .03)
        self.assertAlmostEqual(pts[-1] - pts[0], 119 * 1001 / 30000, delta=.002)

    def test_always_verify_and_recover_clean_input(self):
        (self.root / "1.vob").write_bytes(self.samples[0])
        for obsolete in ("--verify", "--salvage", "--organize", "--audit-indexes", "--force"):
            self.run_cli(obsolete, status=2)
        self.run_cli(str(self.root), "--recover", "--force", "--report", str(self.output))
        report = json.loads((self.root / "output.report.json").read_text())
        self.assertEqual(report["index_audit"]["status"], "unavailable")
        self.assertFalse(report["titles"][0]["clock_repairs"])
        result = report["outputs"][0]
        self.assertEqual(result["output_hashes"], result["source_hashes"])
        self.assertEqual(len(result["output_hashes"]), 2)
        self.assertEqual(result["timing"]["checked_packets"], result["packets"])
        self.assertLessEqual(result["timing"]["max_relative_error_ms"], 1.05)

    def test_same_payload_audio_delay_and_midstream_drift_fail_even_in_recovery(self):
        from dvd_remux.analysis import analyze, RecoveryError
        from dvd_remux.verification import inventory, verify
        source = self.root / "1.vob"
        source.write_bytes(self.samples[1])
        self.run_cli()
        titles = analyze([source], [])
        hashes = inventory(titles, False, [])
        for i, offset in enumerate(("15", r"15*gte(N\,55)")):
            bad = self.root / f"retimed{i}.mkv"
            subprocess.run(["ffmpeg", "-v", "error", "-i", str(self.output),
                            "-map", "0", "-c", "copy", "-bsf:a:1",
                            f"setts=pts=PTS+{offset}:dts=DTS+{offset}", str(bad)], check=True)
            with self.assertRaisesRegex(RecoveryError, "presentation timing"):
                verify(bad, titles, False, hashes, True, [])
            result = verify(bad, titles, False, hashes, True, [], force=True)
            self.assertEqual(result["status"], "damaged")
            self.assertGreater(result["timing"]["max_relative_error_ms"], 14)
            self.assertEqual(result["packets"], result["timing"]["checked_packets"])
            with redirect_stdout(StringIO()) as out:
                verification([result])
            self.assertIn("OUTSIDE TOLERANCE", out.getvalue())
            self.assertIn("1 mismatch accepted with --force", out.getvalue())
            self.assertIn("SHA-256 matched", out.getvalue())

    def test_hash_mismatch_blocks_recovery(self):
        import hashlib
        from dvd_remux.analysis import analyze, RecoveryError
        from dvd_remux.verification import inventory, verify
        source = self.root / "1.vob"
        source.write_bytes(self.samples[0])
        self.run_cli()
        titles = analyze([source], [])
        hashes = inventory(titles, False, [])
        hashes[1] = hashlib.sha256(b"different audio")
        with self.assertRaisesRegex(RecoveryError, "SHA-256 mismatch"):
            verify(self.output, titles, False, hashes, True, [])

        result = verify(self.output, titles, False, hashes, True, [], force=True)
        self.assertEqual(result["status"], "damaged")
        self.assertIn("SHA-256 mismatch", result["forced_mismatches"][0])
        self.assertTrue(result["checks"]["forced"])
        self.assertEqual(result["checks"]["payload"], "mismatch")

    def test_force_missing_packet_reports_incomplete_timing(self):
        from dvd_remux.analysis import analyze, RecoveryError
        from dvd_remux.verification import inventory, verify
        source = self.root / "1.vob"
        source.write_bytes(self.samples[0])
        self.run_cli()
        titles = analyze([source], [])
        hashes = inventory(titles, False, [])
        bad = self.root / "short.mkv"
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(self.output),
                        "-t", "3.5", "-map", "0", "-c", "copy", str(bad)], check=True)
        with self.assertRaises(RecoveryError):
            verify(bad, titles, False, hashes, True, [])
        result = verify(bad, titles, False, hashes, True, [], force=True)
        self.assertFalse(result["timing"]["complete"])
        self.assertIn("packet counts changed", " ".join(result["forced_mismatches"]))
        self.assertEqual(result["status"], "damaged")
        with redirect_stdout(StringIO()) as out:
            verification([result])
        self.assertIn("INCOMPLETE", out.getvalue())
        self.assertIn("SHA-256 MISMATCH", out.getvalue())
