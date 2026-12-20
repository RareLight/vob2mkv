# Command reference

[Project overview](../README.md) · [Recovery](recovery.md) · [Verification](verification.md)

Run from the checkout or use the executable on your PATH.

```text
vob2mkv [collection] [output.mkv] [options]
vob2mkv existing.mkv [--report]
vob2mkv archive.sha256
```

## Inputs and outputs

The first argument defaults to the current directory. The output defaults
to `output.mkv` there or in the specified collection. When specifying a
custom name for the current directory, use `.` as the first argument.

```sh
./vob2mkv . "My video.mkv"
./vob2mkv "/path/to/Show" "Show.mkv"
./vob2mkv "/path/to/Show" "./Archive.mkv"
```

The second example writes inside `Show`. The third writes in the current
working directory because the output includes an explicit directory.
The destination directory must already exist and support hard links.
Choose a fresh name for the MKV, manifest and optional report. Paths with
a vertical bar, carriage return or newline cannot be used for VOB concatenation.

## Folder options

| Option | Effect |
| --- | --- |
| `--dry-run` | Preview grouping, stream IDs, corrections, destinations and disk estimates. Hash the input without writing files or prompting. |
| `--include-menus` | Include conventional `VIDEO_TS.VOB` and `VTS_nn_0.VOB` files as media. This affects MKV playback only. Organized copies always preserve surviving menus. Interactive navigation is not reproduced. |
| `--chapters` | Import reliable DVD chapter starts, falling back to one marker per title. Requires known durations. |
| `--split-titles` | Produce one numbered MKV per title. |
| `--report` | Add a detailed JSON report. Verification, the terminal summary and the checksum manifest are automatic for remuxes. |
| `--strict` | Stop on warnings, including duplicates, numbering gaps and detected A/V drift. Incompatible with `--recover`. |
| `--repair-clocks` | Correct supported timestamp errors while retaining the usual rejection of decoding defects. |
| `--recover` | Enable clock repair, skip unrecognizable inputs, split incompatible titles and allow reported decoder, AC-3 CRC or duration defects. |
| `--force` | With `--recover` only, accept reported packet count, hash or timing mismatches. The affected output is marked damaged. |
| `--help` | Show the built-in command reference. |

Recovery can skip an unrecognizable file after checking for MPEG packs
and streams. An interrupted probe, an I/O error reported by FFprobe or
an unexplained probe failure stops the run even with `--recover --force`.

## Join a multi-disc recording

For a recording arranged as `Show/Disc 1/VIDEO_TS` and
`Show/Disc 2/VIDEO_TS`, select `Show`. Run unrelated recordings separately.

```sh
./vob2mkv "/path/to/Show" --dry-run
./vob2mkv "/path/to/Show" --chapters --report "Performance.mkv"
```

Files in each directory come before its child directories. The search is
depth-first with natural numeric order, so `Disc 2` precedes `Disc 10`.
Hidden paths, symlinks and nested `organized` folders are skipped. Select
`organized` directly to use a previously corrected collection. Each folder
starts a new title. Inspect the order and any warnings about missing
numbers or duplicate files. Identical copies are retained.

Within one directory, the planner joins continuous VOB parts, including
fragments without independent timestamps. A repeated or backward start
or a gap of more than one second can start another title. Incompatible
stream parameters within a continuous title stop conversion.
The scanner accounts for the MPEG timestamp rollover and rechecks each group.

Joining requires compatible stream IDs, order, timing and media parameters.
DVD PCM tracks must have the same source bit depth across titles.
If the layouts differ, use `--split-titles` or let `--recover` split automatically.
The console identifies the first difference. FFmpeg matches streams by
position when joining, so DVD navigation data in a different position can
require a split even when the picture and sound formats match.
For example, `Performance.title-01.mkv` and `Performance.title-02.mkv` go
beside the respective title sources by default. A destination with a directory
keeps them together there. The collection gets one manifest and, if requested,
one report beside the requested base output.

## Choose a recovery mode

Start with the default unless you already know the recording is damaged.
Use [clock repair](recovery.md#internal-clock-resets) for timestamp failures.
A dry run cannot test a finished MKV. It may show an existing destination
that would prevent a real conversion.

When the audit proposes reorganization, preview checks whether `organized/`
already exists and includes every proposed copy in the disk estimate, even
menus excluded from the MKV. It lists optional shared manager copies without
accepting them. After any opt-ins, review the selected destinations and
updated copy size before confirming. A verified organized folder survives
a later remux failure.

Preview and execution both reject DVD PCM that needs packet clock filters,
including under forced recovery. A clean PCM track can still be repacked.
All split jobs are checked before staging any MKV.

Reserve `--recover --force` for a last-resort copy. Verification still runs.
Missing packets can invalidate later comparisons by packet number. The flag
cannot bypass ambiguous clock repairs, an independent shift in intact video,
a failed mux or decoder scan, a DVD PCM sample mismatch or an existing output.

## Exit status

| Code | Meaning |
| --- | --- |
| 0 | Completed, including dry runs, accepted recovery warnings and a declined or blocked organization prompt |
| 1 | Processing or verification failure |
| 2 | Invalid command-line arguments |
| 130 | Interrupted main command |

For automation, check the expected output and its [verification results](verification.md).
A zero status alone cannot tell you whether an MKV was created or whether it
contains damaged media. The main command prints warnings and errors to stderr.
