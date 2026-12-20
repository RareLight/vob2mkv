"""Disc-level DVD Video Manager evidence, independent of MKV track selection."""
from dataclasses import dataclass
from collections import Counter, defaultdict
from pathlib import Path

from .analysis import RecoveryError
from .discovery import digest, natural
from .placement import compare, manager_slots, title_profile, unique_assignment
from .dvd_reader import short, table, SECTOR, address_map, navigation, u32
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
    groups = {home: dict(files) for home, files in groups.items()}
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
    return groups


@dataclass(frozen=True)
class ManagerDecision:
    records: list
    warnings: list
    problems: list
    changes: list
    actions: list
    repairs: int


def read_group(root, files):
    hashes = {ext: digest(root/p, False) for ext, p in files.items()}
    valid, invalid = {}, {}
    for ext in ("IFO", "BUP"):
        if ext in files:
            try:
                valid[ext] = read_manager(root/files[ext])
            except ValueError as exc:
                invalid[ext] = str(exc)
    return hashes, valid, invalid


def sharing_candidates(parent, groups, profiles, records):
    """Exclude established local owners. Any other overlapping claim blocks sharing."""
    recipients = []
    for home in profiles:
        if parent not in home.parents:
            continue
        if home in groups:
            local = records[home]
            if (local["status"] in ("matched", "ambiguous") and local.get("destination") == home
                    and not local["invalid"] and not local["rebuilt"]):
                continue
            return []
        if any(other != parent and other in home.parents for other in groups):
            return []
        recipients.append(home)
    return sorted(recipients, key=lambda p: tuple(natural(Path(part)) for part in p.parts))


def manager_home(folder, profiles, matches, record, problems, warnings):
    """Keep viable local evidence. A move requires exactly one confirmed home."""
    home = folder
    candidates = [p for p, match in matches.items() if match is not False]
    record["candidates"] = candidates
    if profiles and not candidates:
        record["status"] = "conflict"
        problems.append(f"{folder}: VIDEO_TS title references disagree with the title sets")
        return None
    if not profiles:
        record["status"] = "unassigned"
    elif folder not in candidates:
        # Only loose managers can move. A conflicting local title group
        # might itself be misplaced, even if just one other group matches.
        if folder in profiles:
            record["status"] = "conflict"
            problems.append(f"{folder}: cannot place conflicting VIDEO_TS files unambiguously")
            return None
        if len(candidates) == 1 and matches[candidates[0]]:
            home = candidates[0]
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
    return home


def check_manager_menu(root, files, menu, hashes, home, record, problems, warnings):
    folder = record["folder"]
    if menu and "VOB" in files:
        try:
            start, end, blocks, sha = navigation(root/files["VOB"], minimum=1)
            if (start, end, blocks) != (0, menu.end, menu.addresses) or sha != hashes["VOB"]:
                raise ValueError("menu length or navigation addresses disagree")
            record["menu_verified"] = True
        except ValueError as exc:
            record["status"] = "conflict"
            problems.append(f"{files['VOB']}: manager menu conflict ({exc})")
            return False
    elif bool(menu) != ("VOB" in files):
        record["status"] = "incomplete"
        warnings.append(f"{folder}: missing or unreferenced VIDEO_TS.VOB")
        if home != folder and "VOB" in files:
            problems.append(f"{folder}: cannot relocate an unreferenced manager menu")
            return False
    return True


def decide_managers(root, groups, profiles, title_sources, exact, changed):
    """Return assignments without altering source groups or any copy plan."""
    groups = pair_split_indexes(root, groups, profiles)
    actions, changes, problems = [], [], []
    loose = []
    records, warnings = [], []
    repairs = 0
    for folder, files in groups.items():
        record = dict(folder=folder, files=sorted(files.values()), status="incomplete", rebuilt=[])
        records.append(record)
        hashes, valid, invalid = read_group(root, files)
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
            home = manager_home(folder, profiles, matches, record, problems, warnings)
            if home is None:
                continue
            checked = bool(matches.get(home))
            if not check_manager_menu(root, files, menu, hashes, home, record, problems, warnings):
                continue
            if profiles and home not in profiles:
                loose.append((record, slots, menu, matches, len(valid)))
        elif profiles or invalid:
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
            actions.append((target, files[source_ext], hashes[source_ext]))
    # A later manager repair can trigger organization of the entire collection.
    if profiles and (changed or changes):
        for folder, files in groups.items():
            if folder not in profiles and set(files) == {"VOB"}:
                raise RecoveryError(f"Cannot place manager {files['VOB']} unambiguously")
    by_folder = {r["folder"]: r for r in records}
    for record, slots, menu, matches, valid_count in loose:
        folder = record["folder"]
        homes = sharing_candidates(folder, groups, profiles, by_folder)
        if (record["status"] == "unassigned" and len(homes) >= 2
                and exact and not problems and valid_count == 2
                and set(slots) == {1} and set(slots[1].titles) == {1}
                and slots[1].attributes is not None
                and all(matches[p] and profiles[p][1].programs for p in homes)
                and shared_manager_compatible(root, groups[folder], menu, homes, title_sources)):
            record["shared_candidates"] = homes
            warnings.append(f"{folder}: original ownership of shared VIDEO_TS files is unknown")
        else:
            warnings.append(f"{folder}: VIDEO_TS files unassigned, preserving their original location")
    return ManagerDecision(records, warnings, problems, changes, actions, repairs)


