"""Portable SHA-256 manifests. Paths are relative to the manifest."""
import os
from pathlib import Path
import re

from .analysis import RecoveryError
from .discovery import digest
from .summary import heading


def write_manifest(staged, destination, sources, products, required=()):
    entries = dict(sources)
    for actual, published in products:
        entries[published] = digest(actual, False).hex()
    if set(required).difference(entries):
        raise RecoveryError("Incomplete manifest coverage")
    with staged.open("x", encoding="utf8") as out:
        for path, sha in entries.items():
            rel = os.path.relpath(path.resolve(), destination.parent.resolve())
            if any(c in rel for c in "\r\n\\"):
                raise RecoveryError(f"Unsupported manifest filename: {rel!r}")
            out.write(f"{sha}  {rel}\n")


def report_digest(manifest, src, sha, report):
    """Look up two known names only. Never open paths supplied by the manifest."""
    name = str(src.relative_to(manifest.parent))
    entries = {name: [], report.name: []}
    with manifest.open(encoding="utf8") as fp:
        for line in fp:
            match = re.fullmatch(r"([a-fA-F0-9]{64}) [ *](.+)", line.rstrip("\r\n"))
            if not match or Path(match[2]).is_absolute():
                raise ValueError(f"invalid manifest: {manifest.name}")
            if match[2] in entries:
                entries[match[2]].append(match[1].lower())
    if not entries[name]:
        return None
    if entries[name] != [sha] or len(entries[report.name]) > 1:
        raise ValueError(f"conflicting manifest: {manifest.name}")
    return next(iter(entries[report.name]), "")


def check_manifest(path):
    failed = []
    count = 0
    with path.open(encoding="utf8") as src:
        for line in src:
            match = re.fullmatch(r"([a-fA-F0-9]{64}) [ *](.+)", line.rstrip("\r\n"))
            if not match or Path(match[2]).is_absolute():
                raise RecoveryError("Invalid relative SHA-256 manifest")
            file = path.parent / match[2]
            count += 1
            if (file.is_symlink() or not file.is_file()
                    or digest(file, False).hex() != match[1].lower()):
                failed.append(match[2])
    if not count or failed:
        raise RecoveryError(f"Manifest verification failed ({len(failed)} of {count} entries failed): "
                            + (", ".join(failed) or "empty manifest"))
    heading(f"SHA-256 verified for {count} files. No changes made.")
