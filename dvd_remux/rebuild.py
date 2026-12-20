"""Compare corresponding VOB extractions and recover structurally bad sectors."""
import argparse
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import sys

from .analysis import RecoveryError
from .discovery import digest, snapshot
from .fixity import write_manifest
from .remux import staging, preflight
from .sectors import SIZE, parse
from .summary import count, heading


def ranges(items, sector, reason):
    if items and items[-1]["last_sector"]+1 == sector and items[-1]["decision"] == reason:
        items[-1]["last_sector"] = sector
    else:
        items.append(dict(first_sector=sector, last_sector=sector, decision=reason))


def qualify_donor(anchors, distinct, disagreements, base_size, donor_size):
    limit = max(1, min(base_size, donor_size)//SIZE//100)
    return len(anchors) >= 3 and len(distinct) >= 8 and disagreements <= limit


def select_sector(blocks):
    """Choose a provisional replacement. Qualification still requires the entire input."""
    candidates = {}
    valid = []
    unknown = False
    for i, block in enumerate(blocks):
        parts = parse(block)
        if isinstance(parts, str):
            parts = None
        elif "unknown" in parts:
            unknown = True
            parts = None
        else:
            candidates.setdefault(block, []).append(i)
        valid.append(parts)
    if unknown or len(candidates) != 1:
        return blocks[0], "retain base: conflicting or no intact candidate", valid
    candidate, donors = next(iter(candidates.items()))
    conflicts = [i for i, block in enumerate(blocks)
                 if 0 < len(block) < SIZE and not candidate.startswith(block)]
    if conflicts:
        return blocks[0], "retain base: conflicting partial copies " + ",".join(map(str, conflicts)), valid
    reason = "copy from " + ",".join(map(str, donors)) if candidate != blocks[0] else None
    return candidate, reason, valid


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
            base, reason, valid = select_sector(blocks)
            if reason:
                ranges(changes, sector, reason)
                if base != blocks[0]:
                    repaired += 1
                else:
                    unresolved += 1
            if valid[0]:
                for i in range(1, len(blocks)):
                    if not valid[i]:
                        continue
                    if blocks[i] != blocks[0]:
                        disagreements[i] += 1
                    elif any(k.startswith("0x") for k in valid[i]):
                        anchors[i].add(min(3, sector * 4 * SIZE // min(sizes[0], sizes[i])))
                        if len(distinct[i]) < 8:
                            distinct[i].add(blocks[i])
            if len(base) != SIZE:
                raise RecoveryError("Cannot fill truncated tail unambiguously")
            target.update(base)
            if out is not None:
                out.write(base)
    for i in range(1, len(paths)):
        if not qualify_donor(anchors[i], distinct[i], disagreements[i], sizes[0], sizes[i]):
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
    original = snapshot(paths)
    result = compare(paths)
    if snapshot(paths) != original:
        raise RecoveryError("Source changed during comparison")
    print(json.dumps(result, indent=2))
    sectors = count(result["repaired_sectors"], "sector")
    unresolved = result["unresolved_sectors"]
    heading(f"compared {len(paths)} VOBs. Proposed replacements cover {sectors}, "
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
    if snapshot(paths) != original:
        raise RecoveryError("Source changed since comparison")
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
        if snapshot(paths) != original:
            raise RecoveryError("Source changed during reconstruction")
    print(f"Created {dst}")
    heading(f"replaced {sectors} in a verified copy, {unresolved:,} unresolved. "
          "Originals unchanged.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RecoveryError, ValueError) as exc:
        sys.exit(f"Error: {exc}")
