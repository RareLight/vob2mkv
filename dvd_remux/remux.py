"""Stream-copy remuxing and no-clobber publication."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from contextlib import contextmanager, ExitStack

from .analysis import RecoveryError, layout_difference, media
from .clocks import clock_filters
from .findings import Finding
from .authored import markers, common_languages, palette


def destination(name, origin):
    # Preserve an explicit directory, including "./" for the working directory.
    return (origin / name if not os.path.dirname(name) else Path(name)).absolute()


def jobs_for(titles, output, split, recover, notes, beside_sources=False):
    if not split:
        for i, title in enumerate(titles[1:], 2):
            reason = layout_difference(titles[0].info, title.info)
            if reason:
                message = f"Incompatible title layouts for titles 1 and {i}: {reason}."
                if not recover:
                    raise RecoveryError(message + " Use --split-titles to preserve tracks.")
                notes.append(Finding("layout_split", message + " Writing separate files.", stage="planning"))
                split = True
                break
    if not split and any(s["codec_name"] == "dvd_subtitle" for s in media(titles[0].info)) and not palette(titles):
        notes.append("No shared reliable DVD subtitle palette. Consider --split-titles")
    if split:
        jobs = []
        for i, title in enumerate(titles, 1):
            parent = title.folder if beside_sources else output.parent
            jobs.append((parent / f"{output.stem}.title-{i:02}.mkv", [title]))
        return jobs
    return [(output, titles)]


def preflight(jobs, dry, estimates=None, scratch=()):
    """Group concurrent staged outputs and temporary data by filesystem."""
    volumes = {}
    estimates = estimates or {}

    def include(parent, size):
        if dry:
            while not parent.exists() and parent != parent.parent:
                parent = parent.parent
        device = parent.stat().st_dev
        directory, total = volumes.get(device, (parent, 0))
        volumes[device] = directory, total + size

    for parent, size in scratch:
        include(parent, size)
    for output, titles in jobs:
        size = estimates.get(output, 0)
        if titles:
            size = sum(p.stat().st_size for t in titles for p in t.paths)
        if size is None:
            print(f"Output size unknown for {output}. Check free space during conversion.")
        include(output.parent, size or 0)
        print(f"Destination: {output}")
        if os.path.lexists(output):
            if not dry:
                raise RecoveryError(f"Already exists: {output}")
            print("Destination already exists, conversion would stop")
    for parent, size in volumes.values():
        required = size + max(size // 50, 1024 * 1024)
        free = shutil.disk_usage(parent).free
        description = "Estimated space with reserve" if size else "Minimum reserve only"
        print(f"{description} on {parent}: {required:,} bytes, available: {free:,}")
        if free < required:
            raise RecoveryError(f"Insufficient space for estimated output and reserve on {parent}")


@contextmanager
def staging(jobs):
    """Keep final names invisible until all checks pass. link never replaces."""
    with ExitStack() as stack:
        folders = {}
        staged = []
        for output, _ in jobs:
            if output.parent not in folders:
                tmp = tempfile.TemporaryDirectory(prefix=".vob2mkv-", dir=output.parent)
                folders[output.parent] = Path(stack.enter_context(tmp))
            staged.append((folders[output.parent] / output.name, output))
        yield [path for path, _ in staged]
        published = []
        try:
            for path, output in staged:
                os.link(path, output)
                published.append((path, output))
        except BaseException:
            for path, output in published:
                if output.exists() and path.samefile(output):
                    output.unlink()
            raise


def playlist(titles):
    private = palette(titles)
    if private:
        for stream in titles[0].info["streams"]:
            yield f"stream\nexact_stream_id {int(stream['id'],0)}\n"
            if stream.get("codec_name") == "dvd_subtitle":
                yield f"stream_codec dvd_subtitle\nstream_extradata {private.hex()}\n"
    for title in titles:
        url = title.url.replace("'", r"'\''")
        yield f"file '{url}'\noption probesize 100M\noption analyzeduration 100M\n"
        if title.duration and title.duration > 0:
            yield f"duration {title.duration:.6f}\n"


def validate_chapters(titles):
    if any(not t.duration or t.duration < 0 for t in titles):
        raise RecoveryError("Cannot create chapters without title durations")


def chapters(titles):
    validate_chapters(titles)
    yield ";FFMETADATA1\n"
    for start, end, label in markers(titles):
        yield (f"[CHAPTER]\nTIMEBASE=1/1000000\nSTART={start}\nEND={end}\n"
               f"title={label}\n")


def archive_codec(stream):
    if stream["codec_name"] == "pcm_dvd":
        depth = int(stream.get("bits_per_raw_sample", 0))
        if depth not in (16,20,24):
            raise RecoveryError("Unknown DVD PCM precision")
        return "pcm_s16be" if depth == 16 else "pcm_s24be"
    return stream["codec_name"]


def validate_media_job(titles, add_chapters):
    """Check capabilities after inventory has established the clock plan."""
    if add_chapters:
        validate_chapters(titles)
    for stream in media(titles[0].info):
        if stream["codec_name"] == "pcm_dvd":
            archive_codec(stream)
            if any(t.clock_repairs for t in titles):
                raise RecoveryError("DVD PCM repacking cannot apply packet clock filters")


def remux(titles, output, add_chapters, notes):
    validate_media_job(titles, add_chapters)
    # Even recovery must preserve packet identity, including flagged packets.
    cmd = ["ffmpeg", "-hide_banner", "-v", "warning", "-nostdin", "-n",
           "-fflags", "+genpts", "-protocol_whitelist", "file,pipe,concat",
           "-f", "concat", "-safe", "0", "-i", "pipe:0"]
    if add_chapters:
        metadata = output.with_suffix(".ffmeta")
        metadata.write_text("".join(chapters(titles)), encoding="utf8")
        cmd += ["-f", "ffmetadata", "-i", str(metadata), "-map_chapters", "1"]
    for idx, code in common_languages(titles).items():
        cmd += [f"-metadata:s:{idx}", f"language={code}"]
    cmd += ["-map", "0", "-map", "-0:d?"]
    for i, stream in enumerate(media(titles[0].info)):
        if stream["codec_name"] != "pcm_dvd":
            cmd += [f"-c:{i}", "copy"]
        else:
            cmd += [f"-c:{i}", archive_codec(stream), f"-metadata:s:{i}",
                    f"DVD_CHANNEL_LAYOUT={stream.get('channel_layout', 'unknown')}"]
    cmd += [*clock_filters(titles), "-f", "matroska", str(output)]
    with tempfile.TemporaryFile() as log:
        result = subprocess.run(cmd, input="".join(playlist(titles)).encode(),
                                stderr=log, timeout=7200)
        size = log.tell()
        log.seek(max(0, size - 4096))
        warnings = log.read().decode(errors="replace").strip()
    if result.returncode:
        raise RecoveryError(f"FFmpeg failed on {output.name}: {warnings}")
    if warnings:
        notes.append(f"{output.name} FFmpeg warnings (last 4 KiB): {warnings}")