def independent_groups(copies, tables, assigned, proposed, profiles, slots):
    """Isolate only self-contained, positively identified local sets.

    A local pair with missing footage remains blocked by its coverage check. A shared descriptor
    by itself creates no competing claim on a fully accounted local disc.
    """
    by_home, claims = defaultdict(list), defaultdict(set)
    for key, prefix in proposed.items():
        by_home[prefix.parent].append(key)
        folders = {p.parent for p in copies[key]}
        folders.update(rel.parent for m in tables[key] for _, _, rel, _, _ in assigned[m])
        for folder in folders | {prefix.parent}:
            claims[folder].add(key)
    remaining = set(proposed)
    unplaced = dict(slots)
    for home, keys in by_home.items():
        local = {slot: spec for slot, spec in slots.items() if slot.parent == home}
        if (not local or len(keys) != len(local) or claims[home] != set(keys)
                or {proposed[k] for k in keys} != set(local)):
            continue
        if any(len(copies[k]) != 2 or any(p.parent != home for p in copies[k])
               or any(any(rel.parent != home for _, _, rel, _, _ in assigned[m])
                      for m in tables[k])
               or not profiles[k].programs
               or compare(profiles[k], local[proposed[k]])[0] is not True for k in keys):
            continue
        remaining.difference_update(keys)
        for slot in local:
            unplaced.pop(slot)
        yield keys, local
    if remaining:
        yield [k for k in proposed if k in remaining], unplaced


def place_titles(root, groups, copies, tables, assigned, proposed, problems, gaps):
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

    resolved, placement = {}, []
    for keys, local in independent_groups(copies, tables, assigned, proposed, profiles, slots):
        if len(keys) != len(local) or any(gaps[m] for k in keys for m in tables[k]):
            continue
        chosen, evidence = resolve_titles({k: profiles[k] for k in keys}, local,
                                          {k: proposed[k] for k in keys}, copies, tables, assigned, problems)
        resolved.update(chosen)
        placement.extend(evidence)
    return profiles, resolved, placement


def resolve_titles(profiles, slots, proposed, copies, tables, assigned, problems):
    """Evaluate a balanced group once, preserving every unknown candidate."""
    homes = {p.parent for p in proposed.values()}
    manager_homes = {p.parent for p in slots}
    counts = Counter(proposed.values())
    repeated = len(counts) != len(proposed)
    if (not repeated and homes != manager_homes) or any(
            p in home.parents for p in manager_homes for home in homes):
        return {}, []

    records = []
    candidates = {}
    folders = {}
    confirmed = {}
    for sha in profiles:
        pair = copies[sha]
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
            conflicts = ", ".join(str(copies[k][0]) for k in proposed if proposed[k] not in candidates[k])
            problems.append(f"Manager evidence conflicts with the proposed title placement for {conflicts}")
        elif repeated or any(len(paths & manager_homes) > 1 for paths in folders.values()):
            indexes = ", ".join(str(copies[k][0]) for k in proposed)
            problems.append(f"Manager evidence cannot uniquely place the mixed title sets: {indexes}")
        return {}, records

    for sha, target in assignment.items():
        if target.parent == proposed[sha].parent:
            continue
        # With complete, separately grouped discs a swapped manager pair is
        # indistinguishable from the opposite swap of the whole title sets.
        if len(folders[sha]) == 1 and counts[proposed[sha]] == 1:
            problems.append(f"{proposed[sha]}: cannot distinguish swapped managers from swapped titles")
            return {}, records
    for record, sha in zip(records, profiles):
        record["target"] = assignment[sha]
        if assignment[sha] != proposed[sha]:
            print(f"Manager evidence: {record['index']} -> {assignment[sha]}")
    return assignment, records
