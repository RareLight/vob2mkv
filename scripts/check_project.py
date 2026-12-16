"""Validate the launchers, tool capabilities and local documentation."""
from pathlib import Path
import os
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def output(*command, cwd=ROOT):
    return subprocess.check_output(command, cwd=cwd, text=True)


def require(condition, message):
    if not condition:
        raise SystemExit(message)


print(sys.version)
for tool in ("ffmpeg", "ffprobe"):
    print(output(tool, "-version").splitlines()[0])
for flag, required in {
        "-encoders": ("mpeg2video", "ac3", "mp2", "pcm_dvd", "flac", "ffv1"),
        "-filters": ("freezeframes", "aresample", "testsrc2", "sine"),
        "-muxers": ("vob", "matroska", "tee", "framecrc"),
        "-bsfs": ("setts",),
}.items():
    available = output("ffmpeg", "-hide_banner", flag).split()
    for feature in required:
        require(feature in available, f"Required {flag} feature missing: {feature}")

docs = [*ROOT.glob("*.md"), *(ROOT/"docs").glob("*.md"), *(ROOT/".github").rglob("*.md")]
for path in docs:
    for url in re.findall(r"\]\(([^)]+)\)", path.read_text()):
        if "://" in url:
            continue
        name, _, anchor = url.partition("#")
        target = path.parent/name if name else path
        require(target.exists(), f"{path}: missing {url}")
        if anchor:
            headings = re.findall("^#+ (.+)$", target.read_text(), re.M)
            ids = {re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in headings}
            require(anchor in ids, f"{path}: missing anchor {url}")

with tempfile.TemporaryDirectory(prefix="other directory ") as folder:
    os.environ["PATH"] = str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]
    help_text = output(ROOT/"vob2mkv", "--help", cwd=folder)
    other = output(sys.executable, ROOT/"vob2mkv.py", "--help", cwd=folder)
    require(help_text.replace("vob2mkv ", "vob2mkv.py ").split() == other.split(),
            "Launcher help differs")
    usage = (ROOT/"docs/usage.md").read_text()
    flags = set(re.findall(r"--[a-z-]+", help_text))
    table = set(re.findall(r"^\| `(--[a-z-]+)`", usage, re.M))
    require(flags == table, f"Option table differs: {flags ^ table}")
    for tool in ("program", "rebuild", "playback", "conceal"):
        text = output(sys.executable, "-m", "dvd_remux."+tool, "--help")
        doc = "recovery" if tool in ("program", "rebuild") else "playback"
        for option in set(re.findall(r"--[a-z-]+", text)) - {"--help"}:
            require(option in (ROOT/f"docs/{doc}.md").read_text(), f"Undocumented {option}")
    path = Path(folder)
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=duration=1",
                    "-c:v", "mpeg2video", "-f", "vob", path/"test.VOB"], check=True)
    for args in (["--dry-run"], ["--chapters", "--report"], ["output.sha256"],
                 [".", "second.mkv"]):
        output(ROOT/"vob2mkv", *args, cwd=path)
    (path/"test.VOB").write_bytes(b"changed")
    require(subprocess.run([ROOT/"vob2mkv", "output.sha256"], cwd=path,
                           capture_output=True).returncode == 1, "Failed to detect modified media")
print("Project checks passed")
