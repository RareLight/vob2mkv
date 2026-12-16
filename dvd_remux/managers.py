"""Disc-level DVD Video Manager evidence, independent of MKV track selection."""
from collections import Counter, defaultdict

from .analysis import RecoveryError
from .authored import short, table
from .discovery import digest
from .placement import compare, manager_slots, title_profile, unique_assignment
from .indexes import SECTOR, address_map, navigation, u32
from .shared import compatible as shared_manager_compatible


def read_manager(path):
    """Read VMGI_MAT and TT_SRPT. Do not execute navigation commands."""
    size = path.stat().st_size
    if not SECTOR <= size <= 32*1024**2 or size % SECTOR:
        raise ValueError("invalid manager size")
    data = path.read_bytes()
    if len(data) != size or not data.startswith(b"DVDVIDEO-VMG") or (u32(data, 28)+1)*SECTOR != size:
        raise ValueError("invalid manager header or extent")
    sets = short(data, 62)
    titles, count = table(data, 0xc4)
    if not 1 <= sets <= 99 or count > 99 or len(titles) != 8+count*12:
        raise ValueError("invalid manager title table")
    references = defaultdict(dict)
    starts = {}
    for pos in range(8, len(titles), 12):
        number, title = titles[pos+6:pos+8]
        start = u32(titles, pos+8)
        if (not 1 <= number <= sets or not 1 <= title <= 99
                or not 1 <= titles[pos+1] <= 9 or title in references[number] or start < size//SECTOR
                or starts.setdefault(number, start) != start):
            raise ValueError("invalid manager title reference")
        references[number][title] = (short(titles, pos+2), not titles[pos] & 0x40, titles[pos+1])
    menu = address_map(data, path.name, True)
    if bool(menu) != bool(u32(data, 0xc0)):
        raise ValueError("inconsistent manager menu pointers")
    return manager_slots(data, sets, starts, references), menu


def compare_titles(profile, slots):
    if set(profile) != set(slots):
        return False
    results = [compare(profile[n], slot)[0] for n, slot in slots.items()]
    return False if False in results else None if None in results else True


def pair_split_indexes(root, groups, profiles):
    """Reunite a stray, byte-identical backup with its unique indexed home."""
    by_hash = defaultdict(list)
    for folder, files in groups.items():
        indexes = files.keys() & {"IFO", "BUP"}
        if len(indexes) == 1:
            ext = indexes.pop()
            by_hash[digest(root/files[ext], False)].append((folder, ext))
    for pair in by_hash.values():
        if len(pair) != 2:
            continue
        (a, first), (b, second) = sorted(pair, key=lambda item: item[0] not in profiles)
        if a not in profiles or b in profiles or first == second or len(groups[b]) != 1:
            continue
        try:
            slots, _ = read_manager(root/groups[a][first])
        except ValueError:
            continue
        if compare_titles(profiles[a], slots) and all(
                compare_titles(profile, slots) is False
                for home, profile in profiles.items() if home != a):
            groups[a][second] = groups.pop(b)[second]


