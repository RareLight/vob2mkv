"""Exercise the archive pipeline with fragmented synthetic sectors on macOS/Linux."""
from contextlib import redirect_stdout, redirect_stderr
import io
import json
from pathlib import Path
import resource
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
MIB = 1024**2


def measure(root, report):
    sys.path.insert(0, str(ROOT))
    from dvd_remux import cli, evidence
    start = time.monotonic()
    log = io.StringIO()
    with evidence.spool() as db, redirect_stdout(log), redirect_stderr(log):
        status = cli.run([str(root), "--recover"] + (["--report"] if report else []))
        size = db.execute("PRAGMA page_count").fetchone()[0] * db.execute("PRAGMA page_size").fetchone()[0]
    if status:
        raise RuntimeError(log.getvalue()[-1500:])
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    print(json.dumps([round(rss/(MIB if sys.platform == "darwin" else 1024), 2),
                      round(time.monotonic()-start, 2), round(size/MIB, 2), log.getvalue()]))


def check(size, report):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        path = root/"test.VOB"
        subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","testsrc2=size=352x288:rate=25",
                        "-t","2","-c:v","mpeg2video","-f","vob",str(path)], check=True)
        with path.open("ab") as f:
            chunk = (bytes(2048) + b"\xff"*2048) * 256
            for _ in range(size):
                f.write(chunk)
        result = subprocess.check_output([sys.executable, __file__, tmp, str(int(report))], text=True)
        rss, elapsed, storage, log = json.loads(result)
        count = size * 512
        if f"{count} suspect sector ranges" not in log:
            raise AssertionError(log[-1500:])
        if report:
            # Validate outside the measured process. The serializer emits one
            # range per line in both the source inventory and final timeline.
            seen = 0
            first = None
            with (root/"output.report.json").open() as f:
                for line in f:
                    if '"first_sector": ' in line:
                        sector = int(line.split('"first_sector": ')[1].split(",")[0])
                        if first is None:
                            first = sector
                        if not count or sector != first + seen % count:
                            raise AssertionError("missing or unordered sector")
                        seen += 1
            if seen != 2*count:
                raise AssertionError((seen, count))
        print(size, report, count, rss, elapsed, storage, flush=True)
        return rss


def measure_history(folder):
    sys.path.insert(0, str(ROOT))
    from dvd_remux.evidence import spool, write_json
    from dvd_remux.review import inherit_timeline
    result = {"timeline": [{"kind": "local", "seconds": None}]}
    start = time.monotonic()
    with spool() as db:
        inherit_timeline(folder/"film.title-01.mkv", "a"*64, result)
        if "source_report" not in result:
            raise AssertionError("missing history")
        merged = time.monotonic()
        with (folder/"out").open("w") as fp:
            write_json(fp, result)
        size = db.execute("PRAGMA page_count").fetchone()[0] * db.execute("PRAGMA page_size").fetchone()[0]
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    print(json.dumps([round(rss/(MIB if sys.platform == "darwin" else 1024), 2),
                      round(merged-start, 2), round(time.monotonic()-merged, 2), round(size/MIB, 2)]))


def check_history(size):
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder/"film.title-01.mkv").touch()
        item = json.dumps({"seconds": 1, "kind": "damage", "details": "x"*3980})
        count = size*256
        with (folder/"film.report.json").open("w") as fp:
            fp.write('{"outputs":[{"sha256":"other","timeline":[]},{"timeline":[')
            for i in range(count):
                fp.write(item + ("," if i+1 < count else ""))
            fp.write('],"file":"film.title-01.mkv","sha256":"' + "a"*64 + '"}]}')
        result = json.loads(subprocess.check_output([sys.executable, __file__, "history", tmp]))
        with (folder/"out").open() as fp:
            actual = sum(line.count('"kind": "damage"') for line in fp)
        if actual != count:
            raise AssertionError((actual, count))
        print("history MiB, RSS MiB, merge s, write s, scratch MiB", size, *result, flush=True)
        return result[0]


if __name__ == "__main__":
    if sys.argv[1:2] == ["history"]:
        measure_history(Path(sys.argv[2]))
    elif len(sys.argv) > 1:
        measure(Path(sys.argv[1]), bool(int(sys.argv[2])))
    else:
        print("MiB report ranges RSS_MiB seconds evidence_MiB")
        for enabled in (False, True):
            samples = [check(size, enabled) for size in (0, 32, 128, 512)]
            if samples[-1] - samples[1] >= 32:
                raise SystemExit("Fragmented damage exceeded the 32 MiB growth budget")
        if check_history(512) - check_history(32) >= 32:
            raise SystemExit("Report inheritance exceeded the 32 MiB growth budget")
