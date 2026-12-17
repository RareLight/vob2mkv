import argparse
import os
from dataclasses import asdict
import json
from pathlib import Path
import shutil
import subprocess
import sys
import signal
import sqlite3
import tempfile

from .findings import decide
from .evidence import spool, write_json

from .authored import attach
from .analysis import analyze, media, RecoveryError
from .verification import inventory, verify
from .discovery import Collection, discover, digest
from .fixity import check_manifest, write_manifest
from .diagnostics import decode, describe_errors
from .indexes import audit
from .organization import CopyAction, build_plan, publish, selected_audit, validate_paths
from .remux import destination, jobs_for, preflight, remux, staging, validate_media_job
from .summary import console_messages, decode_totals, organization, remux_summary


def consent(prompt):
    try:
        return input(prompt).strip().lower() in ("y", "yes")
    except EOFError:
        return False


def confirm_organization(dest, count):
    print(f"Copy {count} files to {dest}, including all surviving DVD manager files. "
          "Originals stay unchanged.")
    if consent("Reorganize files? (Y)es / (N)o [N] "):
        return True
    print("Cancelled. No files copied.")
    return False


def organize(root, plan, original=None):
    if not plan:
        raise RecoveryError("Only complete, unambiguous title sets can be organized")
    validate_paths([CopyAction(src, dest, sha, "copy") for dest, (src, sha) in plan.items()])
    dest = root / "organized"
    if os.path.lexists(dest):
        print(f"{dest} already exists. No files copied.")
        return None
    if not confirm_organization(dest, len(plan)):
        return None
    return publish(root, plan, original or Collection(root))


def choose_sharing(audit, dry_run):
    approved, declined = set(), set()
    if not audit.plan:
        return audit
    for record in audit.managers:
        homes = record.get("shared_candidates")
        if not homes:
            continue
        parent = record["folder"]
        location = "the input folder" if parent == Path(".") else str(parent)
        print(f"Shared manager in {location} matches {', '.join(map(str, homes))}. "
              "Original ownership is unknown. Copies would be inferred reconstructions.")
        if not dry_run:
            if consent("Copy shared VIDEO_TS files into each listed disc folder? (Y)es / (N)o [N] "):
                approved.add(parent)
            else:
                declined.add(parent)
    plan = build_plan(audit, frozenset(approved))
    return selected_audit(audit, plan, declined)


def describe(titles, root, planned):
    for i, title in enumerate(titles, 1):
        print(f"Title {i} ({title.reason}), {title.duration or 0:.3f}s")
        for p in title.paths:
            origin = f" (from {p.relative_to(root)})" if p in planned else ""
            print(f"  {planned.get(p, p).relative_to(root)}{origin}")
        for s in media(title.info):
            details = " ".join(str(s[k]) for k in ("width", "height", "sample_aspect_ratio",
                               "sample_rate", "channel_layout") if k in s)
            print(f"  {s.get('id', '?')} {s['codec_type']} {s['codec_name']} {details}")


def warn(notes, strict):
    for msg in console_messages(notes):
        print(f"Warning: {msg}", file=sys.stderr)

    if strict:
        decide(notes, strict=True)


def snapshot(paths):
    return [(st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
            for st in (p.stat() for p in paths)]


def interrupt(signum, frame):
    raise KeyboardInterrupt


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


def inspect_archive(path, report):
    target = path.with_suffix(".errors.json")
    if report:
        preflight([(target, [])], False)
    initial = snapshot([path])
    print(f"Checking {path.name} for decode errors only", flush=True)
    info = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)
    ], timeout=90))
    errors = decode(path, info)
    if initial != snapshot([path]):
        raise RecoveryError("Input changed during inspection")
    warn(list(describe_errors(path, errors)), False)
    if report:
        data = {"file": str(path), "decode_ok": not errors, "decode_errors": errors}
        with staging([(target, [])]) as staged:
            staged[0].write_text(json.dumps(data, indent=2) + "\n", encoding="utf8")
        print(f"Created {target}")
    print("\nRun summary — MKV inspection only, media unchanged")
    print("  " + decode_totals(errors))
    print("  Source hashes and timing were not compared.")


def main(argv=None):
    try:
        with spool():
            return run(argv)
    except (OSError, sqlite3.Error) as exc:
        print(f"Error storing verification evidence: {exc}", file=sys.stderr)
        print("Run summary — failed")
        return 1


