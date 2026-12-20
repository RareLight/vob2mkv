"""Local input selection. Never infer titles from DVD navigation metadata."""
import hashlib
import os
import re
from collections import defaultdict
from pathlib import Path

from .analysis import RecoveryError

MENU = re.compile(r"(?:VIDEO_TS|VTS_\d{2}_0)\.VOB", re.I)
NUMBER = re.compile(r"^(.*?)(\d+)\s*$")


def natural(path):
    pieces = re.split(r"(\d+)", path.name.casefold())
    return tuple(int(s) if i % 2 else s for i, s in enumerate(pieces)), path.name


def digest(path, sample):
    sha = hashlib.sha256()
    with path.open("rb") as f:
        if sample:
            sha.update(f.read(65536))
            f.seek(max(0, path.stat().st_size - 65536))
            sha.update(f.read())
        else:
            for block in iter(lambda: f.read(1024 * 1024), b""):
                sha.update(block)
    return sha.digest()


def duplicates(paths):
    # Refine only collisions. DVD parts often share the same size.
    candidates = [paths]
    for key in (lambda p: p.stat().st_size, lambda p: digest(p, True),
                lambda p: digest(p, False)):
        refined = []
        for group in candidates:
            buckets = defaultdict(list)
            for p in group:
                buckets[key(p)].append(p)
            refined.extend(g for g in buckets.values() if len(g) > 1)
        candidates = refined
    return candidates


def collection_files(root):
    """Visit each folder's files before descending into naturally sorted children."""
    def unreadable(error):
        raise error

    for parent, dirs, names in os.walk(root, onerror=unreadable):
        dirs[:] = sorted((d for d in dirs if not d.startswith(".") and d.casefold() != "organized"),
                         key=lambda name: natural(Path(name)))
        for path in sorted((Path(parent) / name for name in names), key=natural):
            if not path.name.startswith(".") and not path.is_symlink() and path.is_file():
                yield path


def file_identity(path):
    st = path.lstat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def snapshot(paths):
    return {p: file_identity(p) for p in paths}


class Collection:
    """Freeze membership as well as file identities across audit and publication."""

    def __init__(self, root, include_preserved=False):
        self.root = root
        self.include_preserved = include_preserved
        self.files = self.scan()

    def scan(self):
        found = {}
        folders = [self.root]
        preserved = self.root / ".originals"
        if self.include_preserved and preserved.is_dir() and not preserved.is_symlink():
            folders.append(preserved)
        for folder in folders:
            for p in collection_files(folder):
                if p.suffix.lower() in (".vob", ".ifo", ".bup"):
                    found[p] = file_identity(p)
        return found

    def check(self):
        if self.files != self.scan():
            raise RecoveryError(f"Input changed during conversion in {self.root}")


def discover(root: Path, menus, notes, planned=None, files=None):
    root = root.absolute()
    paths = []
    numbers = defaultdict(list)
    planned = planned or {}
    candidates = collection_files(root) if files is None else files
    if planned:
        # Same parent-first order as collection_files, without writing copies.
        def order(path):
            target = planned[path].relative_to(root)
            return tuple(natural(Path(s)) for s in target.parent.parts), natural(target)
        candidates = sorted(planned, key=order)
    for path in candidates:
        rel = planned.get(path, path).relative_to(root)
        if rel.suffix.lower() != ".vob":
            continue
        if not menus and MENU.fullmatch(rel.name):
            print(f"Excluded menu {rel} (--include-menus to keep)")
            continue
        if any(c in str(path) for c in "|\r\n"):
            raise RecoveryError(f"Unsupported concat delimiter in {str(path)!r}")
        paths.append(path)
        match = NUMBER.match(rel.stem)
        if match:
            numbers[rel.parent, match[1].casefold()].append((int(match[2]), rel))
    if not paths:
        raise RecoveryError(f"No usable VOB files in {root}")
    for series in numbers.values():
        for (a, left), (b, right) in zip(series, series[1:]):
            if b != a + 1:
                issue = "Repeated number" if a == b else "Numbering gap"
                notes.append(f"{issue} between {left} and {right}")
    for group in duplicates(paths):
        notes.append("Identical files retained: " + ", ".join(str(p.relative_to(root)) for p in group))
    return paths
