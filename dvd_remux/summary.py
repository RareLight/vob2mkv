"""Terminal summaries from the in-memory audit, scan and verification results."""
from collections import Counter

from .authored import common_languages, palette
from .diagnostics import timestamp
from .findings import Finding


def count(n, noun, plural=None):
    return f"{n:,} {noun if n == 1 else plural or noun + 's'}"


def organization(audit, copied):
    coverage = audit.organization
    if coverage:
        total = coverage["source_files"]
        manager_count = count(coverage["manager_files"], "manager file")
        if coverage["verified"]:
            print(f"  Organization verified  {coverage['covered_files']}/{total} source files "
                  f"preserved, including {manager_count}. All copy hashes matched.")
        elif audit.plan:
            print(f"  DVD inventory  {coverage['covered_files']}/{total} source files accounted for, "
                  f"including {manager_count}. No copy verified.")
        else:
            print(f"  DVD inventory  {total} source files, {manager_count}. File coverage unverified.")
        if audit.managers:
            states = Counter(r["status"] for r in audit.managers)
            print("  Disc managers  " + ", ".join(f"{n} {s}" for s,n in sorted(states.items())))
            for record in audit.managers:
                if "inferred_destinations" in record:
                    action = "copied" if copied else "proposed"
                    print(f"  Inferred reconstruction  Shared VIDEO_TS files {action} for "
                          f"{len(record['inferred_destinations'])} discs. Original ownership unknown.")
        if audit.title_placement:
            matched = [r for r in audit.title_placement if "target" in r]
            changed = sum(r["target"] != r["proposed"] for r in matched)
            print(f"  Title placement  {len(matched)} confirmed by manager evidence, "
                  f"{changed} revised proposals, {len(audit.title_placement)-len(matched)} unconfirmed.")
        missing = len(coverage.get("missing_manager_folders", []))
        if missing:
            print(f"  Manager index unavailable for {count(missing, 'disc folder')}.")
    if audit.status == "unavailable":
        print("  File placement unknown. No title-set IFO or BUP indexes available.")
        return
    if audit.status == "unresolved":
        print("  Index audit unresolved. No files reorganized or indexes rebuilt.")
        return
    inferred = sum(m["match"] == "inferred" for m in audit.matches)
    missing = sum(len(m["missing_nav"]) for m in audit.matches)
    print(f"  Index matches  {len(audit.matches)-inferred:,} exact, {inferred:,} inferred, "
          + count(missing, "missing navigation block"))
    if audit.status == "misplaced":
        moved = sum(target.suffix == ".VOB" and target != source
                    for target, (source, _) in audit.plan.items())
        action = "Corrections proposed only"
        if copied:
            action = ("Corrections made in verified copies" if coverage["verified"]
                      else "Copy verification failed")
        print(f"  {action}  {count(moved, 'VOB name or location change')}, "
              + count(audit.index_repairs, "IFO/BUP rebuild"))
        if copied:
            print(f"  Organized copies  {len(audit.plan):,} files in {copied}")
    else:
        print("  No file organization or IFO/BUP corrections indicated.")


def metadata(titles, jobs, chapters):
    languages = sum(len(common_languages(group)) for _, group in jobs)
    palettes = sum(bool(palette(group)) for _, group in jobs)
    items = []
    if languages:
        items.append(count(languages, "language tag"))
    if palettes:
        items.append(count(palettes, "subtitle palette"))
    if chapters:
        authored = sum(len(t.authored.get("chapter_times", [])) for t in titles)
        fallback = sum("chapter_times" not in t.authored for t in titles)
        if authored:
            items.append(count(authored, "DVD chapter marker"))
        if fallback:
            items.append(count(fallback, "title boundary marker"))
    else:
        items.append("chapters off")
    if not languages and not palettes:
        items.append("no DVD language tags or subtitle palettes")
    return ", ".join(items)


