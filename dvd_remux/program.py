"""Extract a specific authored program chain and angle from a title-set folder."""
import argparse
from bisect import bisect_right
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import sys

from .analysis import RecoveryError
from .authored import linear_playback, parse, require
from .discovery import Collection, digest
from .dvd_reader import address_map, read_vts, SECTOR, DSI, u32
from .fixity import write_manifest
from .indexes import audit
from .remux import staging, preflight
from .summary import count, heading


def selections(cells, angle):
    """DVD angle blocks are a first cell, optional middle cells and a last."""
    i = 0
    seen = False
    while i < len(cells):
        cell = cells[i]
        if cell["block"] == 0:
            require(cell["mode"] == 0)
            yield i, cell, [cell]
            i += 1
            continue
        require(cell["block"] == 1 and cell["mode"] == 1)
        first = i
        i += 1
        while i < len(cells) and cells[i]["mode"] == 2 and cells[i]["block"] == 1:
            i += 1
        require(i < len(cells) and cells[i]["mode"] == 3 and cells[i]["block"] == 1)
        require(1 <= angle <= i-first+1 <= 9)
        seen = True
        yield first+angle-1, cells[first+angle-1], cells[first:i+1]
        i += 1
    require(seen or angle == 1)


def choose(cells, angle):
    for ordinal, cell, _ in selections(cells, angle):
        yield ordinal, cell


def extents(chain, angle, addresses, read):
    selected_cells = list(selections(chain["cells"], angle))
    if not linear_playback(chain, [cell for _, cell, _ in selected_cells]):
        raise RecoveryError("Interactive or nonsequential program requires DVD playback")
    plan = []
    for ordinal, cell, group in selected_cells:
        start, end = cell["first"], cell["last"]+1
        if not cell["interleaved"]:
            require(start in addresses and end in addresses)
            plan.append((ordinal+1, start, end))
            continue
        # Select interleaved VOBUs only when the DSI identity and extent agree.
        owners = {(c["vob"], c["cell"]): c for c in group}
        require(len(owners) == len(group) and all(v > 0 and c > 0 for v, c in owners))
        lo = bisect_right(addresses, start)-1
        hi = bisect_right(addresses, end-1)
        require(lo >= 0 and hi < len(addresses) and addresses[lo] == start and addresses[hi] == end)
        selected = []
        for i in range(lo, hi):
            a,b = addresses[i:i+2]
            block = read(a,1)
            require(len(block) == SECTOR and block[1024:1031] == DSI and u32(block, 0x40b) == a
                    and u32(block, 0x40f)+1 == b-a)
            identity = (int.from_bytes(block[0x41f:0x421], "big"), block[0x422])
            owner = owners.get(identity)
            if (owner is None or not owner["interleaved"] or
                    not owner["first"] <= a < b <= owner["last"]+1 or
                    any(c["first"] == a and c is not owner for c in group)):
                raise RecoveryError(f"Uncertain interleaved VOB/cell identity {identity} at sector {a}")
            if owner is cell:
                selected.append((ordinal+1,a,b))
        require(selected and selected[0][1] == start)
        plan.extend(selected)
    return plan


def extract(root, number, angle, dry):
    original = Collection(root)
    result = audit(root, original.files)
    original.check()
    if result.status != "passed":
        raise RecoveryError("Select a complete, exactly indexed and correctly organized folder")
    parts = [m for m in result.matches if m["set"].endswith(" title")]
    if len({m["set"] for m in parts}) != 1:
        raise RecoveryError("Select a folder with one title set")
    index = root / parts[0]["index"]
    limit = parts[-1]["last_sector"]+1
    # Parse the chains and address map from the same audited index bytes.
    sha = result.plan[parts[0]["index"]][1]
    data = read_vts(index)
    if hashlib.sha256(data).digest() != sha:
        raise RecoveryError("Program index changed after audit")
    meta = parse(data, limit)
    addresses = address_map(data, index, False).addresses + (limit,)
    del data
    for n, chain in enumerate(meta["chains"], 1):
        print(f"PGC {n}: {len(chain['programs'])} programs, {len(chain['cells'])} cells")
    if number is None:
        heading(f"found {count(len(meta['chains']), 'program chain')}. No files written.")
        return
    require(1 <= number <= len(meta["chains"]))
    chain = meta["chains"][number-1]
    starts = [p["first_sector"] for p in parts]
    sources = {root / p["file"]:p["sha256"] for p in parts}
    sources[index] = sha.hex()
    with ExitStack() as stack:
        files = [stack.enter_context((root / p["file"]).open("rb")) for p in parts]

        def read(start, count):
            chunks = []
            while count:
                i = bisect_right(starts, start)-1
                length = min(count, parts[i]["last_sector"]-start+1)
                require(i >= 0 and length > 0)
                files[i].seek((start-starts[i])*SECTOR)
                chunks.append(files[i].read(length*SECTOR))
                require(len(chunks[-1]) == length*SECTOR)
                count -= length
                start += length
            return b"".join(chunks)

        plan = extents(chain, angle, addresses, read)
        total = sum(b-a for _,a,b in plan)
        print(f"PGC {number}, angle {angle}: {len(plan)} ranges, {total} sectors")
        if dry:
            original.check()
            heading(f"planned extraction of {total:,} sectors. No files written.")
            return
        folder = root / f".program-{number}-angle-{angle}"
        folder.mkdir()
        stack.callback(lambda: folder.rmdir() if not any(folder.iterdir()) else None)
        dst = folder / "program.VOB"
        receipt = folder / "program.sha256"
        sidecar = folder / "program.json"
        jobs = [(p, []) for p in (dst, sidecar, receipt)]
        preflight(jobs, False, {dst: total * SECTOR})
        with staging(jobs) as (output, report, manifest):
            expected = hashlib.sha256()
            with output.open("xb") as out:
                for _, start, stop in plan:
                    for at in range(start, stop, 512):
                        chunk = read(at, min(512, stop-at))
                        out.write(chunk)
                        expected.update(chunk)
            if digest(output, False) != expected.digest() or any(
                    digest(p, False).hex() != h for p,h in sources.items()):
                raise RecoveryError("Program selection or source changed")
            report.write_text(json.dumps(dict(pgc=number, angle=angle, range_end_exclusive=True,
                                             cell_sector_ranges=plan, metadata=meta), indent=2)+"\n")
            write_manifest(manifest, receipt, sources, [(output,dst),(report,sidecar)])
            original.check()
        print(f"Verified selected VOB in {folder}. Use that folder as the remux input.")
        heading(f"copied {total:,} sectors from PGC {number}, angle {angle}. "
              "Originals unchanged.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--pgc", type=int)
    parser.add_argument("--angle", type=int, default=1)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        extract(args.folder.resolve(strict=True), args.pgc, args.angle, args.dry_run)
    except (RecoveryError, OSError, ValueError) as exc:
        sys.exit(f"Error: {exc}")
