# Implementation checks

Local synthetic validation for the [implementation plan](superpowers/plans/2026-12-16-dvd-reconstruction-refactor.md).
Use the release checklist for real-media validation.

## A — Reference

At f9cf1c4 on macOS with Python 3.9.6 and FFmpeg and FFprobe 9.1, all
110 original tests passed in 44 s. The expanded reference passed 9 DVD
and 70 media tests in a temporary path with spaces. Independent red cases
reproduced a false split in an 800–5000 ms drift interval at 1600 ms,
a successful dry run for unsupported PCM reset repair and missing timeline
events for both split report locations.

Raw AST function spans and conditional counts (lines / If nodes) were
cli.run 172 / 25, indexes.audit 190 / 29, managers.plan_managers 114 / 26,
verification.verify 107 / 24, playback.prepare 117 / 10 and convert 113 / 17.
The mixed-disc path checks coverage in both indexes and managers. The CLI
and verifier share acceptance decisions, and playback mixes alignment,
assessment and rendering in prepare. Keep independent verification while
removing duplicated decisions. No compatibility adapters added.

Fresh processes audited 2, 8 and 32 discs of 48 sectors each with four
NAV blocks, either distinct or identical. At 32 discs, unique maps passed
in 17 ms and repeated maps remained unresolved in 14 ms, both under 23 MiB
peak RSS. Mono audio with 10,000 frames of 1,536 samples and every 100th
or second frame absent took 0.09 / 0.46 s, under 25 MiB RSS and 176 MiB
of logical PCM storage. Reading sibling reports with 32 / 512 MiB of
unrelated 1 KiB JSON strings took 0.05 / 0.91 s at 128 / 1736 MiB RSS.
These are comparisons for this machine, not release thresholds.

## B — Corrected reference

Project checks and all 117 tests passed. The three original failures now
pass, including forced preview and split jobs. Equal timestamps are grouped
once, capability checks have one owner, and conflicting candidate reports
leave local edits intact. Lookup uses specific names and checksums. Whole
report decoding remains an open resource issue for stage G.

## C — Media and recovery policy

Project checks and 123 tests passed, including timing replay, subtitle reset
rejection, malformed packets, simultaneous changes, PCM preview and the
mixed failure matrix. Each packet is transient. The detector publishes
corrections only after successful validation. Required scans and integrity
checks still raise before acceptance. The verifier keeps its public result
dictionary to avoid duplicating the report model. Packet parsing and the
clock plan now have independent tests.

## D — DVD parity

Project checks and 129 tests passed. Both import orders work. The matcher
retains global NAV candidates and one sector coverage calculation. Manager
decisions no longer edit the caller's groups. Tests cover omitted or extra
files, unsafe paths, copy hashes and nine sources with nine or twelve targets.
No layout eligibility change at this checkpoint.

## E — Archive workflow

Project checks and 130 tests passed. The CLI owns consent and mode selection.
Archive planning owns job eligibility, inventory and expected hashes. The
executor consumes those same job records. Projected sharing uses the first
approved menu target. Rechecked collisions, PCM rejection, changed inputs
and failed report publication with the new execution boundary.

## F — Independent placement and sharing

Project checks and 139 tests passed. Adding a complete self-contained disc
no longer changes the mixed pair's destinations. External exact matches,
competing slot claims and incomplete coverage still block publication.
The global solver agreed with exhaustive enumeration through four slots.
Nested parent offers changed from zero to one as intended. Two eligible
parents can receive different answers. A fresh audit of an approved shared
collection proposes no further copy. These are synthetic results only.

## I — Independent donor check

This task depends on A and C and ran while the report benchmark was in
progress. Four focused tests passed. Reversing donors produced identical
reconstructed bytes. An unrelated donor, unknown payload, conflicting
intact blocks or a disagreeing partial tail still prevents an unsafe
replacement. Sector parsing remains once per block and no pass was added.

## G — Streaming reports

The standard JSON reader retained the document and parsed objects. The
approved [ijson 3.4.0.post0](https://pypi.org/project/ijson/3.4.0.post0/)
release supports Python 3.9, carries BSD-3-Clause and ISC licensing and
has a native macOS wheel for the test environment. It is imported only
for inheritance. Revisit this pin when updating the Python floor. No custom
JSON tokenizer was needed. A parser-only trial with unrelated strings used
17 MiB at both sizes. The first safe output is available only after EOF.

The 45 focused tests passed, including malformed tails, unknown positions,
Unicode, split identities and sibling histories. On generated timelines of
roughly 32 / 512 MiB, Python peak RSS was 20.64 / 20.59 MiB. Read and merge
took 0.21 / 3.00 s, writing took 0.04 / 0.65 s and SQLite used 32 / 515 MiB.
Memory depends on individual event and token size. Scratch grows with event
data. The fragmented-sector test peaked below 25 MiB with and without JSON.

## H — Playback integrity

47 alignment tests, 25 renderer tests and 49 integrated playback, folder
and stabilization tests passed. The sample ledger is separate from the
decoder. Fade, mute, interpolation, blend and smoothing reports use
half-open sample positions. Replay and exterior float samples were
checked on synthetic cases. Both bit depths passed per-run FLAC checks.
A generated subtitle track passed copied payload, timestamp and codec
private-data checks. Perceived quality still needs human review.
