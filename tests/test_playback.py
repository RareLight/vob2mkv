import json
import math
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
from array import array
from unittest.mock import patch

from dvd_remux import playback
from dvd_remux.analysis import RecoveryError
from dvd_remux.playback import detect, FRAME, RATE


class SelectiveAudio(unittest.TestCase):
    def pcm_archive(self, root, rate, seconds):
        src = root / "source.mkv"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        f"color=size=160x120:rate=25:duration={seconds}",
                        "-f", "lavfi", "-i", f"sine=sample_rate={rate}:duration={seconds}",
                        "-c:v", "mpeg2video", "-c:a", "pcm_s16le", str(src)], check=True)
        return src

    def test_flac_frame_rounding(self):
        for rate in (48000, 96000):
            with self.subTest(rate=rate), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                src = self.pcm_archive(root, rate, 2)
                result = playback.convert(src, root / "listen.mkv", 24)
                self.assertEqual(result["sample_count"], 2 * rate)

    def test_flac_drift_with_unchanged_samples_and_endpoints(self):
        encode = playback.encode_audio

        def packets(path):
            data = subprocess.check_output([
                "ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                "packet=pts,duration", "-of", "csv=p=0", str(path)], text=True)
            return [tuple(map(int, line.split(","))) for line in data.splitlines()]

        def retime(src, dst, *args):
            sound = encode(src, dst, *args)
            original = packets(dst)
            # Allow for different FLAC block sizes across FFmpeg versions.
            # Each step differs by only 1 ms from the reported packet duration.
            step = original[0][1]
            last = original[-1][0]
            n = len(original) - 1
            ramp = rf"min({step+1}*N\,{last}-{step-1}*({n}-N))"
            shifted = dst.with_name("shifted.mkv")
            subprocess.run(["ffmpeg", "-v", "error", "-copyts", "-i", str(dst),
                            "-map", "0", "-c", "copy", "-bsf:a",
                            f"setts=pts={ramp}:dts={ramp}", str(shifted)], check=True)
            actual = packets(shifted)
            self.assertEqual((actual[0], actual[-1]), (original[0], original[-1]))
            self.assertGreater(max(a[0]-b[0] for a,b in zip(actual, original)), 80)
            shifted.replace(dst)
            return sound

        with tempfile.TemporaryDirectory() as tmp, patch.object(playback, "encode_audio", retime):
            root = Path(tmp)
            src = self.pcm_archive(root, 48000, 20)
            with self.assertRaisesRegex(RecoveryError, "audio timing mismatch"):
                playback.convert(src, root / "listen.mkv", 24)

    def test_recovered_frame_boundary_clicks_are_smoothed_without_muting(self):
        from dvd_remux.playback import prepare
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            clean = array('f', [.25] * FRAME)
            (folder / 'strict.pcm').write_bytes(clean.tobytes() * 2)
            (folder / 'fallback.pcm').write_bytes(array('f', [-.4] * FRAME).tobytes())
            kept, muted, joins = prepare(folder, [0, FRAME, 2*FRAME], 1,
                                         {0: 0, 2*FRAME: FRAME*4}, {FRAME: 0})
            result = array('f', (folder / 'aligned.pcm').read_bytes())
            self.assertEqual(len(result), 3*FRAME)
            self.assertEqual((kept, muted, joins), (FRAME, [], [32, 64]))
            self.assertAlmostEqual(result[FRAME + 50], -.4)
            self.assertLess(max(abs(x-y) for x,y in zip(result, result[1:])), .05)

    def test_good_sound_pop_static_and_tone(self):
        rng = random.Random(42)
        def tone(freq):
            return [0.15 * math.sin(2 * math.pi * freq * i / RATE) for i in range(FRAME)]
        voice = tone(500)
        control = [voice] * 4
        self.assertFalse(detect(voice, control, 1))
        self.assertFalse(detect(tone(6000), [tone(6000)] * 4, 1))
        for noise in (tone(6500), [rng.uniform(-.25,.25) for _ in voice]):
            self.assertTrue(detect(noise, control, 1))
        click = voice[:]
        click[550] = .91
        intervals = detect(click, control, 1)
        self.assertTrue(any(a <= 550 < b for a, b in intervals))
        self.assertLess(sum(b - a for a, b in intervals), FRAME // 2)

    def test_playback_keeps_valid_audio_inside_crc_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "source.mkv"
            # DVD packets carry full frames, without an MKV encoder delay.
            track = root / "audio.ac3"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            "sine=sample_rate=48000:duration=1", "-c:a", "ac3",
                            "-b:a", "192k", str(track)], check=True)
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            "testsrc2=size=320x240:rate=25:duration=1",
                            "-itsoffset", "0.033", "-i", str(track),
                            "-c:v", "mpeg2video", "-c:a", "copy", str(src)], check=True)
            audio = track.read_bytes()
            data = bytearray(src.read_bytes())
            # Damage the CRC of one 192 kbps, 32 ms frame without changing the signal.
            pos = data.index(audio[10*768:11*768])
            data[pos+767] ^= 1
            src.write_bytes(data)
            for bits, options in [(16, []), (24, ["--bits", "24"])]:
                out = root / ("source.playback.mkv" if bits == 16 else "listen-24.mkv")
                proc = subprocess.run([sys.executable, "-m", "dvd_remux.playback", str(src),
                                       *([out.name] if bits == 24 else []), *options],
                                      check=True, timeout=30, capture_output=True, text=True)
                self.assertIn(f"Run summary — {bits}-bit FLAC", proc.stdout)
                self.assertIn("rejected 1 audio frame, 0 undecodable", proc.stdout)
                self.assertIn("0 muted intervals (0.00 ms silence)", proc.stdout)
                depth = subprocess.check_output([
                    "ffprobe", "-v", "error", "-select_streams", "a:0",
                    "-show_entries", "stream=bits_per_raw_sample", "-of", "csv=p=0", str(out)])
                self.assertEqual(int(depth), bits)
                result = json.loads(out.with_suffix(".report.json").read_text())
                self.assertEqual(result["retained_suspect_samples"], 1536)
                self.assertEqual(result["mutes"], [])
                self.assertEqual(result["bits"], bits)
                from dvd_remux.fixity import check_manifest
                check_manifest(out.with_suffix(".sha256"))
                self.assertEqual(result["start_ms"], 33)
                self.assertTrue(result["video_verified"] and result["pcm_verified"])
            self.assertEqual(src.read_bytes(), data)

    def test_audio_alignment_contract(self):
        from dvd_remux.audio_repair import align_frames
        for rate in (48000, 96000):
            ms = rate//1000
            frames = {0: (0, ms//2), ms//2: (2*ms, ms//2)}
            self.assertEqual(align_frames([0,0], frames, frames, "pcm_s16be", rate)[0],
                             [0, ms//2])
            with self.assertRaises(RecoveryError):
                align_frames([0,3*ms], frames, frames, "pcm_s16be", rate)
        frames = {0: (0,1500), 1500: (6000,1536)}
        self.assertEqual(align_frames([-36,1500], frames, frames, "ac3", RATE)[0], list(frames))
        for codec, length in (("ac3",1536), ("mp2",1152), ("mp3",1152)):
            _, sizes = align_frames([0,length], {}, {0:(0,length)}, codec, RATE)
            self.assertEqual(sizes, {0:length,length:length})
            with self.assertRaises(RecoveryError):
                align_frames([0], {0:(0,10)}, {0:(0,11)}, codec, RATE)

    def test_aligned_float_reference(self):
        from dvd_remux.playback import prepare
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            sound = array("f", [.15,-.15]*FRAME)
            (folder/"strict.pcm").write_bytes(sound.tobytes()*2)
            (folder/"fallback.pcm").write_bytes(b"")
            prepare(folder, [0, 2*FRAME], 2, {0:0, 2*FRAME:FRAME*8}, {})
            data = array("f", (folder/"aligned.pcm").read_bytes())
            self.assertEqual(data[:2*(FRAME-96)], sound[:-192])
            self.assertEqual(data[-2*(FRAME-96):], sound[192:])
            self.assertFalse(any(data[FRAME*2:FRAME*4]))
            self.assertNotEqual(data[(FRAME-95)*2], sound[(FRAME-95)*2])

    def test_edit_decisions_are_replayable(self):
        from dvd_remux.audio_repair import prepare, edited_samples, assess_window
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            samples = array("f", [.25, -.1]*FRAME)
            (folder/"strict.pcm").write_bytes(samples.tobytes()*2)
            (folder/"fallback.pcm").write_bytes(b"")
            def render():
                edits = []
                prepare(folder, [0,2*FRAME], 2, {0:0, 2*FRAME:FRAME*8}, {}, edits=edits)
                return edits, (folder/"aligned.pcm").read_bytes()
            edits, data = render()
            self.assertEqual(render(), (edits,data))
            self.assertEqual([(e.action,e.start,e.end) for e in edits],
                             [("fade_out",FRAME-96,FRAME), ("silence",FRAME,2*FRAME),
                              ("fade_in",2*FRAME,2*FRAME+96)])
            self.assertEqual(edited_samples(edits+edits,2), (FRAME+192, [FRAME+192]*2))
            expected = array("f", samples*3)
            actual = array("f", data)
            untouched = [i for i in range(len(actual)) if not any(
                e.start <= i//2 < e.end and i%2 in e.channels for e in edits)]
            self.assertTrue(all(actual[i] == expected[i] for i in untouched))
            actual[untouched[0]] = 0
            self.assertFalse(all(actual[i] == expected[i] for i in untouched))
        self.assertEqual(assess_window([.2]*32, []), None)
        self.assertTrue(assess_window([0, float("nan")], []))
        self.assertTrue(assess_window([0, .95, 0], []))
