"""Read-only DVD title-set audit and confirmed, byte-for-byte organization."""
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import shutil
import struct
import tempfile

from .analysis import RecoveryError
from .discovery import collection_files, digest

SECTOR = 2048
PCI = b"\0\0\1\xbf\x03\xd4\0"
DSI = b"\0\0\1\xbf\x03\xfa\1"


@dataclass(frozen=True)
class Map:
    prefix: Path
    menu: bool
    end: int
    addresses: tuple


def u32(data, offset):
    return struct.unpack_from(">I", data, offset)[0]


def read_maps(path, prefix):
    # DVDVIDEO-VTS, VTSM/VTS_C_ADT and VTSM/VTS_VOBU_ADMAP.
    if path.stat().st_size > 32 * 1024**2:
        raise ValueError("oversized IFO")
    data = path.read_bytes()
    if not data.startswith(b"DVDVIDEO-VTS") or len(data) < SECTOR:
        raise ValueError("bad VTS header")
    maps = []
    for offset, menu in [(0xD8, True), (0xE0, False)]:
        cells = u32(data, offset) * SECTOR
        table = u32(data, offset + 4) * SECTOR
        if menu and not cells and not table:
            continue
        if not cells or not table or max(cells, table) + 8 > len(data):
            raise ValueError("missing or out-of-range index table")
        stop = cells + u32(data, cells + 4) + 1
        size = u32(data, table) + 1
        if (stop > len(data) or stop < cells + 20 or (stop - cells - 8) % 12 or
                table + size > len(data) or size < 8 or size % 4):
            raise ValueError("invalid index length")
        end = 1 + max(u32(data, pos) for pos in range(cells + 16, stop, 12))
        addresses = struct.unpack_from(f">{size // 4 - 1}I", data, table + 4)
        if (addresses[0] or addresses[-1] >= end or
                any(a >= b for a, b in zip(addresses, addresses[1:]))):
            raise ValueError("inconsistent navigation addresses")
        maps.append(Map(prefix, menu, end, addresses))
    return maps, hashlib.sha256(data).digest()


