"""Terminal summaries from the in-memory audit, scan and verification results."""
from collections import Counter
import shutil
import sys
import textwrap

from .authored import common_languages, palette
from .diagnostics import timestamp
from .findings import Finding


def count(n, noun, plural=None):
    return f"{n:,} {noun if n == 1 else plural or noun + 's'}"


def columns():
    # Leave redirected output as one logical row per line for logs and scripts.
    return shutil.get_terminal_size().columns if sys.stdout.isatty() else None


def heading(message):
    title = "Run summary — " + message
    width = columns() or len(title)
    print("\n" + textwrap.fill(title, width=width, break_on_hyphens=False))
    print("─" * min(len(title), width))


def section(label):
    print(f"\n{label}")


def row(label, value):
    width = columns()
    label_width = 25
    prefix = f"  {label:>{label_width}}  "
    if width is None:
        print(prefix + value)
        return
    if width < 64 or len(label) > label_width:
        print("  " + label)
        prefix = "    "
    print(textwrap.fill(value, width=max(width, len(prefix) + 1),
                        initial_indent=prefix, subsequent_indent=" " * len(prefix),
                        replace_whitespace=False, break_on_hyphens=False))


def organization(audit, copied):
    section("DVD files and indexes")
    coverage = audit.organization
    if coverage:
        total = coverage["source_files"]
        manager_count = count(coverage["manager_files"], "manager file")
        if coverage["verified"]:
            row("Organization verified", f"{coverage['covered_files']}/{total} source files "
                  f"preserved, including {manager_count}. All copy hashes matched.")
        elif audit.plan:
            row("DVD inventory", f"{coverage['covered_files']}/{total} source files accounted for, "
                  f"including {manager_count}. No copy verified.")
        else:
            row("DVD inventory", f"{total} source files, {manager_count}. File coverage unverified.")
        if audit.managers:
            states = Counter(r["status"] for r in audit.managers)
            row("Disc managers", ", ".join(f"{n} {s}" for s,n in sorted(states.items())))
            for record in audit.managers:
                if "inferred_destinations" in record:
                    action = "copied" if copied else "proposed"
                    row("Inferred reconstruction", f"Shared VIDEO_TS files {action} for "
                          f"{len(record['inferred_destinations'])} discs. Original ownership unknown.")
        if audit.title_placement:
            matched = [r for r in audit.title_placement if "target" in r]
            changed = sum(r["target"] != r["proposed"] for r in matched)
            row("Title placement", f"{len(matched)} of {len(audit.title_placement)} assessed "
                f"placements confirmed, {changed} revised.")
        missing = len(coverage.get("missing_manager_folders", []))
        if missing:
            row("Manager index", f"Unavailable for {count(missing, 'disc folder')}.")
    if audit.status == "unavailable":
        row("Index audit unavailable", "File placement unknown. No title-set IFO or BUP indexes available.")
        return
    inferred = sum(m["match"] == "inferred" for m in audit.matches)
    missing = sum(len(m["missing_nav"]) for m in audit.matches)
    if audit.matches:
        detail = f"{len(audit.matches)-inferred:,} exact, {inferred:,} inferred"
        if missing:
            detail += ", " + count(missing, "missing navigation block")
        row("VOB index matches", detail)
    if audit.status == "unresolved":
        row("Index audit unresolved", "No files reorganized or indexes rebuilt.")
        section("Why the index audit stopped")
        for i, reason in enumerate(audit.blockers, 1):
            prefix = f"  {i}. "
            width = columns()
            print(textwrap.fill(reason, width=width, initial_indent=prefix,
                                subsequent_indent=" " * len(prefix), break_on_hyphens=False,
                                replace_whitespace=False) if width else prefix + reason)
        print("  Check playback order before relying on filenames.")
        return
    if audit.status == "misplaced":
        moved = sum(target.suffix == ".VOB" and target != source
                    for target, (source, _) in audit.plan.items())
        action = "Corrections proposed only"
        if copied:
            action = ("Corrections made in verified copies" if coverage["verified"]
                      else "Copy verification failed")
        row(action, f"{count(moved, 'VOB name or location change')}, "
              + count(audit.index_repairs, "IFO/BUP rebuild"))
        if copied:
            row("Organized copies", f"{len(audit.plan):,} files in {copied}")
    else:
        row("Index audit", f"{audit.status.capitalize()}. No file organization or IFO/BUP corrections indicated.")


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
    row("Verification", f"{len(results)-damaged:,} passed, {damaged:,} damaged")
    if forced:
        row("Warning", f"{count(forced, 'mismatch', 'mismatches')} accepted with --force")
    row("Output", f"{packets:,} packets, counts and SHA-256 "
          + ("matched" if matches else "MISMATCH"))
    if any(r["pcm_sample_hashes"] for r in results):
        row("DVD PCM", "Repacked. Decoded sample hashes matched.")
    timing = [r["timing"] for r in results]
    worst = max(t["max_relative_error_ms"] for t in timing)
    state = "within tolerance"
    if any(r["checks"]["planned_timing"] == "incomplete" for r in results):
        state = "INCOMPLETE"
    elif any(r["checks"]["planned_timing"] != "passed" for r in results):
        state = "OUTSIDE TOLERANCE"
    row("Timing", f"{worst:.3f} ms maximum measured change from plan ({state})")
    offsets = sum(r["checks"]["offset_warnings"] for r in results)
    if any(not r["checks"]["cadence_complete"] for r in results):
        row("Source A/V cadence", "Comparison incomplete or unavailable.")
    if offsets:
        row("Review", count(offsets, "audio/video offset warning"))
    if not matches:
        row("Review", "Packet differences limit the audio/video timing comparison.")
    row("Decoding", decode_totals(e for r in results for e in r["decode_errors"]))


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
        heading("dry run, no files written")
    else:
        duration = timestamp(round(sum(r["duration"] for r in results)*1000))
        heading(f"{count(len(results), 'MKV file')} created, {duration} total")
    used = sum(len(t.paths) for t in titles)
    row("Source", f"{count(used, 'VOB')} in {count(len(titles), 'title')}, "
          f"{len(paths)-used:,} skipped, {excluded:,} excluded")
    organization(audit, copied)
    section("Media and timing")
    row("Planned MKV metadata" if preview else "MKV metadata", metadata(titles, jobs, chapters))
    ranges = sum(len(f["ranges"]) for t in titles for f in t.sectors)
    unresolved = sum(not t.accounting["reconciled"] for t in titles)
    row("VOBs scanned", f"{count(ranges, 'suspect sector range')}, "
          f"{count(unresolved, 'title')} with unreconciled bytes")
    steps = sum(t.accounting.get("clock_steps", 0) for t in titles)
    if steps:
        row("Source clock", f"{count(steps, 'step')} of at least 20 ms")
    drift = [(i, e) for i, t in enumerate(titles, 1) for e in t.excursions]
    if drift:
        title, peak = max(drift, key=lambda pair: pair[1]["peak_ms"])
        row("Source A/V drift", f"{count(len(drift), 'interval')}, peak {peak['peak_ms']:.1f} ms "
              f"on title {title}, track {peak['track']} at {timestamp(round(peak['start_ms']))}–"
              f"{timestamp(round(peak['end_ms']))} into title ({peak['confidence']} confidence)")
    changes = Counter(c.kind for t in titles for c in t.clock_repairs)
    action = "planned" if preview else "applied"
    if changes:
        # ClockScan records each shared reset on every continuous stream.
        resets = sum(max(Counter(c.stream for c in t.clock_repairs if c.kind == "reset").values(),
                         default=0) for t in titles)
        row(f"Clock corrections {action}", f"{count(resets, 'shared reset')}, "
              f"{count(changes['glitch'], 'glitch', 'glitches')}, {count(changes['overlap'], 'overlap')}")
    else:
        row("Clock repair", f"No clock corrections {action}.")
    section("Planned output" if preview else "Output checks")
    if preview:
        packets = sum(sum(t.packets) for t in titles)
        row("Plan", f"{count(len(jobs), 'MKV file')}, {packets:,} source packets hashed. "
              "Output verification pending.")
    else:
        verification(results)
    if len(jobs) > 1:
        for note in notes:
            if isinstance(note, Finding) and note.category == "layout_split":
                row("Reason for split", note.message)
        for i, (dest, group) in enumerate(jobs, 1):
            row(f"Title {i}", f"{dest.name} ({group[0].reason})")
    print(f"\n{count(len(notes), 'warning entry', 'warning entries')}. Original files unchanged.", flush=True)
