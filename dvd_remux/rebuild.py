"""Compare corresponding VOB extractions and recover structurally bad sectors."""
import argparse
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import sys

from .analysis import RecoveryError
from .discovery import digest
from .fixity import write_manifest
from .remux import staging, preflight
from .sectors import SIZE, parse
from .summary import count


def ranges(items, sector, reason):
    if items and items[-1]["last_sector"]+1 == sector and items[-1]["decision"] == reason:
        items[-1]["last_sector"] = sector
    else:
        items.append(dict(first_sector=sector, last_sector=sector, decision=reason))


def compare(paths, out=None):
    if len(paths) < 2 or len(set(paths)) != len(paths):
        raise RecoveryError("Supply the base VOB and distinct alternate extractions")
    sizes = [p.stat().st_size for p in paths]
    length = max(sizes)
    if length % SIZE or min(sizes) < 16*SIZE:
        raise RecoveryError("Need an aligned extraction of at least 16 DVD sectors")
    hashes = [hashlib.sha256() for p in paths]
    target = hashlib.sha256()
    changes = []
    anchors = [set() for p in paths]
    distinct = [set() for p in paths]
    disagreements = [0]*len(paths)
    repaired = unresolved = 0
    with ExitStack() as stack:
        files = [stack.enter_context(p.open("rb")) for p in paths]
        for sector in range(length//SIZE):
            blocks = [f.read(SIZE) for f in files]
            for h, b in zip(hashes, blocks):
                h.update(b)
            base = blocks[0]
            valid = {}
            unknown = False
            for i, block in enumerate(blocks):
                parts = parse(block)
                if isinstance(parts, str):
                    continue
                if "unknown" in parts:
                    unknown = True
                    continue
                valid.setdefault(block, []).append(i)
                if i and 0 in valid.get(base, []):
                    if block != base:
                        disagreements[i] += 1
                    elif any(k.startswith("0x") for k in parts):
                        anchors[i].add(min(3, sector * 4 * SIZE // min(sizes[0], sizes[i])))
                        if len(distinct[i]) < 8:
                            distinct[i].add(block)
            partial = [i for i, block in enumerate(blocks) if 0 < len(block) < SIZE]
            if not unknown and len(valid) == 1:
                candidate, donors = next(iter(valid.items()))
                conflicts = [i for i in partial if not candidate.startswith(blocks[i])]
                if conflicts:
                    ranges(changes, sector, "retain base: conflicting partial copies " +
                           ",".join(map(str, conflicts)))
                    unresolved += 1
                elif base != candidate:
                    base = candidate
                    ranges(changes, sector, "copy from " + ",".join(map(str, donors)))
                    repaired += 1
            elif unknown or len(valid) != 1:
                ranges(changes, sector, "retain base: conflicting or no intact candidate")
                unresolved += 1
            if len(base) != SIZE:
                raise RecoveryError("Cannot fill truncated tail unambiguously")
            target.update(base)
            if out is not None:
                out.write(base)
    for i in range(1, len(paths)):
        if len(anchors[i]) < 3 or len(distinct[i]) < 8 or disagreements[i] > max(1, min(sizes[0], sizes[i])//SIZE//100):
            raise RecoveryError(f"Insufficient matching media across extraction {paths[i]}")
    return dict(files=[str(p) for p in paths], source_hashes=[h.hexdigest() for h in hashes],
                repaired_sectors=repaired, unresolved_sectors=unresolved, ranges=changes,
                extension_bytes=length-sizes[0], output_bytes=length,
                output_sha256=target.hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("donors", type=Path, nargs="+")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    paths = [p.resolve(strict=True) for p in [args.base, *args.donors]]
    if any(p.suffix.lower() != ".vob" or not p.is_file() for p in paths):
        raise RecoveryError("Expected local VOB files")
    result = compare(paths)
    print(json.dumps(result, indent=2))
    sectors = count(result["repaired_sectors"], "sector")
    unresolved = result["unresolved_sectors"]
    print(f"Run summary — compared {len(paths)} VOBs. Proposed replacements cover {sectors}, "
          f"{unresolved:,} unresolved.")
    if args.dry_run or not result["repaired_sectors"]:
        print("  No files written.")
        return
    # Keep the derivative outside automatic recursive discovery.
    folder = paths[0].parent / ".reconstructed"
    dst = folder / paths[0].name
    print(f"Create {dst} from the indicated sectors? Originals stay unchanged. (Y)es / (N)o [N]")
    if sys.stdin.readline().strip().casefold() not in ("y", "yes"):
        print("Cancelled. No files copied.")
        return
    if folder.is_symlink():
        raise RecoveryError("Refusing a linked destination")
    folder.mkdir(exist_ok=True)
    report, manifest = dst.with_suffix(".report.json"), dst.with_suffix(".sha256")
    jobs = [(p, []) for p in (dst, report, manifest)]
    preflight(jobs, False, {dst: result["output_bytes"]})
    with staging(jobs) as (output, sidecar, receipt):
        with output.open("xb") as handle:
            actual = compare(paths, handle)
        if actual != result or digest(output, False).hex() != result["output_sha256"]:
            raise RecoveryError("Source or reconstructed bytes changed")
        sidecar.write_text(json.dumps(result, indent=2) + "\n")
        write_manifest(receipt, manifest, dict(zip(paths, result["source_hashes"])),
                       [(output, dst), (sidecar, report)])
    print(f"Created {dst}")
    print(f"Run summary — replaced {sectors} in a verified copy, {unresolved:,} unresolved. "
          "Originals unchanged.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RecoveryError, ValueError) as exc:
        sys.exit(f"Error: {exc}")
