import argparse
import os
import json
from pathlib import Path
import subprocess
import sys
import signal
import sqlite3

from .workflow import execute_archive, plan_archive, projection, warn
from .evidence import spool

from .analysis import media, RecoveryError
from .discovery import Collection, snapshot
from .fixity import check_manifest
from .diagnostics import decode, describe_errors
from .indexes import audit
from .organization import CopyAction, build_plan, copy_size, publish, selected_audit, validate_paths
from .remux import destination, preflight, staging
from .summary import decode_totals, heading, organization, remux_summary, row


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
    print(f"Selected organized copies: {copy_size(root, plan):,} bytes before reserve.")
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


def interrupt(signum, frame):
    raise KeyboardInterrupt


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
    heading("MKV inspection only, media unchanged")
    row("Decoding", decode_totals(errors))
    row("Scope", "Source hashes and timing were not compared.")


def main(argv=None):
    try:
        with spool():
            return run(argv)
    except (OSError, sqlite3.Error) as exc:
        print(f"Error storing verification evidence: {exc}", file=sys.stderr)
        heading("failed")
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
        result = audit(root, original.files)
        original.check()
        # Shared managers always have uncertain ownership. Resolve strict
        # audit failures before asking for any optional copy decisions.
        if not (args.strict and (result.warnings or result.blockers)):
            result = choose_sharing(result, args.dry_run)
        print(f"Index audit: {result.status}", flush=True)
        notes = result.warnings + result.blockers
        if args.strict:
            warn(notes, args.strict)
        planned = {}
        if result.status == "misplaced":
            for issue in result.issues:
                if issue not in notes:
                    print(issue)
            if args.dry_run:
                print("Previewing the proposed organization using original files.")
                planned = projection(root, result)
            else:
                for warning in notes:
                    print(warning)
                corrected = organize(root, result.plan, original)
                if not corrected:
                    print("Stopped before remuxing misplaced files.")
                    heading("stopped, no files written")
                    organization(result, corrected)
                    return 0
                root = corrected
                current = Collection(root, include_preserved=True)
                if set(current.files) != {root / target for target in result.plan}:
                    raise RecoveryError("Unexpected files in organized collection")
                result.organization["verified"] = True
        plan = plan_archive(original, current, result, planned, args, name == args.output.name, notes)
        describe(plan.titles, root, planned)
        results = None
        if args.dry_run:
            original.check()
        else:
            results = execute_archive(plan, original, current, result, args, notes)
            for dest, _ in plan.destinations:
                print(f"Created {dest}")
        remux_summary(result, corrected, plan.paths, len(plan.excluded), plan.titles, plan.groups,
                      args.chapters, notes, results)
        return 0
    except KeyboardInterrupt:
        print("Interrupted", file=sys.stderr)
        status = 130
    except (RecoveryError, OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        status = 1
    heading("interrupted" if status == 130 else "failed")
    if result is not None:
        organization(result, corrected)
    return status