def plan_managers(root, groups, plan, changes, problems, titles=None, *, exact=True):
    """Preserve local evidence. Relocation needs one corroborated destination."""
    if not groups:
        return [], [], 0
    profiles = defaultdict(dict)
    for dest, (_, sha) in plan.items():
        if dest.suffix == ".IFO":
            profiles[dest.parent][int(dest.name[4:6])] = titles[sha]

    pair_split_indexes(root, groups, profiles)
    records, warnings = [], []
    repairs = 0
    for folder, files in groups.items():
        record = dict(folder=folder, files=sorted(files.values()), status="incomplete", rebuilt=[])
        records.append(record)
        hashes = {ext: digest(root/p, False) for ext, p in files.items()}
        valid = {}
        invalid = {}
        for ext in ("IFO", "BUP"):
            if ext in files:
                try:
                    valid[ext] = read_manager(root/files[ext])
                except ValueError as exc:
                    invalid[ext] = str(exc)
        record["invalid"] = invalid
        record["hashes"] = {ext: sha.hex() for ext, sha in hashes.items()}
        home = folder
        checked = False
        if len(valid) != 1 and "IFO" in files and "BUP" in files and hashes["IFO"] != hashes["BUP"]:
            problems.append(f"{folder}: conflicting VIDEO_TS.IFO and VIDEO_TS.BUP")
            record["status"] = "conflict"
            continue
        if valid:
            slots, menu = next(iter(valid.values()))
            record.update(title_sets=len(slots), titles=sum(len(s.titles) for s in slots.values()),
                          menu_expected=bool(menu))
            matches = {p: compare_titles(profile, slots) for p, profile in profiles.items()}
            candidates = [p for p, match in matches.items() if match is not False]
            record["candidates"] = candidates
            if profiles and not candidates:
                record["status"] = "conflict"
                problems.append(f"{folder}: VIDEO_TS title references disagree with the title sets")
                continue
            if not profiles:
                record["status"] = "unassigned"
            elif folder not in candidates:
                if len(candidates) == 1 and matches[candidates[0]]:
                    home = candidates[0]
                elif folder in profiles:
                    record["status"] = "conflict"
                    problems.append(f"{folder}: cannot place conflicting VIDEO_TS files unambiguously")
                    continue
                else:
                    record["status"] = "unassigned"
            checked = bool(matches.get(home))
            if checked:
                record["status"] = "matched"
                if len(candidates) > 1:
                    record["status"] = "ambiguous"
                    warnings.append(f"{folder}: multiple compatible discs, keeping VIDEO_TS files in place")
            elif home in profiles:
                warnings.append(f"{folder}: cannot confirm manager chapters against the title sets")
            if menu and "VOB" in files:
                try:
                    start, end, blocks, sha = navigation(root/files["VOB"], minimum=1)
                    if (start, end, blocks) != (0, menu.end, menu.addresses) or sha != hashes["VOB"]:
                        raise ValueError("menu length or navigation addresses disagree")
                    record["menu_verified"] = True
                except ValueError as exc:
                    record["status"] = "conflict"
                    problems.append(f"{files['VOB']}: manager menu conflict ({exc})")
                    continue
            elif bool(menu) != ("VOB" in files):
                record["status"] = "incomplete"
                warnings.append(f"{folder}: missing or unreferenced VIDEO_TS.VOB")
                if home != folder and "VOB" in files:
                    problems.append(f"{folder}: cannot relocate an unreferenced manager menu")
                    continue
            if (record["status"] == "unassigned" and len(groups) == 1 and len(profiles) > 1
                    and exact and not problems and len(valid) == 2
                    and set(slots) == {1} and set(slots[1].titles) == {1}
                    and slots[1].attributes is not None and all(matches.values())
                    and all(p.parent == folder and profile[1].programs for p, profile in profiles.items())
                    and shared_manager_compatible(root, files, menu, profiles, plan)):
                record["shared_candidates"] = sorted(profiles)
            elif profiles and home not in profiles:
                warnings.append(f"{folder}: VIDEO_TS files unassigned, preserving their original location")
        else:
            if profiles and folder not in profiles and changes and set(files) == {"VOB"}:
                raise RecoveryError(f"Cannot place manager {files['VOB']} unambiguously")
            if profiles or invalid:
                warnings.append(f"{folder}: no readable manager index, preserving surviving files in place")
        record["destination"] = home
        if not profiles:
            continue
        for ext in ("IFO", "BUP", "VOB"):
            target = home / f"VIDEO_TS.{ext}"
            if ext in ("IFO", "BUP") and ext not in valid and checked and record["status"] == "matched":
                source_ext = next(iter(valid))
                record["rebuilt"].append(target)
                repairs += 1
                changes.append(f"Rebuild {target} from {files[source_ext]}")
            elif ext in files:
                source_ext = ext
                if files[ext] != target:
                    changes.append(f"{files[ext]} -> {target}")
            else:
                continue
            if target in plan:
                problems.append(f"{target}: conflicting manager destinations")
                record["status"] = "conflict"
            else:
                plan[target] = files[source_ext], hashes[source_ext]
    return records, warnings, repairs


