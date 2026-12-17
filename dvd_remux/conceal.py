"""Make a separate FFV1 playback copy holding the preceding frame at decoder errors."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from .analysis import RecoveryError
from .diagnostics import decode, origin_ms
from .discovery import digest
from .fixity import write_manifest
from .remux import destination, preflight, staging
from .evidence import spool, write_json
from .review import inherit_timeline
from .summary import count


def pictures(path):
    cmd = ["ffmpeg", "-nostdin", "-v", "fatal", "-copyts", "-i", str(path),
           "-map", "0:v:0", "-fps_mode", "passthrough", "-enc_time_base", "1:1000",
           "-f", "framehash", "-hash", "sha256", "-"]
    frames = []
    with tempfile.TemporaryFile(mode="w+") as log:
        subprocess.run(cmd, stdout=log, check=True, timeout=7200)
        log.seek(0)
        for line in log:
            if not line.startswith("#"):
                _, _, pts, _, _, sha = line.split(",")
                frames.append((int(pts), sha.strip()))
    if not frames or any(a[0] >= b[0] for a,b in zip(frames,frames[1:])):
        raise RecoveryError("No unambiguous decoded video timeline")
    return frames


def other_packets(path, info):
    # Check all pass-through tracks in stream order, independent of interleaving.
    others = {}
    for s in info["streams"]:
        if s["codec_type"] != "video":
            others[s["index"]] = (s["codec_name"], hashlib.sha256())
    if others:
        cmd = ["ffprobe", "-v", "fatal", "-show_entries", "packet=stream_index,pts_time,data_hash",
               "-show_data_hash", "sha256", "-of", "compact=p=0:nk=1", str(path)]
        with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
            for line in proc.stdout:
                idx, _, packet = line.partition(b"|")
                if idx.isdigit() and int(idx) in others:
                    others[int(idx)][1].update(packet)
            if proc.wait():
                raise RecoveryError("Failed to scan copied streams")
    return [(name, h.hexdigest()) for name,h in others.values()]


def probe(path):
    return json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams",
                      "-show_format", "-of", "json", str(path)], timeout=90))


def convert(src, output, requested):
    info = probe(src)
    if sum(s["codec_type"] == "video" for s in info["streams"]) != 1:
        raise RecoveryError("Select an MKV containing a single video track")
    errors = decode(src, info)
    candidates = {e["timestamp"]: e for e in errors if e["type"] == "video" and e["timestamp"]}
    if not candidates or set(requested) - candidates.keys():
        raise RecoveryError("No matching, timestamped video decode errors")
    frames = pictures(src)
    positions = {pts: n for n,(pts,_) in enumerate(frames)}
    origin = origin_ms(info) / 1000
    selected = {}
    for stamp in requested or candidates:
        error = candidates[stamp]
        n = positions.get(round((origin + error["seconds"])*1000))
        if not n:
            raise RecoveryError(f"{stamp}: no matching frame with a preceding picture")
        selected[n] = error
    if len(selected) > 64:
        raise RecoveryError("More than 64 damaged pictures. Select isolated positions with --at")
    filters = []
    edits = []
    for n in sorted(selected):
        prior = n-1
        while prior in selected:
            prior -= 1
        if frames[n][0] - frames[prior][0] > 200:
            raise RecoveryError("Cannot bridge more than 200 ms of video")
        k = len(filters)
        srcpad = "0:v:0" if not k else f"out{k}"
        filters.append(f"[{srcpad}]split[a{k}][b{k}];[a{k}][b{k}]"
                       f"freezeframes=first={n}:last={n}:replace={prior}[out{k+1}]")
        edits.append(dict(selected[n], kind="held_picture", frame=n, replacement_frame=prior))
        frames[n] = (frames[n][0], frames[prior][1])
    subprocess.run(["ffmpeg","-v","fatal","-nostdin","-n","-copyts","-i",str(src),
                    "-filter_complex",";".join(filters),"-map",f"[out{len(filters)}]",
                    "-map","0:a?","-map","0:s?","-map","0:t?","-map_chapters","0",
                    "-c:v","ffv1","-level:v","3","-c:a","copy","-c:s","copy","-c:t","copy",
                    "-fps_mode:v","passthrough","-enc_time_base:v","1:1000",str(output)],
                   timeout=7200, check=True)
    if frames != pictures(output):
        raise RecoveryError("Unexpected decoded picture or presentation time change")
    if other_packets(src,info) != other_packets(output,probe(output)):
        raise RecoveryError("Non-video packet payloads or timestamps changed")
    return dict(archive=str(src), timeline=edits, source_errors=errors,
                verified_frames=len(frames), copied_tracks_verified=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", nargs="?")
    parser.add_argument("--at", action="append", default=[], help="limit to this HH:MM:SS.mmm, repeatable")
    args = parser.parse_args()
    src = args.archive.resolve(strict=True)
    dst = destination(args.output or src.stem+".concealed.mkv",src.parent)
    if src.suffix.lower() != ".mkv" or dst.suffix.lower() != ".mkv":
        parser.error("Use MKV paths")
    report, manifest = dst.with_suffix(".report.json"), dst.with_suffix(".sha256")
    jobs = [(p,[]) for p in (dst,report,manifest)]
    preflight(jobs, False, {dst: None})
    original = digest(src,False).hex()
    with spool(), staging(jobs) as (output,sidecar,receipt):
        result = convert(src,output,args.at)
        held = len(result["timeline"])
        inherit_timeline(src,original,result)
        result["sha256"] = digest(output,False).hex()
        if original != digest(src,False).hex():
            raise RecoveryError("Archive changed during preparation")
        with sidecar.open("x", encoding="utf8") as fp:
            write_json(fp, result)
            fp.write("\n")
        write_manifest(receipt,manifest,{src:original,dst:result["sha256"]},[(sidecar,report)])
    print(f"Created {dst}. Verified {result['verified_frames']} pictures.")
    print(f"Run summary — {count(held, 'picture')} replaced with a preceding frame in the FFV1 copy.")
    print("  Picture timing and copied tracks verified. Archive unchanged.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RecoveryError, subprocess.SubprocessError) as exc:
        sys.exit(f"Error: {exc}")
