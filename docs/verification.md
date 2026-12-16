# Verification and reports

[Project overview](../README.md) · [Command reference](usage.md) · [Recovery](recovery.md)

A remux checks three things separately. Does the source appear complete?
Did its demuxed media survive the remux on the intended timeline? Does the
result decode? A recording can pass the second check and still contain
visible or audible damage.

## Read the terminal summary

Every remux ends with a **Run summary**, even without `--report`. It totals
the selected, skipped and excluded VOBs, titles, output files and duration
across the collection. A dry run shows proposed changes and leaves output
verification pending. If you decline organization, the summary identifies
the proposed changes and confirms that nothing was written.

The summary separates three kinds of findings.

- **Organization and metadata.** The index audit distinguishes exact and
  inferred matches, missing navigation blocks and unresolved placement.
  It counts VOB path changes and rebuilt IFO/BUP files in confirmed copies.
  The MKV metadata line lists imported language tags, subtitle palettes and
  chapter markers, including fallback title boundaries when applicable.
- **Source damage and repair.** Suspect sector ranges and unreconciled
  bytes describe the source. Clock corrections count a shared reset once
  across tracks. Glitches and overlaps count individual stream corrections.
- **Output verification.** Packet counts, SHA-256 checks, timing changes
  relative to the planned timeline and decoder findings are separate checks.
  A faithful copy can still contain damaged audio or video. Any mismatches
  accepted with `--force` are called out explicitly.

Checking an existing MKV shows decode totals only. Listening and video
copies summarize their own edits, excluding inherited archive diagnostics.
The summary goes to the terminal and creates no extra file.

## What gets verified

Before publishing, the tool checks Matroska format, track layout, duration
(within one second when known), requested chapter timestamps, imported
language tags and available subtitle palettes. It also attempts to decode
the audio and video. The JSON report contains per-output details under
`outputs` and the input evidence under `titles` and `index_audit`.

| Report field | Interpretation |
| --- | --- |
| `status` | `passed` or `damaged` for that MKV. Also inspect skipped inputs, source warnings and the audit. |
| `packets`, `source_packets` | Output and input packet counts in track order. |
| `source_hashes`, `output_hashes` | Per-track SHA-256 over the ordered binary packet digests. DVD PCM has a separate sample check. |
| `timing` | Number of packets compared, completeness, tolerance and maximum relative timestamp change. |
| `decode_errors` | Review points on the final timeline, including distinct messages for each location. |
| `forced_mismatches` | Differences explicitly accepted with `--recover --force`. |
| `sha256` | Hash of the whole MKV, also stored in the manifest. |

FFprobe generates missing presentation times for the planned source
timeline. The verifier applies clock corrections independently, then
compares every audio and video packet with the MKV. All tracks share one
allowed origin shift. The spread of timestamp differences must fit one
millisecond plus two 90 kHz ticks (about 1.022 ms). This measures changes
relative to the plan. It cannot tell whether the original recording was in sync.

Reports contain local paths and may reveal recording names. Review or
redact a separate copy before sharing. Editing a report listed in the
manifest will cause a checksum failure.

## Find decode errors in the finished video

When the normal decode check fails, the app automatically runs a second
pass to locate errors throughout the MKV. For example, a warning might read

```text
Warning: output.mkv: decode error near 00:07:11.998 (video stream 0, mpeg2video): end mismatch ...
```

Seek a couple of seconds before the displayed time. Times use the finished
file's playback position, including earlier discs and clock repairs. Each
split MKV has its own timeline. The time identifies the packet being decoded.
Picture reordering, error concealment and damage to reference frames can
affect what you see nearby. A decoder warning may have no visible effect.
Errors without a usable timestamp are marked `time unavailable`.

Messages for the same stream and millisecond share one review point. These
counts can differ from the number of visibly or audibly damaged frames.
For more than five points per MKV, the terminal shows the first four and
last location and totals all points by stream type. With `--report`, each output's
`decode_errors` list includes the distinct messages, stream, codec, time
in seconds and `HH:MM:SS.mmm`. Recovery and publication rules still apply.

To inspect an existing file without remuxing, pass the MKV itself.

```sh
./vob2mkv "/path/to/output.mkv"
./vob2mkv "/path/to/output.mkv" --report
```

This checks decoding only. It needs no original VOBs and cannot compare
source hashes or timing. The optional report goes to `output.errors.json`
beside the MKV. Existing files, including `output.report.json`, are preserved.
A completed inspection can return success with warnings. Check `decode_ok`
in the report to distinguish a clean decode.

## Source completeness and future integrity checks

Every folder remux inspects each selected VOB in 2,048-byte sectors before
writing the MKV. Use `--report` for the full evidence. The console summary
still appears during `--dry-run`.

- Each title’s `sector_scan` accounts for media, headers, padding, navigation,
  unknown bytes and unreadable structures. Ranges are zero-based and inclusive
  within a file. Repeated or zero-filled sectors warrant investigation.
- `completeness.raw_minus_demux` compares the scanner’s media bytes per MPEG
  stream against FFprobe’s packet sizes. A positive value suggests bytes
  absent from the demux. A negative value means the demux counted more.
  Damaged headers and nonstandard packing can affect either total. Equal
  counts cannot establish that every original scene survived.
- `source_bytes_reconciled` and the output verification status answer separate
  questions. Use `--strict` to stop on source warnings. For DVD LPCM the
  Matroska stream contains unpacked 16-bit or 24-bit PCM (20-bit is stored
  in 24 bits). Raw packet hashes may differ. The mandatory comparison uses
  canonical decoded PCM from both sides, recorded in `pcm_sample_hashes`.
  Unsupported clock filtering of repacked PCM stops the operation.
- Each output’s `timeline` combines decoder failures, source sector findings,
  clock repairs, joins, and timing warnings. Source sectors map approximately
  to the next located media packet. A null timestamp means that no reliable
  mapping exists. A forced packet mismatch disables ordinal mapping.
  `av_sync` records audio minus video start and end offsets, the change and
  join gaps in milliseconds. Review events flag a 20 ms source clock step
  or 80 ms of cumulative timing discrepancy or track offset. These are
  review thresholds. They cannot establish perceptual lip sync.
- Playback reports inherit the timeline from a sibling report with the
  matching archive SHA-256 and include their own edits. Keep the archive
  report beside the MKV. Split outputs may have only a collection report.

Every remux writes a SHA-256 manifest beside the requested output, even
without `--report`. It covers source DVD files, organized copies when used,
the MKVs and the requested report. A collection split uses one manifest.
Paths are relative to the manifest. Keep the relative folder structure,
store another copy of the manifest separately and recheck periodically.

```sh
./vob2mkv "/path/to/Show/Performance.sha256"
```

The check reads only the listed files and fails on missing or changed
entries. A checksum baseline cannot prove the original extraction was good.

## Publication and storage

The tool stages outputs beside their destinations. The remux space estimate
uses source size plus the greater of 2% or 1 MiB. Allow additional room for
organized copies, reports and temporary files. Space estimates cannot prevent
every disk failure.

The tool checks input identity, size and modification times before publishing
with hard links that refuse to overwrite existing paths. Ordinary failures
and interrupts clean staged files. An organized folder you already approved
can remain even if the remux fails. A hard kill, power loss or storage failure
may leave temporary files or some outputs. Inspect those files before retrying.
