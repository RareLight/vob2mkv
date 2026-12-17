"""Cross-check whole title sets against the slots described by DVD managers."""
from dataclasses import dataclass
import struct
from typing import Optional

from .authored import parse
from .dvd_reader import short, table, require, SECTOR, u32


@dataclass
class Slot:
    start: Optional[int]
    capacity: Optional[int]
    titles: dict
    attributes: Optional[dict]


@dataclass
class TitleSet:
    chapters: Optional[list]
    attributes: dict
    sectors: int
    programs: Optional[list]
    error: Optional[str] = None


def attributes(data):
    """Read only declared stream descriptors, ignoring unused slots and padding."""
    result = {}
    for base, label in ((0, "menu "), (256, "")):
        require(len(data) >= base+86)
        result[label+"video"] = data[base:base+2]
        for kind, offset, width, limit in (("audio", 2, 8, 8), ("subtitle", 84, 6, 32)):
            pos = base+offset
            count = short(data, pos)
            end = pos+2+width*count
            require(count <= (limit if base else 1) and end <= len(data))
            result[label+kind] = data[pos+2:end]
    return result


def manager_slots(data, count, starts, references):
    """TT_SRPT starts are disc-relative. Padding between title sets is possible."""
    ordered = sorted(starts.values())
    require(len(ordered) == len(set(ordered)))
    if ordered:
        require(ordered[0] > u32(data, 12))
    limits = {a: b-a for a, b in zip(ordered, ordered[1:])}
    attrs = {}
    if u32(data, 0xd0):
        # VTS_ATRT contains copies of the VTS attributes beginning at 0x100.
        raw, n = table(data, 0xd0)
        require(n == count and 8+4*n <= len(raw))
        offsets = [u32(raw, 8+4*i) for i in range(n)] + [len(raw)]
        require(offsets[0] >= 8+4*n)
        for number, (a, b) in enumerate(zip(offsets, offsets[1:]), 1):
            require(a+8 <= b <= len(raw))
            end = a+u32(raw, a)+1
            require(a+8 <= end <= b)
            attrs[number] = attributes(raw[a+8:end])
    return {n: Slot(starts.get(n), limits.get(starts.get(n)), references.get(n, {}), attrs.get(n))
            for n in range(1, count+1)}


def program_features(meta, title):
    """Check cell boundaries and count angles in each referenced chain."""
    boundaries = set(title.addresses)
    boundaries.add(title.end)
    programs = []
    for markers in meta["chapters"]:
        chains = {n for n, _ in markers}
        sequential = len(chains) == 1
        angles = 1
        for n in chains:
            chain = meta["chains"][n-1]
            sequential &= chain["sequential"]
            run = 0
            for cell in chain["cells"]:
                require(cell["first"] in boundaries)
                if not cell["interleaved"]:
                    require(cell["last"]+1 in boundaries)
                if cell["block"]:
                    require(cell["block"] == 1 and cell["mode"] in ((2, 3) if run else (1,)))
                    run += 1
                    if cell["mode"] == 3:
                        angles = max(angles, run)
                        run = 0
                else:
                    require(not run)
            require(not run)
        programs.append((sequential, angles))
    return programs


def title_profile(path, maps):
    """Validate internal sector bounds and follow chapter references to cells."""
    title = maps[-1]
    minimum = sum(m.end for m in maps)
    try:
        require(path.stat().st_size <= 32*1024**2)
        data = path.read_bytes()
        require(len(data) >= SECTOR and data.startswith(b"DVDVIDEO-VTS"))
        size = (len(data)+SECTOR-1)//SECTOR
        minimum += 2*size
        total = u32(data, 12)+1
        first = u32(data, 196)
        require(not u32(data, 28) or (u32(data, 28)+1)*SECTOR == len(data))
        if total > 1:
            require(total >= minimum)
        if first:
            require(first >= size)
            require(total == 1 or first+title.end+size <= total)
            if maps[0].menu:
                require(size <= u32(data, 192) <= first-maps[0].end)
        attrs = attributes(data[256:])
        chapters = programs = None
        if u32(data, 204):
            require(total > 1 and first and u32(data, 28))
            meta = parse(data, title.end)
            require(len(meta["chapters"]) <= 99)
            chapters = [len(markers) for markers in meta["chapters"]]
            programs = program_features(meta, title)
        elif u32(data, 200):
            # Retain the original chapter-only check for a local manager.
            # Reverse placement always requires valid program chains.
            parts, count = table(data, 200)
            require(count <= 99 and 8+4*count <= len(parts))
            offsets = [u32(parts, 8+4*i) for i in range(count)] + [len(parts)]
            require(offsets[0] >= 8+4*count)
            require(all(a <= b and (b-a)%4 == 0 for a, b in zip(offsets, offsets[1:])))
            chapters = [(b-a)//4 for a, b in zip(offsets, offsets[1:])]
        return TitleSet(chapters, attrs, max(minimum, total), programs)
    except (ValueError, IndexError, struct.error) as exc:
        return TitleSet(None, {}, minimum, None, str(exc))


def compare(title, slot):
    """Return a three-way result. Unknown evidence cannot eliminate a candidate."""
    if title.error:
        return None, title.error
    if slot.capacity is not None and title.sectors > slot.capacity:
        return False, "sector span"
    if slot.attributes is not None:
        for kind, value in slot.attributes.items():
            if title.attributes[kind] != value:
                return False, kind + " attributes"
    if not slot.titles or title.chapters is None:
        return None, "missing title references"
    for number, (chapters, single, angles) in slot.titles.items():
        if number > len(title.chapters) or title.chapters[number-1] != chapters:
            return False, "chapter count"
        if title.programs:
            linear, actual = title.programs[number-1]
            if (single and not linear) or (angles and actual != angles):
                return False, "program chains or angles"
    if len(slot.titles) != len(title.chapters):
        return None, "incomplete manager references"
    return True, "compatible"


def unique_assignment(candidates):
    """A unique perfect bipartite matching always has a forced edge."""
    remaining = {key: set(options) for key, options in candidates.items()}
    assigned = {}
    while remaining:
        fixed = {key: next(iter(opts)) for key, opts in remaining.items() if len(opts) == 1}
        if not fixed or len(set(fixed.values())) != len(fixed):
            return None
        assigned.update(fixed)
        for key in fixed:
            del remaining[key]
        for options in remaining.values():
            options.difference_update(fixed.values())
    return assigned
