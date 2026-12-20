# DVD recovery

[Project overview](../README.md) · [Command reference](usage.md) · [Playback copies](playback.md)

Start with the surviving files. Preserve their names, paths and contents.
If possible, keep a separate backup. A new checksum can detect later changes
but cannot establish whether the extraction was complete.

## Choose a starting point

| Symptom | First step |
| --- | --- |
| A DVD reader rejects the folder | Preview the VOBs with `--dry-run`. A linear recording can often be read without working indexes. |
| Missing scenes, repeated content or files with copy suffixes | [Audit the parent folder](#check-for-mixed-or-misnamed-vobs) for swapped files or an incomplete set. |
| Playback order depends on the DVD menu | [Inspect available program chains](#authored-chapters-languages-and-angles) before joining. |
| Internal clock reset or a sudden timing jump | [Preview clock repair](#internal-clock-resets) with `--recover --dry-run`. |
| Zero-filled or truncated sections | [Compare other extractions](#recover-from-alternate-extractions) of the same VOB if available. |
| Pops, blocks or frozen video | [Locate the decoder errors](verification.md#find-decode-errors-in-the-finished-video) and try a [separate playback copy](playback.md). |

## Check for mixed or misnamed VOBs

Each run checks title-set indexes in the supplied directory and its
subdirectories, excluding hidden paths, symbolic links and previously created
`organized` folders. Extracted recordings often lack index files.
The audit reports `unavailable` and proceeds with the VOB scan. A passing audit
requires no interaction. The JSON report records the result, issues, matched
sector ranges, NAV block counts and SHA-256 digests for matched VOB files.

```sh
./vob2mkv "/path/to/collection" --dry-run
./vob2mkv "/path/to/collection" --report
```

If the audit finds a unique correction, it displays the plan and asks
`Reorganize files? (Y)es / (N)o [N]`. Enter `Y` or `yes` to create verified
copies in `organized` inside the input directory. Originals remain untouched.
Declining, an empty reply, end of input or an existing destination stops
before remuxing misplaced files. Dry runs preview the proposed order using
the original files and never prompt or copy files.

With `--strict --dry-run`, a proposed rename or copy based on an exact
match still lets the tool scan the planned order. Index warnings stop
both strict preview and execution before any copy prompt. These include
inferred matches, invalid title-set indexes and uncertain ownership of
shared manager files. Review the evidence without `--strict` to see the
proposed organization.

After confirmation the app remuxes only the verified copies, including all
their subfolders. The combined output still goes in the original collection.
You can also select an existing `organized` folder directly as input.
An unresolved audit warns and skips reorganization. The run summary lists
the blocking evidence under **Why the index audit stopped**, including when
`--strict` stops the run. Check the following before trusting filename order.

- **Gap.** The index describes sectors that no matched VOB covers. Use the
  neighboring paths, inclusive sector range and byte count to look for another
  extracted copy. A suggested filename comes from the sequence of adjacent
  names. Confirm any candidate by rerunning `--dry-run` on a working copy.
  A matching name or size alone cannot establish ownership.
- **Overlap.** Two matched files claim some of the same sectors. Compare
  their contents and keep both originals until you know why they overlap.
- **Competing matches or conflicting indexes.** Check the listed IFO and
  BUP files against their original folders. Several discs can share the
  same navigation pattern. Renaming a VOB cannot resolve identical maps.

A clean sector scan covers only the files that were read. It cannot rule
out an absent part. Clock repair cannot reconstruct missing footage.

The audit pairs byte-identical title-set IFOs and BUPs across folders and
matches embedded NAV sector numbers and positions against all menu and title
address maps. The initial proposal keeps intact VOB sets together. For scattered parts the
proposal uses the index folder. If the index copies are also split, the
start of the title can help identify one of their folders. Disc managers
can refine this proposal. Check the proposed order before agreeing. Sector maps cannot establish the intended act names.

The audit requires aligned sectors, at least three consistent NAV blocks
per VOB, a unique assignment and full coverage without gaps or overlaps.
An inferred match requires at least 32 expected NAV blocks,
at least 98% of them present, no unexpected addresses
and no competing map sharing a majority of the evidence. A match is labeled
`inferred` in the audit and lists every missing address. Inference alone never
triggers a copy. Review the proposed filenames before consenting to any change.
A surviving title-set index can supply a missing or damaged counterpart.
Unresolved index conflicts stop organization.

An IFO describes the cell boundaries and starting sectors of video object
units. Two fields in each valid navigation pack give its original sector.
Subtracting the pack's position in the file gives the file's starting sector
even if the file begins mid-unit. This is evidence of placement only. Files
with matching maps may still contain damaged pictures or sound. See the
[IFO address tables](https://dvd.sourceforge.net/dvdinfo/ifo.html) and
[DSI packet layout](https://dvd.sourceforge.net/dvdinfo/dsi_pkt.html).

## Disc manager files

An approved copy includes every discovered DVD VOB, IFO and BUP, including
`VIDEO_TS.IFO` (disc navigation), `VIDEO_TS.BUP` (its backup) and
`VIDEO_TS.VOB` (menu footage) when present. Only exact manager names are
special, ignoring capitalization. A file such as `VIDEO_TS.1.VOB` still
needs a title-set match. Use `--include-menus` only if you want menu
footage in the MKV as well.

The audit compares the [manager title table](https://dvd.sourceforge.net/dvdinfo/ifo_vmg.html)
with the proposed title-set numbers, title references and chapter counts.
It also checks menu length and navigation addresses when the manager
provides a map. Very short manager menus can have a single navigation pack.

- A manager group can move when only one disc matches the available
  evidence. An identical stray backup can rejoin its uniquely matched pair.
- If multiple discs fit, the organizer preserves the manager files at their
  original relative location and reports the uncertainty. For example,
  a shared parent folder can retain one unassigned manager group above two
  disc folders. A narrow exception requires [separate consent](#shared-managers).
- A verified counterpart can replace an invalid or missing IFO or BUP in
  the copy. Replaced index bytes are kept separately at
  `organized/.originals/<original relative path>`. Keep this hidden directory
  when moving the archive. Missing menu footage cannot be recreated.
- Conflicting usable indexes, inconsistent menu maps or competing targets
  prevent organization. A loose `VIDEO_TS.VOB` with no manager index or
  title set in its folder blocks reorganization when the audit proposes
  changes anywhere in the collection. Review the source layout before proceeding.

### Shared managers

Sometimes a parent folder has the only `VIDEO_TS.*` files for several
recordings. Run `vob2mkv /path/to/collection --dry-run` to see whether
the manager qualifies. A normal run asks separately whether to copy it
into each listed disc folder. **No** (the default) keeps the shared files
in their original relative location. **Yes** proposes one set per disc
inside `organized/`, with no extra set at its root. The usual organization
confirmation still comes before writing any copies.

This is an **inferred reconstruction**. Matching indexes cannot prove who
owned a menu or whether its pictures and labels suit each recording. Review
each disc before relying on it. Keep the source files.

The offer requires an identical IFO/BUP pair, exact VOB matches and a
single title in one title set in each candidate disc beneath the parent,
including nested `VIDEO_TS` folders. All candidate discs
must match the manager's chapters, program information and stream attributes.
The audit checks direct [navigation commands](https://dvd.sourceforge.net/dvdinfo/vmi.html)
and their title and menu targets without running them. It supports simple
first-play and single-language manager chains with pre-commands only.
Manager buttons, unsupported commands, missing targets and overlapping
claims disable the offer. An independently verified disc with its own
manager can stay alongside the group. Separate groups get independent
yes/no choices, followed by one confirmation for the entire collection.
A blocking conflict anywhere prevents copying. DVD player behavior
remains unverified.

Every copy gets a SHA-256 check. With `--include-menus`, the shared menu
enters the remux once during reconstruction. A later run directly on the
organized folders treats identical menus as ordinary duplicate inputs.

### Using disc managers to place mixed title sets

Two recordings may both be named `VTS_01`. Once each VOB has a unique
navigation match, the organizer can use the managers to identify which
folder and title-set number belong to each group of VOBs and indexes.

The [manager tables](https://dvd.sourceforge.net/dvdinfo/ifo_vmg.html)
give title references, chapters, angle counts and playback flags. The audit
checks them against the chapter and program chains in each title set,
including cell boundaries in its navigation map. It compares menu and title
video, audio and subtitle descriptors when a manager has an attribute table.
The distance to the next title set on the same disc limits the size of
the preceding set. Padding is possible, and there is no such limit for
the last set. A start sector alone cannot identify a disc.

A revised placement requires a complete one-to-one match across the
collection. A missing program chain, a gap in the footage or two equally
plausible assignments cannot justify moving a title set. If two intact
disc folders disagree with their managers, either the managers or the
recordings could have been swapped. In that case the organizer withholds
the copy plan. A shared manager above several discs can still be preserved
without assigning it to a specific recording.

The summary reports how many source files the plan covers and whether
all copies passed SHA-256 verification. These checks cannot establish that
a missing file was ever extracted or that the folder will play as an
authored DVD. Existing `organized/` folders are never updated in place.

## Internal clock resets

If a scan stops with `internal clock reset on stream 2` or another stream
number, inspect the proposed repairs first. Use the directory containing
the VOB files and choose a new output name.

```sh
./vob2mkv "/path/to/VIDEO_TS" --recover --dry-run
./vob2mkv "/path/to/VIDEO_TS" --recover --report "Recovered.mkv"
```

Use `--repair-clocks` alone if you want clock repair with the default
rejection of decode errors. The `--recover` option already includes clock
repair. No correction filter runs on a clean timeline. Read the report and
check playback around edits. Your FFmpeg build needs the `setts` bitstream
filter when corrections are applied.
Timing changes affect the MKV only. They cannot restore damaged pictures
or audio samples. Even a perfect packet hash match can include source damage.

The scan looks at decode timestamps separately for each track. A jump of
more than one second that quickly returns to the original cadence can be
an isolated glitch. When presentation cadence survives a damaged decode clock, only
the decode timestamps are corrected. An inconsistent return from a
decode-only repair stops the operation, including with `--force`. For short MPEG-2
video overlaps, the tool adjusts local frame spacing to return to the source
clock. A sustained backward reset must agree across audio and video tracks.
The tool applies a common offset and updates the duration for the next title
and chapters. It stops on unmatched resets, unexplained large forward gaps
or sustained resets with subtitles. Strict mode rejects repair warnings.

The report lists corrections by input stream and zero-based packet range
within each title. Offsets are in 90,000 ticks per second. All modes retain
flagged packets for verification.

## Authored chapters, languages and angles

With `--chapters`, a matched complete title set with a unique linear program
chain can supply original chapter starts. The first timestamped video packet
at or after each chapter sector places the marker on the repaired timeline.
A chain with stills, cell commands, interleaving or unsupported ordering
cannot supply automatic markers. Missing, ambiguous or unusable data
falls back to inferred titles. A shared
track language is written when the IFO mappings agree. A common usable
subtitle palette is embedded as VobSub private data and checked after muxing.
Different palettes may require `--split-titles`.

For deliberate selection, list the program chains in a folder with one
exactly matched title set. Run these commands from the checkout.
The example assumes the first chain has a second angle. Use angle 1 for
a recording with no angle blocks.

```sh
python3 -m dvd_remux.program "/path/to/Disc 1"
python3 -m dvd_remux.program "/path/to/Disc 1" --pgc 1 --angle 2 --dry-run
python3 -m dvd_remux.program "/path/to/Disc 1" --pgc 1 --angle 2
./vob2mkv "/path/to/Disc 1/.program-1-angle-2" --recover --report
```

Program chains and angles start at 1. The extraction writes selected sectors
in program order, a ledger and a manifest in a new hidden directory. The last
command remuxes the extracted VOB. Allow space for both files.

The program chain and sector map come from the same audited index. Within an
interleaved angle block, each navigation unit examined must identify a unique
cell in that block and fit its sector range. An unexplained ID stops preview
and extraction. The tool rechecks the DVD inventory before publishing.
It does not execute DVD menu logic. Random playback, cell commands, stills
and uncertain interleaving are rejected. The selected VOB has no newly
authored IFO.

This is a limited selection tool. Real multi-angle and branching material
needs manual review. See the [program chain layout](https://dvd.sourceforge.net/dvdinfo/pgc.html)
for details of the source tables.

## Recover from alternate extractions

Supply corresponding versions of the **same VOB part** in the same sector
alignment. Run from the checkout. The first file is the base. A preview writes nothing.

```sh
python3 -m dvd_remux.rebuild "/copy A/VTS_01_2.VOB" "/copy B/VTS_01_2.VOB" --dry-run
python3 -m dvd_remux.rebuild "/copy A/VTS_01_2.VOB" "/copy B/VTS_01_2.VOB"
```

The tool requires at least 16 sectors, eight distinct matching media sectors,
matches in at least three of four quarters of the common span and no more than 1%
conflicting plausible sectors (one sector minimum tolerance). A bad sector
or truncated tail is filled only from one uncontradicted structurally
readable value. Conflicting plausible data stays unchanged and is reported.
A surviving partial sector in any copy can veto a replacement if its
prefix disagrees. The ledger lists donor indices in command order, starting
with the base at zero. It reports the proposed size in `output_bytes` and
bytes added beyond the base in `extension_bytes`.
If a missing tail cannot be filled safely the operation stops. The tool
checks the base and donor files for changes across comparison, confirmation
and publication. After a `yes` response it repeats the comparison and verifies a copy inside
`.reconstructed` beside the base. Review the ledger, then assemble a separate
working folder with the reconstructed part and its unchanged siblings.
Automatic recursion skips hidden derivatives. No tool can restore bytes
that are missing from every surviving copy.