def run(argv):
    parser = argparse.ArgumentParser(description="Remux VOBs and verify packet hashes and A/V timing")
    parser.add_argument("collection", nargs="?",
                        help="DVD collection (recursive, default: current folder) or MKV / SHA-256 manifest to check")
    parser.add_argument("output", nargs="?",
                        help="MKV name in the collection (default: output.mkv) or explicit path")
    parser.add_argument("-i", "--input-dir", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--include-menus", action="store_true", help="include menus in MKV playback (organized copies always preserve menus)")
    parser.add_argument("--dry-run", action="store_true", help="preview and scan inputs without writing files")
    parser.add_argument("--force", action="store_true",
                        help="with --recover, accept reported packet or timing mismatches")
    parser.add_argument("--repair-clocks", action="store_true",
                        help="repair supported decode-clock glitches, overlaps and shared resets")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--strict", action="store_true", help="stop on warnings, including source A/V drift")
    mode.add_argument("--recover", action="store_true",
                      help="repair clocks, retain reported decode/CRC damage and split incompatible titles")
    parser.add_argument("--split-titles", action="store_true", help="write one MKV per title")
    parser.add_argument("--chapters", action="store_true", help="import DVD chapters or mark title boundaries")
    parser.add_argument("--report", action="store_true",
                        help="save .report.json for a remux or .errors.json for an existing MKV")
    args = parser.parse_intermixed_args(argv)
    if args.force and not args.recover:
        parser.error("--force requires --recover")
    if args.input_dir is not None:
        if args.output:
            parser.error("specify the input folder only once")
        args.output = args.collection
    else:
        args.input_dir = Path(args.collection) if args.collection else Path.cwd()
    del args.collection
    if args.output is not None and Path(args.output).suffix.lower() != ".mkv":
        parser.error("Output must have the .mkv extension")
    signal.signal(signal.SIGTERM, interrupt)
    result = corrected = None
    try:
        root = args.input_dir.resolve(strict=True)
        if root.is_file() and root.suffix.lower() == ".sha256":
            if args.output or any(value for key, value in vars(args).items() if key != "input_dir"):
                parser.error("Manifest checks take no additional options")
            check_manifest(root)
            return 0
        if root.is_file() and root.suffix.lower() == ".mkv":
            if (args.output or args.dry_run or args.recover or args.strict or args.include_menus
                    or args.repair_clocks or args.chapters or args.split_titles):
                parser.error("Only --report applies when checking an existing MKV")
            inspect_archive(root, args.report)
            return 0
        if not root.is_dir():
            raise RecoveryError(f"Expected a DVD folder: {root}")
        name = args.output or "output.mkv"
        args.output = destination(name, root)
        original = Collection(root)
        current = original
        sources = list(original.files)
        result = audit(root, original.files)
        original.check()
        result = choose_sharing(result, args.dry_run)
        print(f"Index audit: {result.status}")
        notes = list(result.warnings)
        planned = {}
        if result.status == "misplaced" and not args.dry_run:
            for issue in result.issues + result.warnings:
                print(issue)
            corrected = organize(root, result.plan, original)
            if not corrected:
                print("Stopped before remuxing misplaced files.")
                print("\nRun summary — stopped, no files written")
                organization(result, corrected)
                return 0
            root = corrected
            current = Collection(root, include_preserved=True)
            if set(current.files) != {root / target for target in result.plan}:
                raise RecoveryError("Unexpected files in organized collection")
            result.organization["verified"] = True
            sources.extend(current.files)
        elif result.status in ("misplaced", "unresolved", "inferred"):
            notes.extend(result.issues)
            if result.status == "misplaced":
                print("Previewing the proposed organization using original files.")
                planned = {root / source: root / "organized" / target
                           for target, (source, _) in result.plan.items() if target.suffix == ".VOB"}
        for tool in ("ffmpeg", "ffprobe"):
            if not shutil.which(tool):
                raise RecoveryError(f"Missing executable: {tool}")
        # Reconstructed copies of the same menu are archival duplicates.
        extra = {root/home/"VIDEO_TS.VOB" for r in result.managers
                 for home in r.get("inferred_destinations", [])[1:]}
        paths = discover(root, args.include_menus, notes, planned,
                         (p for p in current.files if p not in extra))
        selected = set(paths)
        if corrected:
            selected = {original.root / result.plan[p.relative_to(root)][0] for p in paths}
        excluded = [p for p in original.files if p.suffix.lower() == ".vob" and p not in selected]
        titles = analyze(paths, notes, args.recover, root, planned)
        attach(titles, root, result, planned, notes)
        repair = args.recover or args.repair_clocks
        output = args.output
        jobs = jobs_for(titles, output, args.split_titles, args.recover, notes,
                        beside_sources=name == output.name)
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
        preflight(destinations, args.dry_run, scratch=[(scratch, estimate)])
        before = len(notes)
        digests = [inventory(group, repair, notes) for _, group in jobs]
        for dest, group in jobs:
            try:
                validate_media_job(group, args.chapters)
            except RecoveryError as exc:
                raise RecoveryError(f"{dest}: {exc}") from exc
        ranges = sum(len(f["ranges"]) for t in titles for f in t.sectors)
        if ranges:
            sizes = {output.with_suffix(".report.json"): ranges * 512} if args.report else {}
            preflight(destinations, args.dry_run, sizes, [(scratch, estimate + ranges * 320)])
        describe(titles, root, planned)
        warn(notes[before:], args.strict)
        if args.dry_run:
            original.check()
            remux_summary(result, corrected, paths, len(excluded), titles, jobs,
                          args.chapters, notes)
            return 0
        results = []
        with staging(destinations) as staged:
            for path, (dest, group), expected in zip(staged, jobs, digests):
                before = len(notes)
                print(f"Remuxing {path.name}", flush=True)
                remux(group, path, args.chapters, notes)
                results.append(verify(path, group, args.chapters, expected, args.recover,
                                      notes, force=args.force))
                results[-1]["path"] = dest
                results[-1]["sha256"] = digest(path, False).hex()
                results[-1]["source_bytes_reconciled"] = all(t.accounting["reconciled"] for t in group)
                for p in paths:
                    if not any(p in t.paths for t in titles):
                        results[-1]["timeline"].append(dict(kind="skipped_source", seconds=None,
                                                            timestamp=None, file=str(p)))
                warn(notes[before:], args.strict)
            hashes = {Path(f["path"]): f["sha256"] for t in titles for f in t.sectors}
            baseline = {p: hashes.get(p) or digest(p, False).hex() for p in sources}
            if corrected:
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
            original.check()
            if current is not original:
                current.check()
        for dest, _ in destinations:
            print(f"Created {dest}")
        remux_summary(result, corrected, paths, len(excluded), titles, jobs,
                      args.chapters, notes, results)
        return 0
    except KeyboardInterrupt:
        print("Interrupted", file=sys.stderr)
        status = 130
    except (RecoveryError, OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        status = 1
    print("\nRun summary — " + ("interrupted" if status == 130 else "failed"))
    if result is not None:
        organization(result, corrected)
    return status
