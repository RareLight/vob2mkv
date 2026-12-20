from io import BytesIO
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from dvd_remux.analysis import RecoveryError, analyze
from dvd_remux.authored import parse as parse_index, dvd_seconds
from dvd_remux.fixity import check_manifest
from dvd_remux.indexes import audit
from dvd_remux.program import choose, extents
from dvd_remux.rebuild import compare
from dvd_remux.remux import remux
from dvd_remux.sectors import inspect, reconcile, parse, ZERO, SIZE
from dvd_remux.verification import inventory, verify
from .test_indexes import index, part
from .test_recovery import CLI, probe


def pack(value):
    return (bytes.fromhex("000001ba44000400040143378bf8000001e007ec800000")
            + bytes([value])*2025)


def program_index():
    data = index(12, [0,3,6,9]) + bytes(2*SIZE)
    struct.pack_into(">II", data, 200, 3, 4)
    data[0x202:0x208] = bytes.fromhex("00010401656e")
    struct.pack_into(">HHIIHHHH",data,3*SIZE,1,0,19,12,1,1,1,2)
    struct.pack_into(">HHIII",data,4*SIZE,1,0,309,0,16)
    pgc = 4*SIZE+16
    data[pgc+2:pgc+4] = bytes([2,2])
    data[pgc+12] = 128
    struct.pack_into(">HHH", data, pgc+230,236,238,286)
    data[pgc+236:pgc+238] = bytes([1,2])
    for i in range(2):
        struct.pack_into(">II",data,pgc+238+i*24+4,0x1c0,6*i)
        struct.pack_into(">I",data,pgc+238+i*24+20,6*i+5)
    return data


class FolderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_sector_accounting(self):
        path = self.root / "1.vob"
        bad = bytearray(pack(1))
        bad[18:20] = b"\xff\xff"
        path.write_bytes(pack(3)*2 + ZERO*3 + bad + b"tail")
        scan = inspect(path)
        self.assertEqual(sum(scan["bytes"].values()),path.stat().st_size)
        self.assertEqual([e["kind"] for e in scan["ranges"]],
                         ["repeated_sector","zero_filled","bad_packet_length","partial_sector"])
        self.assertEqual(scan["ranges"][1]["last_sector"],4)
        self.assertEqual(parse(b"x"*SIZE),"missing_pack")
        self.assertEqual(reconcile([scan],{})["raw_minus_demux"],{"0x1e0":4050})

    def test_inference_is_unique_and_contiguous(self):
        data = index(120,list(range(0,120,2)))
        for ext in ("IFO","BUP"):
            (self.root/f"VTS_01_0.{ext}").write_bytes(data)
        path = self.root/"VTS_01_1.VOB"
        path.write_bytes(part(0,120,[i for i in range(0,120,2) if i != 8]))
        result = audit(self.root)
        self.assertEqual(result.status,"inferred")
        self.assertEqual(result.matches[0]["missing_nav"],[8])
        path.rename(self.root/"renamed.VOB")
        self.assertEqual(audit(self.root).status,"misplaced")
        (self.root/"VTS_02_0.IFO").write_bytes(index(120,[i for i in range(0,120,2) if i != 8]+[119]))
        result = audit(self.root)
        self.assertEqual(result.status,"unresolved")
        self.assertFalse(result.plan)

    def test_strict_preview_scans_exact_rename_without_writing(self):
        from dvd_remux.dvd_reader import PCI
        data = bytearray(subprocess.check_output([
            "ffmpeg", "-v", "fatal", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25:duration=3",
            "-f", "lavfi", "-i", "sine=sample_rate=48000:duration=3",
            "-c:a", "ac3", "-c:v", "mpeg2video", "-f", "dvd", "-"]))
        nav = []
        for pos in range(0, len(data), SIZE):
            if data[pos+38:pos+45] == PCI:
                nav.append(pos // SIZE)
                for offset in (45, 1035):
                    struct.pack_into(">I", data, pos+offset, pos // SIZE)
        (self.root / "renamed.VOB").write_bytes(data)
        for ext in ("IFO", "BUP"):
            (self.root / f"VTS_01_0.{ext}").write_bytes(index(len(data)//SIZE, nav))
        files = set(self.root.iterdir())
        cmd = [str(CLI), str(self.root), "--strict"]
        preview = subprocess.run(cmd + ["--dry-run"], input="", capture_output=True, text=True)
        self.assertEqual(preview.returncode, 0, preview.stdout + preview.stderr)
        self.assertIn("organized/VTS_01_1.VOB (from renamed.VOB)", preview.stdout)
        self.assertIn("0 warning entries", preview.stdout)
        self.assertNotIn("(Y)es", preview.stdout)
        refused = subprocess.run(cmd, input="no\n", check=True, capture_output=True, text=True)
        self.assertIn("(Y)es", refused.stdout)
        self.assertEqual(set(self.root.iterdir()), files)

    def test_strict_inferred_match_stops_even_with_a_rename(self):
        nav = list(range(0, 120, 2))
        for ext in ("IFO", "BUP"):
            (self.root / f"VTS_01_0.{ext}").write_bytes(index(120, nav))
        (self.root / "renamed.VOB").write_bytes(part(0, 120, nav[1:]))
        for options in (["--dry-run"], []):
            result = subprocess.run([str(CLI), str(self.root), "--strict", *options],
                                    input="yes\n", capture_output=True, text=True)
            self.assertEqual(result.returncode, 1)
            self.assertIn("Warning: renamed.VOB: inferred index match", result.stderr)
            self.assertNotIn("(Y)es", result.stdout)
            self.assertFalse((self.root / "organized").exists())

    def test_reconstruct_and_reject_conflicts(self):
        original = [pack(n) for n in range(48)]
        paths = [self.root/f"disc {i}.vob" for i in range(3)]
        for p,n in zip(paths,[21,23,24]):
            data = original[:]
            data[n] = ZERO
            p.write_bytes(b"".join(data))
        output = BytesIO()
        result = compare(paths,output)
        self.assertEqual(result["repaired_sectors"],1)
        self.assertEqual(output.getvalue(),b"".join(original))
        # An unrecognized packet type alone is insufficient evidence of damage.
        unknown = bytearray(b"".join(original))
        unknown[21*SIZE+17] = 0xfc
        paths[0].write_bytes(unknown)
        self.assertEqual(compare(paths)["repaired_sectors"],0)
        paths[0].write_bytes(b"".join(original[:21]+[ZERO]+original[22:]))
        data[21] = pack(222)
        paths[-1].write_bytes(b"".join(data))
        result = compare(paths)
        self.assertEqual(result["repaired_sectors"],0)
        self.assertEqual(result["unresolved_sectors"],1)
        paths[-1].write_bytes(pack(199)*48)
        with self.assertRaises(RecoveryError):
            compare(paths)
        paths[0].write_bytes(b"".join(original)[:-1024])
        paths[1].write_bytes(b"".join(original))
        self.assertEqual(compare(paths[:2])["repaired_sectors"],1)

    def test_reconstruct_confirmation_and_fixity(self):
        base,donor = self.root/"base.vob",self.root/"other.vob"
        good = b"".join(pack(i) for i in range(20))
        donor.write_bytes(good)
        damaged = ZERO+good[SIZE:]
        base.write_bytes(damaged)
        cmd = [sys.executable,"-m","dvd_remux.rebuild",str(base),str(donor)]
        dest = self.root/".reconstructed"/base.name
        for answer in ("n","y"):
            log = subprocess.run(cmd,input=answer,text=True,check=True,capture_output=True).stdout
            self.assertIn("Proposed replacements cover 1 sector", log)
            self.assertEqual("replaced 1 sector in a verified copy" in log, answer=="y")
            self.assertEqual(dest.exists(),answer=="y")
        self.assertEqual(dest.read_bytes(),good)
        self.assertEqual(base.read_bytes(),damaged)
        check_manifest(dest.with_suffix(".sha256"))
        with self.assertRaises(subprocess.CalledProcessError):
            subprocess.run(cmd,input="y",text=True,check=True,capture_output=True)

    def test_program_tables_and_cell_order(self):
        data = program_index()
        meta = parse_index(data,12)
        self.assertEqual(meta["chapters"],[[(1,1),(1,2)]])
        self.assertEqual(meta["languages"]["audio"],["en"])
        chain = meta["chains"][0]
        chain["cells"].reverse()
        self.assertEqual(extents(chain,1,(0,3,6,9,12),None),[(1,6,12),(2,0,6)])
        data[204:208]=b"\xff"*4
        with self.assertRaises(ValueError):
            parse_index(data,12)
        with self.assertRaises(ValueError):
            dvd_seconds(bytes.fromhex("00990040"))

    def test_angle_uses_dsi_ids_and_rejects_bad_extents(self):
        cells = [dict(first=0,last=5,mode=mode,block=1,interleaved=True,still=0,
                      command=0,vob=1,cell=n) for mode,n in [(1,1),(3,2)]]
        cells[1]["first"] = 2
        chain = dict(sequential=True,cells=cells)
        def read(start,count):
            b = part(start,2,[start])
            struct.pack_into(">I",b,0x40f,1)
            struct.pack_into(">HBB",b,0x41f,1,0,2 if start==2 else 1)
            return b[:SIZE]
        self.assertEqual(extents(chain,1,(0,2,4,6),read),[(1,0,2),(1,4,6)])
        self.assertEqual(extents(chain,2,(0,2,4,6),read),[(2,2,4)])
        with self.assertRaises(ValueError):
            list(choose(cells,3))
        with self.assertRaises(ValueError):
            extents(chain,1,(0,2,4,6),lambda *_:ZERO)

    def test_interleaved_units_must_belong_to_the_angle_block(self):
        data = program_index()
        pgc = 4*SIZE + 16
        for i, mode in enumerate((1, 3)):
            pos = pgc + 238 + i*24
            data[pos] = (mode << 6) | 0x14
            struct.pack_into(">I", data, pos+8, 3*i)
            struct.pack_into(">I", data, pos+20, 11)
            struct.pack_into(">HBB", data, pgc+286+4*i, 1, 0, i+1)
        for ext in ("IFO", "BUP"):
            (self.root/f"VTS_01_0.{ext}").write_bytes(data)
        video = part(0, 12, [0,3,6,9])
        for i in range(4):
            struct.pack_into(">I", video, i*3*SIZE+0x40f, 2)
            struct.pack_into(">HBB", video, i*3*SIZE+0x41f, 1, 0, 1+i%2)
        path = self.root/"VTS_01_1.VOB"
        cmd = [sys.executable, "-m", "dvd_remux.program", str(self.root), "--pgc", "1"]
        folder = self.root/".program-1-angle-1"
        for vob, cell in ((0,0), (1,3), (2,1)):
            struct.pack_into(">HBB", video, 6*SIZE+0x41f, vob, 0, cell)
            path.write_bytes(video)
            for flags in (["--dry-run"], []):
                result = subprocess.run(cmd+flags, capture_output=True, text=True)
                self.assertEqual(result.returncode, 1)
                self.assertIn("sector 6", result.stderr)
                self.assertFalse(folder.exists())
        struct.pack_into(">HBB", video, 6*SIZE+0x41f, 1, 0, 1)
        path.write_bytes(video)
        subprocess.run(cmd, check=True, capture_output=True)
        self.assertEqual((folder/"program.VOB").read_bytes(), video[:3*SIZE]+video[6*SIZE:9*SIZE])

    def test_program_uses_audited_index_and_rechecks_inventory(self):
        from dvd_remux import program
        data = program_index()
        for ext in ("IFO","BUP"):
            (self.root/f"VTS_01_0.{ext}").write_bytes(data)
        (self.root/"VTS_01_1.VOB").write_bytes(part(0,12,[0,3,6,9]))
        index = self.root/"VTS_01_0.IFO"
        folder = self.root/".program-1-angle-1"
        changed = bytearray(data)
        pos = 4*SIZE+16+238
        changed[pos:pos+48] = data[pos+24:pos+48]+data[pos:pos+24]
        for stage in ("audit", "write_manifest"):
            original = getattr(program, stage)
            def mutate(*args, **kwargs):
                result = original(*args, **kwargs)
                before = index.stat()
                index.write_bytes(changed)
                if stage == "audit":
                    # The audited digest must protect even a same-size edit
                    # with the original modification time.
                    os.utime(index, ns=(before.st_atime_ns, before.st_mtime_ns))
                return result
            index.write_bytes(data)
            with self.subTest(stage=stage), patch.object(program, stage, mutate):
                with self.assertRaises(RecoveryError):
                    program.extract(self.root, 1, 1, False)
                self.assertFalse(folder.exists())

    def test_short_gap_interpolation(self):
        from dvd_remux.playback import FRAME,prepare
        from array import array
        f = array("f",[.2]*FRAME)
        (self.root/"strict.pcm").write_bytes(f.tobytes()*2)
        (self.root/"fallback.pcm").write_bytes(b"")
        bridges = []
        _,muted,_ = prepare(self.root,[0,FRAME+96],1,{0:0,FRAME+96:FRAME*4},{},bridges=bridges)
        self.assertEqual(muted,[])
        self.assertEqual(bridges,[dict(start_ms=32,end_ms=34)])
        self.assertAlmostEqual(array("f",(self.root/"aligned.pcm").read_bytes())[FRAME+10],.2)

    def create(self, codec="ac3", channels=2):
        path = self.root/f"input-{codec}.vob"
        subprocess.run(["ffmpeg","-v","fatal","-f","lavfi","-i","testsrc2=size=320x240:rate=25:duration=2",
                        "-f","lavfi","-i","sine=sample_rate=48000:duration=2","-ac",str(channels),
                        "-c:v","mpeg2video","-b:v","4M","-c:a",codec,"-f","vob",str(path)],check=True)
        return path

    def test_manifest_across_symlinked_parent(self):
        from dvd_remux.fixity import write_manifest
        from dvd_remux.discovery import digest
        a = self.root/"base.vob"
        a.write_bytes(pack(3))
        parent = self.root/"nested"/"real"
        parent.mkdir(parents=True)
        alias = self.root/"short"
        alias.symlink_to(parent)
        receipt = alias/"test.sha256"
        write_manifest(receipt, receipt, {a:digest(a,False).hex()}, [])
        check_manifest(receipt.resolve())
        self.assertIn("../../base.vob",receipt.read_text())

    def test_timeline_offsets_and_drift(self):
        from dvd_remux.analysis import Title
        from dvd_remux.review import SourceReview, Timeline
        video = dict(codec_type="video",index=1)
        audio = dict(codec_type="audio",index=2)
        t = Title([], "start", dict(streams=[video,audio]), packets=[1,1])
        review = SourceReview(t)
        for n in range(10):
            from dvd_remux.analysis import SourcePacket
            review.packet(audio, SourcePacket(2, 1, n, b"", "0", str(3780*n), "2880", "80", "N/A", ""))
        self.assertEqual(t.events[0]["kind"],"source_cadence_drift")
        t.events.clear()
        times = Timeline([t,t])
        for i in (0,1):
            times.check(0,i,1)
            times.check(1,i+.15,1)
        events,checks = times.report([],True)
        self.assertEqual(checks[0]["start_offset_ms"],150)
        self.assertIn("review_av_offset", [e["kind"] for e in events])
        self.assertIn("audio_join", [e["kind"] for e in events])

    def test_manifest_and_review(self):
        path = self.create()
        folder = self.root/"démo files"
        folder.mkdir()
        path = path.rename(folder/path.name)
        subprocess.run([str(CLI),str(folder),"--report"],check=True,capture_output=True)
        output = folder/"output.mkv"
        report = json.loads(output.with_suffix(".report.json").read_text())
        self.assertTrue(report["titles"][0]["completeness"]["reconciled"])
        self.assertEqual(report["outputs"][0]["timeline"][0]["kind"],"title_start")
        self.assertEqual(len(report["outputs"][0]["av_sync"]),1)
        manifest = output.with_suffix(".sha256")
        subprocess.run([str(CLI),str(manifest)],check=True,capture_output=True)
        path.write_bytes(b"changed")
        with self.assertRaises(RecoveryError):
            check_manifest(manifest)
        path.unlink()
        with self.assertRaises(RecoveryError):
            check_manifest(manifest)

    def test_audio_formats(self):
        for codec,n in [("pcm_s16be",2),("mp2",2),("ac3",6)]:
            with self.subTest(codec=codec):
                p = self.create(codec,n)
                self.addCleanup(p.unlink, missing_ok=True)
                dst = self.root/f"{codec}.mkv"
                subprocess.run([str(CLI),str(self.root),str(dst),"--report"],check=True,capture_output=True)
                subprocess.run([sys.executable,"-m","dvd_remux.playback",str(dst)],check=True)
                audio = probe(self.root/f"{codec}.playback.mkv")["streams"][1]
                self.assertEqual((audio["codec_name"],audio["channels"]),("flac",n))
                p.unlink()

    def test_clean_96khz_pcm_preserves_samples_in_24bit_playback(self):
        source = self.root / "1.vob"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=size=320x240:rate=25:duration=1", "-f", "lavfi",
                        "-i", "sine=sample_rate=96000:duration=1", "-ac", "2",
                        "-c:v", "mpeg2video", "-c:a", "pcm_dvd", "-sample_fmt", "s32",
                        "-f", "vob", str(source)], check=True, capture_output=True)
        subprocess.run([str(CLI), str(self.root)], check=True, capture_output=True)
        archive = self.root / "output.mkv"
        subprocess.run([sys.executable, "-m", "dvd_remux.playback", str(archive),
                        "--bits", "24"], check=True, capture_output=True)
        playback = self.root / "output.playback.mkv"
        def checksum(path):
            return subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path),
                                             "-map", "0:a", "-c:a", "pcm_s24le", "-f", "hash", "-"])
        expected = checksum(source)
        self.assertEqual(checksum(archive), expected)
        self.assertEqual(checksum(playback), expected)

    def subtitle_disc(self):
        p = self.create()
        data=p.read_bytes()
        spu=bytes.fromhex("001e00060000000000060103012304ffff050000010000010600040005ff")
        packet=bytes.fromhex("808005210005bf2120")+spu
        header=data[:14]+bytes.fromhex("000001bd")+len(packet).to_bytes(2,"big")+packet
        pad=SIZE-len(header)-6
        block=header+bytes.fromhex("000001be")+pad.to_bytes(2,"big")+bytes([255])*pad
        p.write_bytes(data[:10*SIZE]+block+data[10*SIZE:])
        return p, data

    def test_subtitle_palette_and_chapters(self):
        p, data = self.subtitle_disc()
        titles=analyze([p],[])
        titles[0].authored=dict(palette_ycrcb=["108080","eb8080"]*8, track_languages={2:"en"},
                                chapter_sectors=[0,len(data)//SIZE//2])
        h=inventory(titles,False,[])
        out=self.root/"sub.mkv"
        remux(titles,out,True,[])
        result=verify(out,titles,True,h,False,[])
        self.assertTrue(result["subtitle_palette_verified"])
        self.assertEqual(len(probe(out)["chapters"]),2)
        self.assertEqual(probe(out)["streams"][2]["tags"]["language"],"en")
        subprocess.run([sys.executable, "-m", "dvd_remux.playback", str(out)], check=True)
        report = json.loads((self.root/"sub.playback.report.json").read_text())
        self.assertTrue(report["subtitles_verified"])
        p.write_bytes(p.read_bytes()*2)
        for options in ([], ["--dry-run"]):
            proc = subprocess.run([str(CLI), str(self.root), "--recover", "--force", *options],
                                  text=True, capture_output=True)
            self.assertEqual(proc.returncode, 1)
            self.assertIn("clock resets disagree across tracks", proc.stderr)
            self.assertFalse((self.root/"output.mkv").exists())

    def test_video_concealment_verifies_frames_and_preserves_archive(self):
        path = self.create()
        src = self.root/"archive.mkv"
        subprocess.run(["ffmpeg","-v","error","-i",str(path),"-c","copy","-output_ts_offset","5",str(src)],check=True)
        packets = json.loads(subprocess.check_output([
            "ffprobe","-v","error","-show_packets","-select_streams","v","-of","json", str(src)]))
        v = packets["packets"][15]
        pos = int(v["pos"])+int(v["size"])//2
        data = bytearray(src.read_bytes())
        data[pos:pos+128] = bytes(128)
        src.write_bytes(data)
        log = subprocess.run([sys.executable,"-m","dvd_remux.conceal",str(src)],
                             check=True, text=True, capture_output=True).stdout
        self.assertIn("Run summary — 1 picture replaced", log)
        result = json.loads((self.root/"archive.concealed.report.json").read_text())
        self.assertEqual(result["local_edit_count"], 1)
        self.assertEqual(result["verified_frames"],50)
        self.assertEqual(probe(self.root/"archive.concealed.mkv")["streams"][0]["codec_name"], "ffv1")
        self.assertEqual(result["timeline"][0]["replacement_frame"],14)
        self.assertAlmostEqual(result["timeline"][0]["seconds"], float(v["pts_time"])-5, delta=.01)
        self.assertEqual(src.read_bytes(),data)
        check_manifest(self.root/"archive.concealed.sha256")

    def test_program_copy_and_manifest(self):
        data = program_index()
        for ext in ("IFO","BUP"):
            (self.root/f"VTS_01_0.{ext}").write_bytes(data)
        video = part(0,12,[0,3,6,9])
        (self.root/"VTS_01_1.VOB").write_bytes(video)
        cmd = [sys.executable,"-m","dvd_remux.program",str(self.root),"--pgc","1"]
        folder = self.root/".program-1-angle-1"
        preview = subprocess.run(cmd+["--dry-run"],capture_output=True,check=True,text=True)
        self.assertIn("planned extraction of 12 sectors", preview.stdout)
        self.assertFalse(folder.exists())
        log = subprocess.run(cmd,capture_output=True,check=True,text=True).stdout
        self.assertIn("Run summary — copied 12 sectors", log)
        self.assertEqual((folder/"program.VOB").read_bytes(),video)
        check_manifest(folder/"program.sha256")

    def test_relocated_split_with_equal_hashes(self):
        import hashlib
        from dvd_remux.review import inherit_timeline
        src = self.root/"disc"/"show.title-01.mkv"
        src.parent.mkdir()
        src.write_bytes(b"recording")
        sha = hashlib.sha256(src.read_bytes()).hexdigest()
        report = self.root/"show.report.json"
        manifest = self.root/"show.sha256"
        def recover(folders, verified=True):
            outputs = [dict(file=src.name, path=f"/old/{folder}/{src.name}",
                            relative_path=f"{folder}/{src.name}", sha256=sha,
                            timeline=[dict(seconds=i)]) for i, folder in enumerate(folders)]
            report.write_text(json.dumps(dict(outputs=outputs)))
            if verified:
                manifest.write_text(f"{sha}  disc/{src.name}\n"
                                    f"{hashlib.sha256(report.read_bytes()).hexdigest()}  show.report.json\n")
            else:
                manifest.unlink(missing_ok=True)
                report.replace(src.parent/report.name)
            result = {"timeline": []}
            inherit_timeline(src, sha, result)
            return result["timeline"]
        self.assertEqual(recover(["other", "disc"]), [dict(seconds=1)])
        self.assertEqual(recover(["disc", "disc"]), [])
        self.assertEqual(recover(["other"]), [])
        self.assertEqual(recover(["other", "disc"], verified=False), [])
        self.assertEqual(recover(["other"], verified=False), [])

    def test_sibling_manifest_must_identify_both_files(self):
        from dvd_remux.discovery import digest
        from dvd_remux.review import inherit_timeline
        src = self.root / "show.mkv"
        src.write_bytes(b"recording")
        sha = digest(src, False).hex()
        report = src.with_suffix(".report.json")
        archive, local = dict(seconds=1), dict(seconds=2)
        report.write_text(json.dumps(dict(sha256=sha, timeline=[archive])))
        manifest = src.with_suffix(".sha256")
        media = f"{sha}  {src.name}\n"
        history = f"{digest(report, False).hex()}  {report.name}\n"

        def inherited():
            result = {"timeline": [local]}
            inherit_timeline(src, sha, result)
            return result["timeline"]

        self.assertEqual(inherited(), [archive, local])
        manifest.write_text(media + history)
        self.assertEqual(inherited(), [archive, local])
        for data in (media, history, media + history * 2, media * 2 + history,
                     media.replace(sha, "0"*64) + history, "malformed"):
            with self.subTest(manifest=data):
                manifest.write_text(data)
                self.assertEqual(inherited(), [local])

    def test_edited_archive_report_is_excluded_from_listening_copy(self):
        self.create()
        subprocess.run([str(CLI), str(self.root), "--report"], check=True, capture_output=True)
        report = self.root / "output.report.json"
        data = json.loads(report.read_text())
        data["outputs"][0]["timeline"].append(dict(kind="fabricated", seconds=1))
        report.write_text(json.dumps(data))
        with self.assertRaises(RecoveryError):
            check_manifest(self.root / "output.sha256")
        proc = subprocess.run([sys.executable, "-m", "dvd_remux.playback",
                               str(self.root / "output.mkv")], check=True, capture_output=True, text=True)
        self.assertIn("report checksum mismatch", proc.stdout)
        result = json.loads((self.root / "output.playback.report.json").read_text())
        self.assertNotIn("source_report", result)
        self.assertEqual(len(result["timeline"]), result["local_edit_count"])
        check_manifest(self.root / "output.playback.sha256")

    def test_report_candidates_and_conflicts(self):
        import hashlib
        from dvd_remux.review import inherit_timeline
        src = self.root/"disc"/"a.title-100.mkv"
        src.parent.mkdir()
        src.write_bytes(b"source")
        sha = hashlib.sha256(src.read_bytes()).hexdigest()
        local = dict(seconds=None, kind="local")
        sibling = src.with_suffix(".report.json")
        report = self.root/"a.report.json"
        entry = dict(file=src.name, path=str(src), sha256=sha, timeline=[dict(seconds=1)])
        report.write_text(json.dumps(dict(outputs=[entry])))

        def inherited():
            result = {"timeline": [local]}
            inherit_timeline(src, sha, result)
            self.assertEqual(result["timeline"][-1], local)
            return result.get("source_report")

        self.assertIsNone(inherited())
        manifest = self.root/"a.sha256"
        manifest.write_text(f"{sha}  disc/{src.name}\n"
                            f"{hashlib.sha256(report.read_bytes()).hexdigest()}  a.report.json\n")
        self.assertEqual(inherited(), str(report))
        sibling.write_bytes(report.read_bytes())
        self.assertEqual(inherited(), str(sibling))
        sibling.write_text(json.dumps(dict(entry, timeline=[])))
        self.assertIsNone(inherited())
        sibling.unlink()
        report.write_text("{}")
        self.assertIsNone(inherited())
        manifest.unlink()
        nearby = src.parent/"a.report.json"
        other = dict(entry, path="/different/" + src.name)
        nearby.write_text(json.dumps(dict(outputs=[other, other])))
        self.assertIsNone(inherited())
        nearby.write_text(json.dumps(dict(outputs=[other, entry])))
        self.assertEqual(inherited(), str(nearby))
        nearby.rename(sibling)
        sibling.write_text("{")
        self.assertIsNone(inherited())
        sibling.unlink()
        sibling.symlink_to(report)
        self.assertIsNone(inherited())
        sibling.unlink()
        sibling.write_text(json.dumps(other))
        self.assertEqual(inherited(), str(sibling))
        sibling.unlink()
        nearby.write_text(json.dumps(dict(outputs=[entry])))
        src = src.rename(src.parent/"a.title-001.mkv")
        self.assertIsNone(inherited())

    def test_mapped_sector_damage_and_report_identity(self):
        from dvd_remux.review import inherit_timeline
        from dvd_remux.discovery import digest
        path = self.create()
        data = bytearray(path.read_bytes())
        data[24*SIZE:25*SIZE] = ZERO
        path.write_bytes(data)
        subprocess.run([str(CLI),str(self.root),"--recover","--report"],check=True,capture_output=True)
        dst = self.root/"output.mkv"
        result = {"timeline":[]}
        inherit_timeline(dst,"unrelated",result)
        self.assertFalse(result["timeline"])
        inherit_timeline(dst,digest(dst,False).hex(),result)
        selected = [e for e in result["timeline"] if e["kind"] == "zero_filled"]
        self.assertEqual(selected[0]["first_sector"],24)
        self.assertIsNotNone(selected[0]["timestamp"])

    def test_large_split_report_inheritance(self):
        import hashlib
        from dvd_remux.evidence import Rows, spool, write_json
        from dvd_remux.review import inherit_timeline
        src = self.root/"archive.title-01.mkv"
        src.write_bytes(b"media")
        sha = hashlib.sha256(b"media").hexdigest()
        report = self.root/"archive.report.json"
        events = [{"kind":"zero_filled", "seconds": 2, "label":'é/\\"'}, {"seconds":None}]
        for outputs in (False, True):
            entry = dict(timeline=events, file=src.name, sha256=sha)
            data = {"sectors":["𐀀"*1000]*100, "outputs":[{"sha256":"other","timeline":events}, entry]} if outputs else entry
            if not outputs:
                report = src.with_suffix(".report.json")
            else:
                report.unlink()
                report = self.root/"archive.report.json"
            report.write_text(json.dumps(data, ensure_ascii=False))
            with spool():
                result = dict(timeline=[dict(kind="edit", seconds=2)])
                inherit_timeline(src, sha, result)
                self.assertIsInstance(result["timeline"], Rows)
                stream = __import__("io").StringIO()
                write_json(stream, result)
                self.assertEqual(json.loads(stream.getvalue())["timeline"],
                                 [events[0], dict(kind="edit", seconds=2), events[1]])
                with report.open("a") as fp:
                    fp.write("}")
                local = dict(timeline=[])
                inherit_timeline(src, sha, local)
                self.assertEqual(local, dict(timeline=[]))

    def test_review_time_domains(self):
        from dvd_remux.analysis import Title
        from dvd_remux.review import Timeline
        t = Title([], "start", dict(streams=[dict(codec_type="video", index=1)]),
                  packets=[2], events=[dict(kind="damage", stream=1, packet=1)])
        for origin in (0, 5):
            timeline = Timeline([t], origin)
            timeline.check(0, origin, .04)
            timeline.check(0, origin+.04, .04)
            events, _ = timeline.report([], True)
            self.assertEqual(events[-1]["timestamp"], "00:00:00.040")
            events, _ = timeline.report([], False)
            self.assertIsNone(events[0]["seconds"])

    def test_derivative_integrity_and_local_counts(self):
        from dvd_remux.discovery import digest
        src = self.create()
        subprocess.run([str(CLI), str(self.root), "--split-titles", "--report"], check=True, capture_output=True)
        archive = self.root/"output.title-01.mkv"
        initial = digest(archive, False)
        cmd = [sys.executable, "-m", "dvd_remux.playback", str(archive)]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
        result = json.loads((self.root/"output.title-01.playback.report.json").read_text())
        self.assertEqual(result["local_edit_count"], 0)
        self.assertIn("0 muted intervals", proc.stdout)
        self.assertTrue(any(e["kind"] == "title_start" for e in result["timeline"]))
        self.assertEqual(digest(archive, False), initial)
        self.assertTrue(result["sample_count"] > 0)
        self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
        check_manifest(self.root/"output.title-01.playback.sha256")
        self.assertTrue(src.exists())

    def test_damaged_video_recovery_and_split_concealment(self):
        path = self.create()
        packets = json.loads(subprocess.check_output([
            "ffprobe", "-v", "error", "-show_packets", "-select_streams", "v", "-of", "json", str(path)]))
        pos = int(packets["packets"][15]["pos"])
        data = bytearray(path.read_bytes())
        data[pos+256:pos+384] = bytes(128)
        path.write_bytes(data)
        subprocess.run([str(CLI), str(self.root), "--recover", "--split-titles", "--report"],
                       capture_output=True, check=True)
        report = json.loads((self.root/"output.report.json").read_text())["outputs"][0]
        self.assertEqual(report["status"], "damaged")
        src = Path(report["path"])
        self.assertTrue(report["decode_errors"][0]["timestamp"])
        proc = subprocess.run([sys.executable, "-m", "dvd_remux.conceal", str(src)],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(src.with_suffix(".concealed.report.json").read_text())
        self.assertEqual(result["local_edit_count"], 1)
        self.assertEqual(len(result["timeline"]), len(report["timeline"])+1)
        self.assertEqual(result["verified_frames"], 50)
        check_manifest(src.with_suffix(".concealed.sha256"))

    def test_collection_qualification_matrix(self):
        from dvd_remux.discovery import digest
        recording, _ = self.subtitle_disc()
        original = digest(recording, False)
        for split in (False, True):
            for report in (False, True):
                folder = self.root/f"collection {int(split)} {int(report)}"
                for label in ("Disc 2", "Disc 10"):
                    home = folder/label/"VIDEO_TS"
                    home.mkdir(parents=True)
                    (home/"VTS_01_1.VOB").write_bytes(recording.read_bytes())
                args = [str(CLI), str(folder), "--chapters"]
                if split:
                    args.append("--split-titles")
                if report:
                    args.append("--report")
                run = subprocess.run(args, capture_output=True, text=True)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertTrue("Run summary" in run.stdout)
                self.assertEqual((folder/"output.report.json").exists(), report)
                products = sorted(folder.rglob("*.mkv"))
                self.assertEqual(len(products), 2 if split else 1)
                for product in products:
                    info = probe(product)
                    self.assertEqual(len(info["chapters"]), 1 if split else 2)
                    self.assertEqual([s["codec_type"] for s in info["streams"]],
                                     ["video","audio","subtitle"])
                if report:
                    outputs = json.loads((folder/"output.report.json").read_text())["outputs"]
                    for o in outputs:
                        self.assertEqual(o["status"], "passed")
                        self.assertEqual(o["output_hashes"], o["source_hashes"])
                        self.assertEqual(o["checks"]["planned_timing"], "passed")
                check_manifest(folder/"output.sha256")
                for source in folder.rglob("*.VOB"):
                    self.assertEqual(digest(source, False), original)
