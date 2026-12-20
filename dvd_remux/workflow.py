"""Plan preview and verified execution from one explicit media selection."""
from dataclasses import asdict, dataclass
from pathlib import Path
import shutil
import sys
import tempfile

from .analysis import RecoveryError, analyze, media
from .authored import attach
from .discovery import discover, digest
from .evidence import write_json
from .findings import decide
from .fixity import write_manifest
from .organization import copy_size
from .remux import jobs_for, preflight, remux, staging, validate_media_job
from .summary import console_messages
from .verification import inventory, verify


@dataclass(frozen=True)
class ArchiveJob:
    destination: Path
    titles: list
    hashes: list


@dataclass(frozen=True)
class ArchivePlan:
    paths: list
    excluded: list
    titles: list
    jobs: tuple
    destinations: list
    scratch_bytes: int

    @property
    def groups(self):
        return [(job.destination, job.titles) for job in self.jobs]


def warn(notes, strict):
    for msg in console_messages(notes):
        print(f"Warning: {msg}", file=sys.stderr)

    if strict:
        decide(notes, strict=True)


def write_report(path, args, audit_result, root, notes, paths=(), titles=(), results=(), excluded=()):
    report = {
        "options": vars(args), "inputs": paths, "source_folder": root,
        "index_audit": audit_result.report(), "excluded": excluded,
        "skipped": [p for p in paths if not any(p in t.paths for t in titles)],
        "titles": [{"files": t.paths, "sector_scan": t.sectors, "completeness": t.accounting,
                    "authored": t.authored, "reason": t.reason, "duration": t.duration,
                    "clock_repairs": [asdict(c) for c in t.clock_repairs],
                    "streams": media(t.info), "packets": t.packets} for t in titles],
        "outputs": results, "warnings": notes
    }
    with path.open("w", encoding="utf8") as fp:
        write_json(fp, report)
        fp.write("\n")


def projection(root, result):
    """Use the first natural target for each approved shared menu."""
    planned = {}
    for target, (source, _) in result.plan.items():
        if target.suffix == ".VOB":
            planned.setdefault(root / source, root / "organized" / target)
    return planned


def plan_archive(original, current, result, planned, args, beside_sources, notes):
    root = current.root
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            raise RecoveryError(f"Missing executable: {tool}")
    # Reconstructed copies of the same menu are archival duplicates.
    extra = {root/home/"VIDEO_TS.VOB" for r in result.managers
             for home in r.get("inferred_destinations", [])[1:]}
    paths = discover(root, args.include_menus, notes, planned,
                     (p for p in current.files if p not in extra))
    selected = set(paths)
    if current is not original:
        selected = {original.root / result.plan[p.relative_to(root)][0] for p in paths}
    excluded = [p for p in original.files if p.suffix.lower() == ".vob" and p not in selected]
    titles = analyze(paths, notes, args.recover, root, planned)
    attach(titles, root, result, planned, notes)
    repair = args.recover or args.repair_clocks
    output = args.output
    jobs = jobs_for(titles, output, args.split_titles, args.recover, notes,
                    beside_sources=beside_sources)
    warn(notes, args.strict)
    destinations = list(jobs)
    if args.report:
        destinations.append((output.with_suffix(".report.json"), []))
    manifest = output.with_suffix(".sha256")
    destinations.append((manifest, []))
    # Timing ledgers and decoder logs grow with the recording. Fragmented
    # damage adds one database entry per range at each processing stage.
    scratch = Path(tempfile.gettempdir())
    estimate = sum(p.stat().st_size for p in paths) // 50
    costs = {}
    checks = destinations
    if planned:
        # Projected copies are still to be written. During execution they
        # already occupy space and must not be charged a second time.
        organized = root / "organized"
        costs[organized] = copy_size(root, result.plan)
        checks = [(organized, []), *destinations]
    preflight(checks, args.dry_run, costs, [(scratch, estimate)])
    before = len(notes)
    prepared = []
    for dest, group in jobs:
        prepared.append(ArchiveJob(dest, group, inventory(group, repair, notes)))
        try:
            validate_media_job(group, args.chapters)
        except RecoveryError as exc:
            raise RecoveryError(f"{dest}: {exc}") from exc
    ranges = sum(len(f["ranges"]) for t in titles for f in t.sectors)
    if ranges:
        if args.report:
            costs[output.with_suffix(".report.json")] = ranges * 512
        preflight(checks, args.dry_run, costs, [(scratch, estimate + ranges * 320)])
    warn(notes[before:], args.strict)
    return ArchivePlan(paths, excluded, titles, tuple(prepared), destinations, estimate + ranges * 320)


def execute_archive(plan, original, current, result, args, notes):
    if args.dry_run:
        raise RecoveryError("Cannot execute a preview")
    paths, titles, excluded = plan.paths, plan.titles, plan.excluded
    root, destinations = current.root, plan.destinations
    sources = list(original.files)
    if current is not original:
        sources.extend(current.files)
    manifest = args.output.with_suffix(".sha256")
    results = []
    with staging(destinations) as staged:
        for path, job in zip(staged, plan.jobs):
            dest, group, expected = job.destination, job.titles, job.hashes
            before = len(notes)
            print(f"Remuxing {path.name}", flush=True)
            remux(group, path, args.chapters, notes)
            results.append(verify(path, group, args.chapters, expected, args.recover,
                                  notes, force=args.force))
            results[-1]["path"] = dest
            results[-1]["relative_path"] = str(dest.relative_to(manifest.parent))
            results[-1]["sha256"] = digest(path, False).hex()
            results[-1]["source_bytes_reconciled"] = all(t.accounting["reconciled"] for t in group)
            for p in paths:
                if not any(p in t.paths for t in titles):
                    results[-1]["timeline"].append(dict(kind="skipped_source", seconds=None,
                                                        timestamp=None, file=str(p)))
            warn(notes[before:], args.strict)
        hashes = {Path(f["path"]): f["sha256"] for t in titles for f in t.sectors}
        baseline = {p: hashes.get(p) or digest(p, False).hex() for p in sources}
        if current is not original:
            for target, (source, expected) in result.plan.items():
                if (baseline[original.root / source] != expected.hex()
                        or baseline[root / target] != expected.hex()):
                    result.organization["verified"] = False
                    raise RecoveryError(f"Organized file or original changed: {target}")
        if args.report:
            write_report(staged[-2], args, result, root, notes, paths, titles, results, excluded)
        baseline.update({r["path"]: r["sha256"] for r in results})
        write_manifest(staged[-1], manifest, baseline,
                       [(staged[-2], destinations[-2][0])] if args.report else [],
                       required=[*sources, *paths, *(p for p, _ in destinations[:-1])])
        try:
            original.check()
            if current is not original:
                current.check()
        except (OSError, RecoveryError):
            result.organization["verified"] = False
            raise
    return results
