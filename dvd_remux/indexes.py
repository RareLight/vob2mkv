"""Read-only DVD title-set audit and confirmed, byte-for-byte organization."""
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import shutil
import tempfile

from .analysis import RecoveryError
from .discovery import Collection, digest, natural

from .dvd_reader import SECTOR, DSI, Map, u32, navigation, read_maps
from .managers import place_titles, plan_managers


@dataclass
class Audit:
    status: str
    issues: list
    plan: dict
    matches: list
    index_repairs: int = 0
    managers: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    organization: dict = field(default_factory=dict)
    title_placement: list = field(default_factory=list)

    def report(self):
        return {"status": self.status, "issues": self.issues, "matches": self.matches,
                "managers": self.managers, "organization": self.organization,
                "warnings": self.warnings, "title_placement": self.title_placement}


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


@dataclass(frozen=True)
class Evidence:
    files: frozenset
    digests: dict
    invalid: dict
    copies: dict
    tables: dict
    maps: tuple
    vobs: tuple
    managers: dict
    problems: tuple
    changes: tuple
    coverage: dict


def collect_evidence(root, fileset=None):
    indexes = defaultdict(list)
    files = []
    managers = defaultdict(dict)
    inventory = set()
    identities = Collection(root).files if fileset is None else fileset
    for path in sorted(identities, key=lambda p: tuple(natural(Path(n)) for n in p.relative_to(root).parts)):
        rel = path.relative_to(root)
        suffix = path.suffix.lower()
        if suffix not in (".ifo", ".bup", ".vob"):
            continue
        inventory.add(rel)
        if rel.name.upper() in ("VIDEO_TS.IFO", "VIDEO_TS.BUP", "VIDEO_TS.VOB"):
            ext = rel.suffix[1:].upper()
            if ext in managers[rel.parent]:
                raise RecoveryError(f"Duplicate manager {ext} files in {rel.parent}")
            managers[rel.parent][ext] = rel
            continue
        if suffix in (".ifo", ".bup"):
            indexes[rel.parent / rel.stem.upper()].append(rel)
        elif suffix == ".vob":
            files.append(rel)
    coverage = dict(source_files=len(inventory), covered_files=0, verified=False,
                    manager_files=sum(len(group) for group in managers.values()))

    problems, maps = [], []
    invalid, digests = {}, {}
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
                invalid[rel] = str(exc)
                changes.append(f"Invalid {rel} ({exc})")
                continue
            digests[rel] = sha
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
    return Evidence(frozenset(inventory), digests, invalid, copies, tables,
                    tuple(maps), tuple(files), managers, tuple(problems), tuple(changes), coverage)