def place_titles(root, groups, copies, tables, assigned, proposed, problems):
    """Resolve an entire set of disc slots before changing any title prefix."""
    if not groups:
        return {}, {}, []
    profiles = {sha: title_profile(root/pair[0], tables[sha]) for sha, pair in copies.items()}
    slots = {}
    for folder, files in groups.items():
        indexes = [root/files[ext] for ext in ("IFO", "BUP") if ext in files]
        if not indexes:
            continue
        if len(indexes) > 1 and digest(indexes[0], False) != digest(indexes[1], False):
            # The forward audit handles repair. Don't use a disputed anchor.
            return profiles, {}, []
        try:
            info, _ = read_manager(indexes[0])
        except ValueError:
            return profiles, {}, []
        slots.update({folder/f"VTS_{n:02}": slot for n, slot in info.items()})

    # A loose manager above multiple discs may belong to any of them. Leave
    # partial inventories to the forward audit and never infer missing discs.
    if problems or len(slots) != len(profiles):
        return profiles, {}, []
    homes = {p.parent for p in proposed.values()}
    manager_homes = {p.parent for p in slots}
    counts = Counter(proposed.values())
    repeated = len(counts) != len(proposed)
    if (not repeated and homes != manager_homes) or any(
            p in home.parents for p in manager_homes for home in homes):
        return profiles, {}, []

    # No manager can supply omitted video or arbitrate overlapping parts.
    # Leave detailed diagnostics to the sector audit.
    for maps in tables.values():
        for m in maps:
            expected = 0
            for start, end, *_ in sorted(assigned[m]):
                if start != expected:
                    return profiles, {}, []
                expected = end
            if expected != m.end:
                return profiles, {}, []

    records = []
    candidates = {}
    folders = {}
    confirmed = {}
    for sha, pair in copies.items():
        folders[sha] = {p.parent for p in pair}
        folders[sha].update(rel.parent for m in tables[sha] for _, _, rel, _, _ in assigned[m])
    for sha, title in profiles.items():
        if title.programs is None:
            options = dict.fromkeys(slots, (None, title.error or "missing program chains"))
        else:
            options = {p: compare(title, slot) for p, slot in slots.items()}
        confirmed[sha] = {p for p, (match, _) in options.items() if match is True}
        candidates[sha] = {p for p, (match, _) in options.items() if match is not False}
        records.append(dict(index=copies[sha][0], proposed=proposed[sha], sectors=title.sectors,
                            program_chains_checked=title.programs is not None,
                            candidates=[dict(target=p, compatible=match, reason=reason,
                                             start_sector=slots[p].start, capacity=slots[p].capacity,
                                             attributes_available=slots[p].attributes is not None)
                                        for p, (match, reason) in options.items()]))
    assignment = unique_assignment(candidates)
    if not assignment or any(p not in confirmed[k] for k, p in assignment.items()):
        if any(proposed[k] not in candidates[k] for k in proposed):
            problems.append("Manager evidence conflicts with the proposed title placement")
        elif repeated or any(len(paths & manager_homes) > 1 for paths in folders.values()):
            problems.append("Manager evidence cannot uniquely place the mixed title sets")
        return profiles, {}, records

    for sha, target in assignment.items():
        if target.parent == proposed[sha].parent:
            continue
        # With complete, separately grouped discs a swapped manager pair is
        # indistinguishable from the opposite swap of the whole title sets.
        if len(folders[sha]) == 1 and counts[proposed[sha]] == 1:
            problems.append(f"{proposed[sha]}: cannot distinguish swapped managers from swapped titles")
            return profiles, {}, records
    for record, sha in zip(records, profiles):
        record["target"] = assignment[sha]
        if assignment[sha] != proposed[sha]:
            print(f"Manager evidence: {record['index']} -> {assignment[sha]}")
    return profiles, assignment, records