def verification(results):
    damaged = sum(r["status"] == "damaged" for r in results)
    forced = sum(len(r["forced_mismatches"]) for r in results)
    packets = sum(sum(r["packets"]) for r in results)
    matches = all(r["checks"]["payload"] == "passed" for r in results)
    print(f"  Verification  {len(results)-damaged:,} passed, {damaged:,} damaged")
    if forced:
        print(f"  Warning  {count(forced, 'mismatch', 'mismatches')} accepted with --force")
    print(f"  Output  {packets:,} packets, counts and SHA-256 "
          + ("matched" if matches else "MISMATCH"))
    if any(r["pcm_sample_hashes"] for r in results):
        print("  DVD PCM repacked. Decoded sample hashes matched.")
    timing = [r["timing"] for r in results]
    worst = max(t["max_relative_error_ms"] for t in timing)
    state = "within tolerance"
    if any(r["checks"]["planned_timing"] == "incomplete" for r in results):
        state = "INCOMPLETE"
    elif any(r["checks"]["planned_timing"] != "passed" for r in results):
        state = "OUTSIDE TOLERANCE"
    print(f"  Timing  {worst:.3f} ms maximum measured change from plan ({state})")
    offsets = sum(r["checks"]["offset_warnings"] for r in results)
    if any(not r["checks"]["cadence_complete"] for r in results):
        print("  Source A/V cadence comparison incomplete or unavailable.")
    if offsets:
        print("  Review  " + count(offsets, "audio/video offset warning"))
    if not matches:
        print("  Review  Packet differences limit the audio/video timing comparison.")
    print("  " + decode_totals(e for r in results for e in r["decode_errors"]))


def decode_totals(events):
    counts = Counter(e["type"] for e in events)
    total = sum(counts.values())
    if not total:
        return "Decode check passed. No errors detected."
    details = ", ".join(f"{counts[k]:,} {k}" for k in sorted(counts))
    return f"Decode errors  {count(total, 'review point')} ({details})"


def console_messages(messages):
    positions = [i for i, item in enumerate(messages)
                 if isinstance(item, Finding) and item.stage == "decode"]
    messages = [str(item) for item in messages]
    if len(positions) <= 5:
        return messages
    omitted = set(positions[4:-1])
    result = []
    for i, message in enumerate(messages):
        if i == positions[4]:
            result.append(count(len(omitted), "decode location") + " omitted from the terminal.")
        if i not in omitted:
            result.append(message)
    return result


def remux_summary(audit, copied, paths, excluded, titles, jobs, chapters, notes, results=None):
    preview = results is None
    if preview:
        print("\nRun summary — dry run, no files written")
    else:
        duration = timestamp(round(sum(r["duration"] for r in results)*1000))
        print(f"\nRun summary — {count(len(results), 'MKV file')} created, {duration} total")
    used = sum(len(t.paths) for t in titles)
    print(f"  Source  {count(used, 'VOB')} in {count(len(titles), 'title')}, "
          f"{len(paths)-used:,} skipped, {excluded:,} excluded")
    organization(audit, copied)
    print("  " + ("Planned MKV metadata" if preview else "MKV metadata") + "  "
          + metadata(titles, jobs, chapters))
    ranges = sum(len(f["ranges"]) for t in titles for f in t.sectors)
    unresolved = sum(not t.accounting["reconciled"] for t in titles)
    print(f"  Source scan  {count(ranges, 'suspect sector range')}, "
          f"{count(unresolved, 'title')} with unreconciled bytes")
    steps = sum(t.accounting.get("clock_steps", 0) for t in titles)
    if steps:
        print(f"  Source clock  {count(steps, 'step')} of at least 20 ms")
    drift = [(i, e) for i, t in enumerate(titles, 1) for e in t.excursions]
    if drift:
        title, peak = max(drift, key=lambda pair: pair[1]["peak_ms"])
        print(f"  Source A/V drift  {count(len(drift), 'interval')}, peak {peak['peak_ms']:.1f} ms "
              f"on title {title}, track {peak['track']} at {peak['start_ms']/1000:.3f}–"
              f"{peak['end_ms']/1000:.3f}s into title ({peak['confidence']})")
    changes = Counter(c.kind for t in titles for c in t.clock_repairs)
    action = "planned" if preview else "applied"
    if changes:
        # ClockScan records each shared reset on every continuous stream.
        resets = sum(max(Counter(c.stream for c in t.clock_repairs if c.kind == "reset").values(),
                         default=0) for t in titles)
        print(f"  Clock corrections {action}  {count(resets, 'shared reset')}, "
              f"{count(changes['glitch'], 'glitch', 'glitches')}, {count(changes['overlap'], 'overlap')}")
    else:
        print(f"  No clock corrections {action}.")
    if preview:
        packets = sum(sum(t.packets) for t in titles)
        print(f"  Plan  {count(len(jobs), 'MKV file')}, {packets:,} source packets hashed. "
              "Output verification pending.")
    else:
        verification(results)
    print(f"  {count(len(notes), 'warning entry', 'warning entries')}. Original files unchanged.", flush=True)