def audit(root, fileset=None, include_menus=False):
    """Audit all DVD files. The legacy menu argument no longer limits copies."""
    evidence = collect_evidence(root, fileset)
    inventory, files, managers = evidence.files, evidence.vobs, evidence.managers
    copies, tables, maps = evidence.copies, evidence.tables, evidence.maps
    problems, changes = list(evidence.problems), list(evidence.changes)
    coverage, plan, findings = evidence.coverage.copy(), {}, []
    if not maps:
        records, warnings, _ = plan_managers(root, managers, {}, changes, problems)
        status = "unresolved" if problems else "unavailable"
        if not copies and not evidence.invalid:
            problems.append("No title-set IFO or BUP files")
        return Audit(status,
                     problems + changes, {}, [], managers=records, warnings=warnings,
                     organization=coverage)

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
    proposed = {}
    uncertain = []
    for sha, pair in copies.items():
        source = next((p for p in pair if p.suffix.lower() == ".ifo"), pair[0])
        proposed[sha] = set_prefix(source, pair, assigned[tables[sha][-1]], title_starts, uncertain)
    profiles, resolved, placement = place_titles(
        root, managers, copies, tables, assigned, proposed, problems)
    if not resolved:
        problems.extend(uncertain)
    prefixes = {}
    index_repairs = 0
    for sha, pair in copies.items():
        title = next(m for m in tables[sha] if not m.menu)
        source = next((p for p in pair if p.suffix.lower() == ".ifo"), pair[0])
        prefix = resolved.get(sha, proposed[sha])
        if prefix in prefixes.values():
            problems.append(f"{prefix}: multiple sets have the same destination")
        prefixes[title.prefix] = prefix
        print(f"Index {source} -> {prefix}_0.IFO and matching .BUP")
        for ext in ("IFO", "BUP"):
            target = Path(f"{prefix}_0.{ext}")
            original = next((p for p in pair if p.suffix.upper() == target.suffix), source)
            plan[target] = (original, sha)
            if original.suffix.upper() != target.suffix:
                index_repairs += 1
                changes.append(f"Rebuild {target} from {source}")
            elif original != target:
                changes.append(f"{original} -> {target}")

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
    records, warnings, repairs = plan_managers(
        root, managers, plan, changes, problems, profiles, exact=not inferred)
    index_repairs += repairs
    coverage["missing_manager_folders"] = sorted(
        {prefix.parent for prefix in prefixes.values()} -
        {r["destination"] for r in records if "destination" in r and r.get("title_sets")})
    if problems:
        return Audit("unresolved", problems + changes, {}, findings,
                     managers=records, warnings=warnings, organization=coverage, title_placement=placement)

    # Keep the displaced bytes of a damaged index outside DVD discovery.
    # A replacement may be useful for playback but is not the original.
    for rel in sorted(inventory - {source for source, _ in plan.values()}):
        if rel.suffix.lower() not in (".ifo", ".bup"):
            raise RecoveryError(f"Unaccounted DVD file: {rel}")
        target = Path(".originals") / rel
        plan[target] = rel, digest(root/rel, False)
        changes.append(f"Preserve damaged {rel} as {target}")
    update_coverage(coverage, plan)
    evidence = [f"{rel}: inferred index match, {len(gaps)} missing NAV blocks"
                for rel, gaps in inferred.items()]
    status = "misplaced" if changes else ("inferred" if inferred else "passed")
    return Audit(status, changes + evidence, plan, findings, index_repairs, records, warnings, coverage, placement)


def update_coverage(coverage, plan):
    coverage.update(covered_files=len({p for p, _ in plan.values()}), planned_files=len(plan),
                    files=[dict(source=p, target=dest, sha256=sha.hex())
                           for dest, (p, sha) in plan.items()])


def offer_shared(audit, dry_run):
    """Change only the proposed copies. The normal confirmation still applies."""
    for record in audit.managers:
        homes = record.get("shared_candidates")
        if not homes:
            continue
        parent = record["folder"]
        location = "the input folder" if parent == Path(".") else str(parent)
        print(f"Shared manager in {location} matches {', '.join(map(str, homes))}. "
              "Original ownership is unknown. Copies would be inferred reconstructions.")
        if dry_run:
            return
        try:
            answer = input("Copy shared VIDEO_TS files into each listed disc folder? (Y)es / (N)o [N] ")
        except EOFError:
            answer = ""
        if answer.strip().lower() not in ("y", "yes"):
            audit.warnings.append(f"{parent}: VIDEO_TS files unassigned, preserving their original location")
            return
        record.pop("destination")
        record.update(status="shared", inferred_destinations=homes)
        for source in record["files"]:
            name = source.name.upper()
            original = audit.plan.pop(parent/name)
            for home in homes:
                audit.plan[home/name] = original
        audit.status = "misplaced"
        audit.issues.append(f"Inferred reconstruction from {location} into {len(homes)} disc folders")
        audit.organization["missing_manager_folders"] = []
        update_coverage(audit.organization, audit.plan)


def organize(root, plan, original=None):
    if not plan:
        raise RecoveryError("Only complete, unambiguous title sets can be organized")
    dest = root / "organized"
    if os.path.lexists(dest):
        print(f"{dest} already exists. No files copied.")
        return None
    print(f"Copy {len(plan)} files to {dest}, including all surviving DVD manager files. "
          "Originals stay unchanged.")
    try:
        confirmed = input("Reorganize files? (Y)es / (N)o [N] ").strip().lower() in ("y", "yes")
    except EOFError:
        confirmed = False
    if not confirmed:
        print("Cancelled. No files copied.")
        return
    if original:
        original.check()
        if {root/source for source, _ in plan.values()} != set(original.files):
            raise RecoveryError("Organization would omit source DVD files")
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
        if original:
            original.check()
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
