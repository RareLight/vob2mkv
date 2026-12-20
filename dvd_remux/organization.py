"""Select, validate and publish one complete, explicitly approved copy set."""
from dataclasses import dataclass, replace
import os
from pathlib import Path
import shutil
import sys
import tempfile

from .analysis import RecoveryError
from .discovery import Collection, digest, file_identity


@dataclass(frozen=True)
class CopyAction:
    source: Path
    target: Path
    digest: bytes
    role: str


@dataclass(frozen=True)
class CopyPlan:
    actions: tuple
    shared: frozenset


def actions_for(audit, shared):
    offers = {r["folder"]: r["shared_candidates"] for r in audit.managers
              if r.get("shared_candidates")}
    if not shared <= offers.keys() or not audit.plan:
        raise RecoveryError("Unapproved or incomplete organization")
    for target, (source, sha) in audit.plan.items():
        if target.parent in shared and target.stem == "VIDEO_TS":
            for home in offers[target.parent]:
                yield CopyAction(source, home/target.name, sha, "shared")
        else:
            role = ("preserved" if target.parts[0] == ".originals" else
                    "rebuilt" if source.suffix.upper() != target.suffix.upper() else "copy")
            yield CopyAction(source, target, sha, role)


def validate_paths(actions):
    targets = set()
    for action in actions:
        for path in (action.source, action.target):
            if path.is_absolute() or not path.parts or ".." in path.parts:
                raise RecoveryError(f"Unsafe DVD path: {path}")
        if action.target in targets or len(action.digest) != 32:
            raise RecoveryError(f"Invalid copy target: {action.target}")
        targets.add(action.target)
    for target in targets:
        if targets.intersection(target.parents):
            raise RecoveryError(f"Conflicting file and directory: {target}")


def validate_plan(audit, plan):
    validate_paths(plan.actions)
    sources = {a.source for a in plan.actions}
    if (len(sources) != audit.organization["source_files"] or
            plan.actions != tuple(actions_for(audit, plan.shared))):
        raise RecoveryError("Organization differs from the approved DVD assignments")


def build_plan(audit, shared=frozenset()):
    plan = CopyPlan(tuple(actions_for(audit, shared)), shared)
    validate_plan(audit, plan)
    return plan


def selected_audit(audit, plan, declined=()):
    """Derive the existing public view without modifying the evidence."""
    validate_plan(audit, plan)
    records = [dict(record) for record in audit.managers]
    issues, warnings = list(audit.issues), list(audit.warnings)
    coverage = dict(audit.organization)
    missing = set(coverage.get("missing_manager_folders", ()))
    for record in records:
        parent = record["folder"]
        if parent in declined:
            warnings.append(f"{parent}: VIDEO_TS files unassigned, preserving their original location")
        if parent in plan.shared:
            homes = record["shared_candidates"]
            record.pop("destination", None)
            record.update(status="shared", inferred_destinations=homes)
            location = "the input folder" if parent == Path(".") else str(parent)
            issues.append(f"Inferred reconstruction from {location} into {len(homes)} disc folders")
            missing.difference_update(homes)
    copies = {a.target: (a.source, a.digest) for a in plan.actions}
    coverage["missing_manager_folders"] = sorted(missing)
    update_coverage(coverage, copies)
    for item, action in zip(coverage["files"], plan.actions):
        item["role"] = action.role
    return replace(audit, plan=copies, managers=records, organization=coverage,
                   status="misplaced" if plan.shared else audit.status,
                   issues=issues, warnings=warnings)


def update_coverage(coverage, plan):
    coverage.update(covered_files=len({p for p, _ in plan.values()}), planned_files=len(plan),
                    files=[dict(source=p, target=dest, sha256=sha.hex())
                           for dest, (p, sha) in plan.items()])


def rollback(dest, files, directories):
    """Never move a whole published subtree back into temporary storage."""
    incomplete = False
    for path, identity in files.items():
        try:
            if file_identity(path) == identity:
                path.unlink()
            else:
                incomplete = True
        except FileNotFoundError:
            pass
        except OSError:
            incomplete = True
    for folder, identity in reversed(directories.items()):
        try:
            if os.path.samestat(folder.lstat(), identity):
                folder.rmdir()  # Only empty directories we created.
            else:
                incomplete = True
        except FileNotFoundError:
            pass
        except OSError:
            incomplete = True
    if incomplete:
        print(f"Warning: cleanup incomplete. Inspect remaining files in {dest}", file=sys.stderr)


def copy_size(root, plan):
    return sum((root / source).stat().st_size for source, _ in plan.values())


def publish(root, plan, original):
    dest = root / "organized"
    original.check()
    if {root/source for source, _ in plan.values()} != set(original.files):
        raise RecoveryError("Organization would omit source DVD files")
    from .remux import preflight
    preflight([(dest, [])], False, {dest: copy_size(root, plan)})
    with tempfile.TemporaryDirectory(dir=root, prefix=".dvd-copy-") as tmp:
        for name, (rel, expected) in plan.items():
            target = Path(tmp) / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / rel, target)
            if digest(target, False) != expected:
                raise RecoveryError(f"{rel}: SHA-256 mismatch during copy")
        original.check()
        # Reserve each directory and link each verified file without replacing
        # anything another writer created after the initial preflight.
        directories, published = {}, {}
        try:
            for name in plan:
                for parent in reversed(name.parents):
                    folder = dest / parent
                    if folder not in directories:
                        folder.mkdir(mode=0o700 if folder == dest else 0o777)
                        directories[folder] = folder.lstat()
                    elif not os.path.samestat(folder.lstat(), directories[folder]):
                        raise RecoveryError(f"Organized directory changed: {folder}")
                staged, output = Path(tmp) / name, dest / name
                identity = file_identity(staged)
                os.link(staged, output)
                published[output] = identity
            actual = Collection(dest, include_preserved=True)
            if actual.files != published:
                raise RecoveryError("Unexpected files in organized collection")
            original.check()
        except BaseException:
            rollback(dest, published, directories)
            raise
    print(f"Created {dest} with {len(plan)} verified files")
    return dest