def navigation(path):
    # A real NAV sector carries the same absolute block number in PCI and DSI.
    # Subtract its local sector number to identify the file's original start.
    sha = hashlib.sha256()
    offset = 0
    blocks = []
    with path.open("rb") as f:
        for data in iter(lambda: f.read(1024**2), b""):
            sha.update(data)
            pos = data.find(PCI)
            while pos >= 0:
                sector = pos - 0x26
                if (sector >= 0 and sector % SECTOR == 0 and sector + SECTOR <= len(data)
                        and data[sector:sector+4] == b"\0\0\1\xba"
                        and data[sector+1024:sector+1031] == DSI):
                    lbn = u32(data, sector + 0x2D)
                    if lbn == u32(data, sector + 0x40B):
                        blocks.append(((offset + sector) // SECTOR, lbn))
                pos = data.find(PCI, pos + 1)
            offset += len(data)
    if offset % SECTOR or len(blocks) < 3:
        raise ValueError("partial sector or too few NAV blocks")
    start = blocks[0][1] - blocks[0][0]
    if start < 0 or any(lbn - local != start for local, lbn in blocks):
        raise ValueError("inconsistent block numbers")
    return start, start + offset // SECTOR, tuple(b for _, b in blocks), sha.digest()


@dataclass
class Audit:
    status: str
    issues: list
    plan: dict
    matches: list
    index_repairs: int = 0

    def report(self):
        return {"status": self.status, "issues": self.issues, "matches": self.matches}


def set_prefix(source, pair, parts, title_starts, problems):
    """Choose a proposed folder only after checking all title NAV matches."""
    homes = {p.parent for p in pair}
    folders = {rel.parent for _, _, rel, _, _ in parts}
    starts = {rel.parent for start, _, rel, _, _ in parts if start == 0}
    # Keep intact VOB sets together. For scattered parts, prefer a colocated
    # index pair. A split pair needs corroboration from the start of the title.
    if len(folders) == 1 and title_starts[next(iter(folders))] == 1:
        home = next(iter(folders))
    elif len(homes) == 1:
        home = source.parent
    elif len(starts) == 1 and starts <= homes:
        home = next(iter(starts))
    else:
        problems.append(f"{source}: ambiguous title folder")
        home = source.parent
    numbers = {m[1] for p in pair if (m := re.match(r"VTS_(\d{2})_", p.name, re.I))}
    if len(numbers) > 1:
        problems.append(f"{source}: conflicting title set numbers")
    return home / ("VTS_" + min(numbers, default="01"))


def audit(root, fileset=None, include_menus=False):
    indexes = defaultdict(list)
    files = []
    managers = []
    for path in collection_files(root) if fileset is None else fileset:
        if path.name.upper() in ("VIDEO_TS.IFO", "VIDEO_TS.BUP", "VIDEO_TS.VOB"):
            if include_menus and path.suffix.lower() == ".vob":
                managers.append(path)
            continue
        rel = path.relative_to(root)
        suffix = path.suffix.lower()
        if suffix in (".ifo", ".bup"):
            indexes[rel.parent / rel.stem.upper()].append(rel)
        elif suffix == ".vob":
            files.append(rel)
    if not indexes:
        return Audit("unavailable", ["No title-set IFO or BUP files"], {}, [])

    problems, plan, maps, findings = [], {}, [], []
    changes = []
    # An IFO and its BUP may be in different folders. Keep the map keyed
    # by its source until NAV matches establish a destination for the set.
    copies = defaultdict(list)
    tables = {}
    conflicts = []
    for stem, pair in indexes.items():
        valid = set()
        for rel in sorted(pair, key=lambda p: p.suffix.lower() != ".ifo"):
            try:
                entries, sha = read_maps(root / rel, rel)
            except ValueError as exc:
                changes.append(f"Invalid {rel} ({exc})")
                continue
            valid.add(sha)
            copies[sha].append(rel)
            tables.setdefault(sha, entries)
        if not valid:
            problems.append(f"{stem}: missing usable index")
        elif len(valid) > 1:
            conflicts.append((stem, valid))
    for sha, pair in copies.items():
        if len({p.suffix.lower() for p in pair}) != len(pair):
            problems.append(f"{pair[0]}: duplicate indexes")
        maps.extend(tables[sha])
    for stem, valid in conflicts:
        if any(len(copies[sha]) != 2 for sha in valid):
            problems.append(f"{stem}: conflicting indexes without matching backups")
    if not maps:
        return Audit("unresolved", problems + changes, {}, [])

    assigned = defaultdict(list)
    inferred = {}
    for rel in files:
        print(f"Checking {rel}", flush=True)
        try:
            start, end, blocks, sha = navigation(root / rel)
        except ValueError as exc:
            problems.append(f"{rel}: {exc}")
            continue
        matches = []
        partial = []
        candidates = []
        for m in maps:
            if end > m.end:
                continue
            lo, hi = bisect_left(m.addresses, start), bisect_left(m.addresses, end)
            expected_blocks = m.addresses[lo:hi]
            if expected_blocks == blocks:
                matches.append(m)
            else:
                common = len(set(expected_blocks).intersection(blocks))
                if common > max(len(blocks), len(expected_blocks)) / 2:
                    partial.append(f"{m.prefix} {common}/{len(expected_blocks)} expected NAV blocks")
                if (len(expected_blocks) >= 32 and common == len(blocks)
                        and common * 100 >= 98 * len(expected_blocks)):
                    candidates.append((m, sorted(set(expected_blocks).difference(blocks))))
        if not matches and len(candidates) == len(partial) == 1:
            match, missing = candidates[0]
            matches.append(match)
            inferred[rel] = missing
            print(f"Inferred {rel} from {match.prefix}: {len(blocks)}/{len(blocks)+len(missing)} "
                  f"NAV blocks, {len(missing)} missing, no conflicting blocks")
        if len(matches) != 1:
            problems.append(f"{rel}: {len(matches)} exact index matches, not assigned")
            if not matches and partial:
                problems.append(f"{rel}: partial match only: " + ", ".join(partial))
        else:
            assigned[matches[0]].append((start, end, rel, sha, len(blocks)))

    # If multiple discs' first VOBs are together, that folder alone cannot
    # establish where the sets belong. Use the separate index homes instead.
    title_starts = Counter(rel.parent for m, parts in assigned.items() if not m.menu
                           for start, _, rel, _, _ in parts if start == 0)
    prefixes = {}
    index_repairs = 0
    for sha, pair in copies.items():
        title = next(m for m in tables[sha] if not m.menu)
        source = next((p for p in pair if p.suffix.lower() == ".ifo"), pair[0])
        prefix = set_prefix(source, pair, assigned[title], title_starts, problems)
        if prefix in prefixes.values():
            problems.append(f"{prefix}: multiple sets have the same destination")
        prefixes[title.prefix] = prefix
        print(f"Index {source} -> {prefix}_0.IFO and matching .BUP")
        for ext in ("IFO", "BUP"):
            target = Path(f"{prefix}_0.{ext}")
            plan[target] = (source, sha)
            if target not in pair:
                index_repairs += 1
                changes.append(f"Rebuild {target} from {source}")

    for m in maps:
        prefix = prefixes[m.prefix]
        label = f"{prefix} {'menu' if m.menu else 'title'}"
        expected = 0
        contiguous = True
        parts = sorted(assigned[m])
        if len(parts) > (1 if m.menu else 9):
            problems.append(f"{label}: too many parts")
        for i, (start, end, rel, sha, count) in enumerate(parts, 1):
            finding = {"file": rel, "set": label, "first_sector": start,
                       "last_sector": end - 1, "nav_blocks": count, "sha256": sha.hex()}
            finding.update(match="inferred" if rel in inferred else "exact",
                           missing_nav=inferred.get(rel, []), index=m.prefix)
            findings.append(finding)
            if start != expected:
                issue = "gap" if start > expected else "overlap"
                problems.append(f"{label}: {issue} at sector {expected}, next starts at {start}")
                contiguous = False
            if not contiguous:
                print(f"  {rel} matches {label} sectors {start}–{end-1} ({count} NAV blocks)")
                expected = max(expected, end)
                continue
            target = Path(f"{prefix}_{0 if m.menu else i}.VOB")
            finding["target"] = target
            if rel != target:
                changes.append(f"{rel} -> {target}")
            print(f"  {rel} -> {target} ({count} NAV blocks matched)")
            plan[target] = (rel, sha)
            expected = end
        if expected != m.end:
            problems.append(f"{label}: gap from sector {expected} to {m.end - 1}")
    # Manager VOBs have no title-set map. Preserve only a unique, known
    # disc home. Never guess where to move a manager from a scattered set.
    if changes and not problems:
        seen = set()
        for path in managers:
            rel = path.relative_to(root)
            if rel.parent in seen:
                raise RecoveryError(f"Duplicate manager VOBs in {rel.parent}")
            seen.add(rel.parent)
            homes = {dst.parent for dst, (src, _) in plan.items() if src.parent == rel.parent}
            if homes != {rel.parent} or rel in plan:
                raise RecoveryError(f"Cannot place requested manager {rel} unambiguously")
            plan[rel] = (rel, digest(path, False))
    if problems:
        return Audit("unresolved", problems + changes, {}, findings)
    evidence = [f"{rel}: inferred index match, {len(gaps)} missing NAV blocks"
                for rel, gaps in inferred.items()]
    status = "misplaced" if changes else ("inferred" if inferred else "passed")
    return Audit(status, changes + evidence, plan, findings, index_repairs)


def organize(root, plan):
    if not plan:
        raise RecoveryError("Only complete, unambiguous title sets can be organized")
    dest = root / "organized"
    if os.path.lexists(dest):
        print(f"{dest} already exists. No files copied.")
        return None
    manager = any(p.name.upper() == "VIDEO_TS.VOB" for p in plan)
    print(f"Copy {len(plan)} files to {dest}. Originals stay unchanged. "
          + ("Requested manager VOBs included." if manager else "VIDEO_TS manager files are excluded."))
    try:
        confirmed = input("Reorganize files? (Y)es / (N)o [N] ").strip().lower() in ("y", "yes")
    except EOFError:
        confirmed = False
    if not confirmed:
        print("Cancelled. No files copied.")
        return
    from .remux import preflight
    size = sum((root / source).stat().st_size for source, _ in plan.values())
    preflight([(dest, [])], False, {dest: size})
    with tempfile.TemporaryDirectory(dir=root, prefix=".dvd-copy-") as tmp:
        for name, (rel, expected) in plan.items():
            target = Path(tmp) / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / rel, target)
            if digest(target, False) != expected:
                raise RecoveryError(f"{rel}: SHA-256 mismatch during copy")
        # Reserve a new directory exclusively and roll back interrupted publication.
        dest.mkdir(mode=0o700)
        published = []
        try:
            for path in Path(tmp).iterdir():
                output = dest / path.name
                path.rename(output)
                published.append((output, path))
        except BaseException:
            for output, path in reversed(published):
                output.rename(path)
            dest.rmdir()
            raise
    print(f"Created {dest} with {len(plan)} verified files")
    return dest
