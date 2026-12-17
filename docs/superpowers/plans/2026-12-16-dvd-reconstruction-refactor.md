# Unified vob2mkv implementation plan

[Development](../../development.md) · [Recovery](../../recovery.md) · [Verification](../../verification.md) · [Playback](../../playback.md) · [Release checks](../../release.md)

**Status** — Implementation and qualification against `f9cf1c4`, 2026-12-16.
See [stage results and remaining validation](../../implementation-checks.md).
The original task checklists below describe the agreed scope. Use the
stage record for outcomes and exceptions. Manual playback review remains open.

**Goal** — Give users a trustworthy preview, preserve every recoverable source
and distinguish existing damage, planned edits, observed output changes and
verified results across archival and playback operations.

**Architecture** — Read evidence once where practical. Derive explicit plans
from it, validate choices before execution, then check the actual products
independently. Use the same results for the terminal, optional report and
publication decision. Keep format-specific algorithms local to their domain.

**Stack** — Python 3.9+, standard library including SQLite, `unittest`,
FFmpeg and FFprobe. Stage G adds ijson for report inheritance. Current contracts are defined by the
[command reference](../../usage.md), [index audit](../../recovery.md#check-for-mixed-or-misnamed-vobs),
[verification guide](../../verification.md) and [playback guide](../../playback.md).
New types, functions and test names in this plan are proposed interfaces.

## Order of operations

| Stage | Tasks | Depends on | Exit condition |
| --- | --- | --- | --- |
| [A · Establish the reference](#stage-a) | 1 | Current tree | Reproducible fixtures and measurements for all workflows |
| [B · Correct the three known defects](#stage-b) | 2–4 | 1 | Three separate regression fixes and an updated reference |
| [C · Define media evidence and policy](#stage-c) | 5–8 | B | Clock and verification results agree with the corrected reference |
| [D · Separate DVD evidence and copying](#stage-d) | 9–12 | B, findings from 6 | Existing reconstruction decisions and the new plan agree |
| [E · Integrate the CLI](#stage-e) | 13 | C and D | One validated media plan serves preview and execution |
| [F · Expand DVD layouts](#stage-f) | 14–16 | E | Independent groups and sharing work without weakening ambiguity checks |
| [G · Carry findings through reports](#stage-g) | 17 | 4, 6, 8, 13, 16 | Feasibility reviewed first, then bounded inheritance and timeline parity demonstrated |
| [H · Separate playback repair decisions](#stage-h) | 18–20 | 5, 6, 17 | Independently verified audio edits, encoded samples and video derivatives |
| [I · Isolate donor eligibility](#stage-i) | 21 | 1, 6 | Donor order cannot change recovered bytes or hide conflicts |
| [J · Qualify the integrated result](#stage-j) | 22 | All previous stages | End-to-end compatibility, safety and resource checks recorded |

**Rationale** — Tasks 2–4 can land independently. Fix them before
extracting shared logic so later comparisons use the corrected behavior.
The DVD readers can be reviewed independently of clock work. Finish both
sets of interfaces before restructuring `cli.run`, which consumes them.
Keep changed folder eligibility behind the parity check in task 13 so a new
offer can be attributed to a specific decision rule. Stabilize report identity
and playback origins before changing audio rendering. Task 21 is independent
after task 6 and can move earlier without delaying the archive workflow.
Task 17 starts with a feasibility decision. The sample and alignment checks
in task 18 precede the renderer split in task 19. If report storage is
blocked, tasks 18–19 can proceed on the existing timeline contract. Final
derivative integration and qualification still require the report checks.

**Mapping from the original plan** — Original task 1 becomes the expanded
task 1. Original tasks 2–5 become 9–12, and 6–8 become 14–16. Task 22
absorbs their release checks. The earlier tests and safety requirements remain in scope.
Implementation order describes development work. At runtime, DVD discovery
and any approved organization still precede media analysis.

**Working agreement** — Implement one task per reviewable change. Run its
named tests before and after editing. For fixes, demonstrate the stated failure
on the preceding revision. For extractions, first characterize working behavior
and compare old and new results without keeping two production paths. Commit
each passing checkpoint locally with its tests and relevant guide changes.
Keep implementation, publication and release decisions separate. For agentic
execution, follow `superpowers:executing-plans` if available, or
`superpowers:subagent-driven-development` if delegation is authorized.

### Required review after each stage

- [ ] Before advancing from **each** stage A–J, record the revision, tests,
  results, outstanding risks and the evidence for its exit condition above.
  Compare against the previous checkpoint and the appropriate reference
  (A for original behavior, B for corrected behavior, F for approved layouts).
  Identify each changed decision and its justification. Recheck the affected
  failure paths, determinism, provenance and resource use.
- [ ] Review the complexity measurements from task 1 for the affected paths.
  Name the owner of each decision and the duplication, conversion hazard or
  concrete defect removed. Simplify or drop abstractions that add work without
  a demonstrated benefit. Resolve regressions before dependent work proceeds.
  Record any deferred requirement as open. Independent work can continue
  without declaring the blocked stage complete.


## Global constraints

- Work from extracted folders. No disc, ISO, network lookup or re-rip is required.
- Preserve originals and every discovered DVD file, including menus, damaged
  index bytes and duplicates. Never overwrite an existing destination.
- Retain recursive discovery, natural playback order, existing exclusions,
  origin-relative outputs, automatic audit, automatic verification and optional JSON.
- Preserve the current default, `--strict`, `--recover` and `--force` behavior.
  No flag authorizes guessing file placement or bypassing copy checks.
- Preserve MKV selection, packet and timing checks, clock repair, chapter
  fallback and language and palette handling. Use the corrected reference for media parity.
- Keep CLI options and report keys compatible. Use additive fields only.
  No new configuration, probabilistic scores or navigation interpreter.
  Use the standard library by default. See task 17 for the explicit review
  required before adopting any additional dependency.
- Keep private paths, hashes and media out of the repository. Use temporary
  synthetic fixtures. Record optional real-media observations separately.

### Invariants to test throughout

- **Determinism** — Vary directory enumeration, dictionary insertion, donor
  order, temporary roots and unrelated files. Compare by stable relative
  identity on Linux and macOS. Preserve natural title, track and playback
  order and existing tie safeguards. Sorting cannot resolve ambiguity.
- **Repeatability** — Rebuild plans from the same facts and choices with
  fresh state. Check completed organized collections for repeated correction
  offers, corrected time grids for repeated resets and audio plans for
  identical decisions. Never overwrite outputs to test repeatability.
- **Provenance** — Trace observed evidence, reason, proposed decision, user
  choice where relevant, actual action and independent result. Retain the
  affected source, target, track or interval as applicable. Represent refused,
  withheld, pending and failed steps honestly. Aggregate the same facts in
  the terminal even without JSON. Keep detailed links in the applicable
  report when written.


## Review focus

1. A competing structural match in a different folder can disprove a seemingly unique local match (tasks 10 and 14).
2. A valid manager for a sibling recording must not invalidate a separate, unambiguous offer (tasks 14 and 15).
3. Two identical-looking discs can have indistinguishable maps or swapped intact groups. Preserve the ambiguity (tasks 10 and 14).
4. One manager source can produce several verified targets and only one selected menu in the current remux (tasks 12 and 15).
5. An input or excluded menu can change after confirmation. A stale plan must never produce a successful verification claim (tasks 12 and 16).
6. Coincident changes, missing timestamps and fractional clocks can misstate drift or invalidate a plan (tasks 2, 3, 5 and 7).
7. Split outputs and large inherited reports can lose, misattribute or duplicate review locations (tasks 4, 17 and 20).
8. Failed scans, forced mismatches and real source damage require different outcomes (tasks 6 and 8).
9. A plausible tolerant decode can preserve speech. Verify interventions at sample boundaries (tasks 18–20).
10. A usable local sector cannot qualify an unrelated donor (task 21).

## Decision rules

### Separate the questions

| Question | Evidence and decision |
| --- | --- |
| Which files exist? | Keep a record per relative path with the original file identity. A matching digest establishes equal bytes. Two physical paths still require coverage. |
| Which VOB belongs to which index? | Compare the ordered NAV addresses and positions against every viable map. Preserve the exact and inferred rules below. Folder names cannot resolve competing maps. |
| Where should this title set go? | Start with the existing intact-set and split-pair rules. Compare the complete set against compatible manager slots. A different destination needs a unique supported assignment. |
| Which manager belongs to a disc? | Preserve a compatible local group. Relocate a loose manager only when exactly one confirmed destination survives and no unknown alternative remains. Retain unresolved ownership explicitly. |
| Can a manager serve several discs? | Treat duplication as an optional inference after normal placement. Check every recipient independently. Never use sharing to break a placement tie. |
| Can files be written? | Validate one complete plan for the selected choices, show destinations, obtain confirmation, recheck inputs, preflight space, stage, verify and publish. |
| What can the report claim? | Distinguish evidence, proposals, accepted inferences and verified bytes. A successful copy proves neither original ownership nor DVD playability. |

**Evidence rules** — Keep 2,048-byte alignment, matching PCI/DSI block numbers,
at least three NAV blocks per title-set VOB and the existing one-block manager
menu exception. Exact matches take precedence. Inference requires at least 32
expected addresses, at least 98% present, no unexpected address and no other
majority candidate under the existing comparison. Inference alone triggers
no copy. Preserve the full list of missing addresses. Check gap-free,
nonoverlapping coverage from sector zero to each map's exclusive end.

Retain compatibility as three states. A contradiction excludes a destination.
Missing, malformed or unsupported evidence leaves an unknown alternative.
Only a confirmed relationship can justify reassignment. Preserve the limited
chapter-only local check when program evidence is unavailable. Retain the
current menu and title stream descriptors, PGC and angle checks, sector
bounds and allowance for padding. Do not guess the final slot length.

**Which alternatives belong together?** Apply these rules after the global
VOB-to-map comparison, before deciding placement in task 14.

| Evidence | Consequence |
| --- | --- |
| Unique supported NAV match or unique byte-identical complementary IFO/BUP pair | Link the corresponding files. Preserve all physical paths. Equality alone cannot choose among duplicate partners. |
| Competing viable map, counterpart, occupied destination or claim on the same slot | Evaluate every claimant together, including those outside the local subtree. Keep contested links separate from confirmed matches. |
| Loose or incomplete set or manager | A plausible home is an actual unresolved disc or slot in the relevant layout with a structural connection such as a split pair, matching part, missing counterpart or an unfilled role for a loose parent group. Keep every such home unless contradicted. Missing evidence keeps a plausible link unknown. |
| Compatible format, template, descriptors, title number, chapter count or common ancestor alone | No link. Metadata can corroborate or contradict a structural candidate. Ancestry can narrow the initial search but cannot prove ownership or hide an external claim. |

Keep a verified local assignment independent in the absence of competing
structural evidence. If the potential homes cannot be separated safely,
retain the dispute and withhold reassignment. Preserve the intact-swap
safeguard. Evaluate optional sharing only after ordinary ownership is settled.


**DVD scope** — First reproduce current behavior. Then allow equivalent
nested layouts and separate compatible groups within one collection. Keep the
single-title, single-set, matching manager pair and supported command limits
for sharing. No new DVD opcodes are needed for these changes. Reconsider this
limit only with a separately reviewed fixture demonstrating a real need.

**DVD publication** — Independent groups allow independent analysis and
separate sharing choices. Preserve a single collection-wide publication.
An unresolved conflict that currently blocks organization still blocks the
entire copy. Keep valid findings for other groups, explain the blocker and
suppress unusable prompts. Preserve the existing warning and remux behavior
on unresolved inputs. A safely preserved unassigned manager alone remains
a warning, distinct from a blocking conflict. Partial archives and copying
only selected groups are outside scope.

### Media and recovery decisions

Use the following precedence for each proposed publication. A mandatory
failure wins over every exception. Next apply every required permission
for measured damage, then warning policy. Retain all observed findings.
A source advisory can coexist with a passed archive check. A damaged
publication always retains its failed checks and accepted exceptions.

| Observation | Default | Strict | Recover | Recover with force |
| --- | --- | --- | --- | --- |
| Review warning such as source drift | Warn | Stop | Warn | Warn |
| Supported clock repair required | Only with `--repair-clocks` | Stop on repair warning | Plan automatically | Same as recover |
| Incompatible layouts without explicit splitting | Stop | Stop | Split and warn | Split and warn |
| Confirmed decode, AC-3 CRC or duration discrepancy with otherwise valid media and completed checks | Stop | Stop | Publish damaged | Publish damaged |
| Measured packet count or packet payload SHA-256 mismatch, incomplete ordinal alignment after packet loss, or audio timing outside tolerance with reliable anchors | Stop | Stop | Stop | Publish damaged and enumerate each exception |
| Failed required scan or tool, ambiguous clock, unsupported repair, loss of all reliable anchors, violated trusted-anchor invariant, changed intact video timing, changed decoded PCM, invalid container, duration or layout | Stop | Stop | Stop | Stop |
| Stale input, organized inventory or copy digest mismatch, invalid required manifest or failed derivative integrity check | Stop | Stop | Stop | Stop |
| Insufficient storage or output collision during execution | Block affected writes | Same | Same | Same |

Keep `--strict` incompatible with `--recover` and require `--recover` for
`--force`. Its scope ends at the measured packet and audio exceptions above.
A packet payload hash differs in purpose from a file, copy or decoded sample
hash. Never waive a required check that could not finish. Preserve verified
organized copies if subsequent media analysis or publication fails.

### Preview, consent and execution

1. An unconfirmed `--dry-run` reads no answers and writes no user outputs.
   Show the default projection and available alternatives without accepting
   sharing or claiming verification. A known output collision can warn in
   preview while blocking the real write. Preserve ordinary nonfatal refusal
   and cancellation (exit 0).
2. For the same snapshot, options and choices, compare normalized plans.
   Projected paths and verified copies must yield equivalent media selections,
   jobs, repairs and capability decisions. After inventory, predictable
   incompatibilities such as unsupported PCM repair fail both paths (exit 1)
   before MKV staging. Output-dependent checks remain pending in preview.
3. An opt-in can change destinations, menu selection and downstream jobs.
   Invalidate dependent plans, rebuild and validate the chosen copy proposal
   before final consent. Recheck the snapshot, publish and verify approved
   copies first, then plan and preflight media from the actual selection.
   Stop on stale evidence. Never reuse a default projection after choices change.

**Deliberate behavior changes** — Correct simultaneous drift measurements,
reject known unsupported PCM repairs during preview, restore verified split
report inheritance, and broaden only demonstrably independent DVD placements
and sharing offers. Treat any other changed decision, accepted codec, audible
edit, tolerance or output ordering as a regression until separately justified.
Preserve the original archival MKV when making optional playback copies.

## File and data ownership

All paths below are relative to the checkout. Keep `dvd_remux/indexes.py` as
the public audit entry point. The table assigns responsibilities. Each proposed
file is conditional on the review above. Prefer an existing cohesive owner
when it keeps the same boundary clear. Apply this rule to all task file lists.

| File under `dvd_remux/` | Responsibility after migration |
| --- | --- |
| `discovery.py` | Keep `Collection` and its membership and identity checks, natural ordering and menu selection. |
| `dvd_reader.py` (proposed) | Low-level DVD constants, integer and table readers, `Map`, address maps, NAV scanning and bounded evidence records. No imports from planning or the CLI. |
| `indexes.py` | Assemble evidence, match parts, check coverage once and coordinate the audit. Re-export existing reader names for current callers. |
| `placement.py` | Keep `Slot`, `TitleSet`, `compare` and `unique_assignment`. Build candidate relationships and solve title placement per independent group. |
| `managers.py` and `shared.py` | Parse manager evidence, evaluate ownership, menu consistency, counterpart recovery and sharing eligibility. Return decisions with reasons. |
| `organization.py` (proposed) | Construct, validate, summarize and execute the selected copy plan. Reuse existing copy and rollback code. |
| `cli.py` and `summary.py` | Collect decisions, show one final plan and render outcomes. Never amend evidence in response to a prompt. |
| `authored.py` and `program.py` | Use explicit source and target identities. Preserve trusted metadata rules and the standalone exact-index requirement. |
| `analysis.py`, `clocks.py` and `timing.py` | Probe titles and packets, plan clock corrections, and independently verify presentation times. |
| `review.py`, `diagnostics.py` and `evidence.py` | Map positions, classify decoder evidence, stream events and match prior reports. |
| `verification.py` and `remux.py` | Evaluate measured checks and recovery policy, validate job capabilities, assemble and stage outputs. |
| `playback.py` and `conceal.py` | Prepare listening and picture derivatives, verify unchanged media and explicitly report edits. |
| `sectors.py`, `rebuild.py` and `fixity.py` | Preserve sector parsing, donor integrity and relative checksum guarantees. |
| `timebase.py` and `findings.py` (proposed) | Small independent units and finding types shared by producers and consumers. No command execution or imports from the CLI. |
| `workflow.py` and `audio_repair.py` (proposed) | Coordinate archive jobs and isolate sample-domain repair decisions respectively. Keep FFmpeg calls in their existing modules. |

Introduce a record only where it removes a repeated decision, prevents a
demonstrated mistake or makes a necessary boundary clearer. Prefer small
frozen dataclasses, tuples for sequences and local dictionaries for lookup.
Avoid a parallel hierarchy mirroring JSON. Derive the existing `Audit` view
from the plan and facts. Retain adapters only for real callers or documented
compatibility, and remove migration-only layers when their last user moves.

| Proposed record | Minimum information |
| --- | --- |
| `FileFact` | Relative path, kind, original identity, optional SHA-256, parse failure if any. Use the existing `Collection` identity tuple. |
| `PartMatch` | Source, index identity, menu/title role, first and exclusive end sector, NAV count, missing addresses, exact/inferred status. |
| `Evidence` | File facts, index pairs and maps, part matches and alternatives, manager and title profiles, validation issues. Keep source paths even when bytes match. |
| `Group` | Member paths, title identities, manager candidates, unresolved alternatives and reasons. Use sorted relative paths for stable presentation. |
| `TitleDecision` | Index digest, initial prefix, optional resolved prefix, candidate results and blocking reasons. |
| `ManagerDecision` | Source folder and files, compatible and unknown homes, default destination, repairs, optional sharing destinations and reason for withholding an offer. |
| `CopyAction` | Source, target, expected source digest, role and reason. Roles cover ordinary copy, rebuilt index, preserved original and shared copy. |
| `CopyPlan` | Ordered actions, selected sharing choices and blocking issues. Derive coverage and menu selection from actions. |
| `CopyResult` | Published folder, verified targets and verification state. Cancellation or preview conveys no verified targets. |

## Implementation sequence

### Stage A

#### Task 1 — Capture the current contract

**Files** — Create `tests/test_reconstruction.py` and extend the four media
suites named below. Reuse the builders in
`tests/test_indexes.py`, `tests/test_placement.py` and `tests/test_shared.py`.
Extract a shared test builder only where two suites need the same arrangement.

**Interface** — A test helper `snapshot(root: Path) -> dict` calls
`audit(root)` and normalizes relative paths, expected digests, assignments,
issues, warnings, repair counts, coverage and status. Preserve list order where
playback or prompt order matters. Check expected results against fixture
construction, independently of the planner.

- [ ] Record the starting commit and Python, FFmpeg and FFprobe versions.
  Run `python3 -m unittest discover -v`. The reviewed tree has 110 test
  methods. Investigate failures or skips before making comparisons.
- [ ] Measure a baseline using the synthetic collection sizes in the final
  checks. Keep the same fixture generator for candidate runs. Record the
  invocation, versions and aggregate measurements outside the source tree.
- [ ] Capture a reproducible complexity baseline for `cli.run`, `indexes.audit`,
  `managers.plan_managers`, `verification.verify`, `playback.prepare` and
  `playback.convert`. Record function spans and raw conditional counts using
  the same counting method at each review. Trace a mixed-disc offer, forced
  mismatch and audio repair through the functions and modules involved.
  Count owners of duplicated rules, conversions, dependencies and adapters.
  Record test coverage of decisions and gaps. Counts are diagnostic aids,
  never quotas or substitutes for reading the control flow.
- [ ] Add `test_audit_contract` with clean, unavailable, inferred, misplaced
  and unresolved examples. Assert `self.assertFalse(unresolved.plan)` and
  `self.assertFalse(preview.organization["verified"])`. Cover damaged IFO
  replacement, case-insensitive manager names and a split identical BUP.
- [ ] Add `test_layout_baseline` using the same bytes under direct children,
  nested `VIDEO_TS` paths and alongside an independent indexed DVD. Record
  the current sharing offer counts of `1, 0, 0`. The two zeroes are deliberate
  characterization tests to change in task 15.
- [ ] In `tests/test_recovery.py`, `tests/test_stabilization.py`,
  `tests/test_playback.py` and `tests/test_folders.py`, capture normalized
  reference results for a clean join, forced mismatch, split jobs, clock
  repairs, silent video, 16/24-bit playback, concealment and donor comparison.
  Preserve stream IDs, order, counts, packet or decoded PCM hashes, presentation
  times, chapter markers, edit intervals, warnings, exit status, manifest
  coverage and published file lists. Toggle `--report` for archive runs.
  Derivatives always emit their own sidecars. For dithered output compare
  pre-quantization decisions and per-run prepared PCM against decoded FLAC.
  Avoid fixed cross-version dither hashes.
- [ ] Use independent pristine media and hand-computed event times as the
  correctness reference. Record the three old failure signatures in tasks
  2–4 as reproductions. Never assert them as desirable behavior. Record
  baseline runtime, peak process memory and scratch use for large reports
  and long, sparse and heavily damaged audio. Keep fixtures reproducible.
- [ ] Run `python3 -m unittest tests.test_recovery tests.test_stabilization tests.test_playback tests.test_folders -v`.
  Save normalized expectations in tests, excluding machine-specific paths,
  random IDs and timing measurements of the test runner.
- [ ] Run `python3 -m unittest tests.test_reconstruction tests.test_shared -v`.
  All baseline assertions must pass on unmodified production code. Commit
  as `Capture audit and media processing behavior`.

### Stage B

#### Task 2 — Correct simultaneous A/V changes

**Files** — `dvd_remux/review.py`, `tests/test_stabilization.py` and
`docs/verification.md`. Keep `excursions(video, audio, track)` and the
reported time units unchanged.

- [ ] Add `test_simultaneous_cadence_changes`. Generate five seconds of
  90 kHz timestamps with video steps of 3,600 ticks and audio steps of
  2,880 ticks. Delay audio by 9,000 ticks from tick 72,000. At tick 144,000
  add the same 0, 9,000 or 27,000 ticks to both tracks. For all three cases
  assert exactly one interval from 800 to 5,000 ms with a 100 ms peak.
  The reviewed code splits the interval at +100 ms and reports a 200 ms
  peak at +300 ms.
- [ ] Group the existing sorted changes by integer elapsed tick. Apply all
  updates at a tick before computing a single relative difference. On a
  missing anchor or reset, close the previous interval once and rebase
  against the fully updated pair. Preserve the 80 ms entry and 20 ms exit
  boundaries, limited-confidence reporting and comparison end.
- [ ] Add pure shared steps, opposite signs, reordered pictures, a simultaneous
  gap and update, and two audio tracks. Assert no zero-length intervals,
  no warning for a pure shared step and unchanged media timestamps.
- [ ] Run `python3 -m unittest tests.test_stabilization tests.test_folders -v`.
  Verify the peak, summary and JSON agree. Commit the drift fix alone.

#### Task 3 — Reject unsupported DVD PCM clock plans in preview

**Files** — `dvd_remux/remux.py`, `dvd_remux/cli.py`, `tests/test_recovery.py`
and `docs/usage.md`. Add `validate_media_job(titles, add_chapters: bool) -> None`.

- [ ] Add `test_pcm_reset_preview_matches_execution`. Repeat the same
  three-second MPEG-2 and `pcm_dvd` VOB twice within one file. The existing
  preview succeeds with one reset and conversion fails. Require exit 1 and
  `DVD PCM repacking cannot apply packet clock filters` in both modes,
  including forced recovery. Assert no new MKV, report or manifest.
- [ ] Extract the existing constraint. Call it for every job after inventory
  has established repairs and before the preview return or any MKV staging.
  Reuse it from direct `remux` calls. Keep the separate early disk check.
  Report the affected job. Do not add unsupported PCM retiming.
- [ ] Cover clean PCM, a supported AC-3 reset and a split where only one
  job is invalid. Require clean preview success and no partial MKV set.
  Run `python3 -m unittest tests.test_recovery tests.test_folders -v`.
  Commit the shared preflight fix alone.

#### Task 4 — Recover timeline provenance for split MKVs

**Files** — `dvd_remux/review.py`, `remux.py`, `fixity.py`, `playback.py`,
`conceal.py`, `tests/test_folders.py`, `tests/test_stabilization.py` and
`docs/verification.md`. Reuse manifest syntax without running a full
manifest check against unrelated entries.

- [ ] Add `test_split_report_identity` using two actual `--split-titles --report`
  outputs with distinct events. Reproduce zero inherited events despite
  matching hashes. Check both identities through the matching helper. Use
  separate eligible listening and timestamped video damage fixtures for
  end-to-end derivative tests. Inherit only the selected source events once,
  retain local edits and record `source_report`.
- [ ] Add `report_candidates(src: Path) -> Iterator[Path]`. Check the exact
  sibling `<stem>.report.json` first. Only for a final `.title-NN.mkv` suffix
  generated by `jobs_for` (positive index formatted with a minimum of two
  digits, including 100+) also check `<base>.report.json` in the same folder.
- [ ] For nested split outputs, walk direct ancestors nearest first on the
  same filesystem, stopping before the filesystem root or at the nearest
  established collection boundary. Probe only `<base>.sha256`. A unique
  relative entry for this MKV with matching hash establishes the boundary.
  Admit its adjacent `<base>.report.json` only with a unique matching relative
  entry and digest there too. Never walk past a broken claim on this path
  to find a more convenient parent. Compare entries to independently derived
  names. Never traverse manifest or JSON paths, symlinks or directory trees.
- [ ] Keep `inherit_timeline(src, sha, result)` for both tools. Require the
  actual archive SHA-256 and disambiguate equal hashes by a unique recorded
  output path or verified collection-relative identity. Preserve a relocated
  exact sibling with one matching hash and no contradictory evidence.
  A basename or an unverified ancestor is insufficient.
- [ ] Check all qualified candidates before attaching events. Use discovery
  order only for equivalent histories. Conflicting histories, unresolved
  identities or malformed relevant evidence leave local edits intact with
  a specific warning and no inherited rows. Missing optional reports are fine.
- [ ] Exercise explicit destinations, nested and same-folder splits, relocation,
  index 100, false suffixes, wrong hashes, duplicate basenames, unrelated
  parents, malformed reports, missing sidecars, symlinks and equal hashes
  with conflicting histories. Confirm bounded lookup, null times last and
  unchanged local totals. Reuse these cases for both report sizes in task 17.
- [ ] Run `python3 -m unittest tests.test_folders tests.test_playback tests.test_stabilization -v`.
  Commit the identity fix separately. Defer storage changes to task 17.

**Checkpoint B** — Run the full suite. Record the three corrected outcomes
and compare all other task 1 expectations unchanged. Use this revision as
the parity reference for the remaining refactor. Retain separate pristine
references for timing, audio samples and packet content.

### Stage C

#### Task 5 — Make packet identities and time units explicit

**Files** — Proposed `dvd_remux/timebase.py`. Update `analysis.py`, `review.py`,
`clocks.py`, `diagnostics.py` and `timing.py` in that package. Add
`tests/test_timebase.py` and extend `tests/test_recovery.py`.

- [ ] Add `test_time_domains` and `test_packet_identity`. Cover tick
  90,000 = 1 s, 48 and 96 samples per ms at the two supported rates,
  fractional milliseconds, negative priming, nonzero origins, 33-bit wrap,
  absent values, late streams, NAV streams and reordered media indices.
- [ ] Define `HZ = 90000`, `WRAP_TICKS = 2**33` and named conversions
  `ticks_to_seconds(ticks: int) -> float`, `samples_to_ms(samples: int, rate: int) -> float`
  and `playback_ms(pts_seconds: float, origin_ms: int) -> int`. Preserve
  existing rounding at each boundary, including microsecond chapter
  markers. Distinguish source, title-relative, joined and player-relative
  times. Keep unrounded tick and sample
  positions until a consumer requires display units. Only clamp negative
  values in playback displays. Retain existing import aliases during migration.
- [ ] Separate the FFprobe row parser from `analysis.scan`. Yield one
  transient packet record with stream index, media-track ordinal, per-track
  packet number, digest and explicitly named tick or second fields. Preserve
  flags, size and byte position where available. Fail on unusable required
  fields. Keep the existing single sequential scan and independent verification
  pass. No in-memory collection of every packet.
- [ ] Run `python3 -m unittest tests.test_timebase tests.test_recovery tests.test_stabilization -v`.
  Check title boundaries, packet totals, copied payloads and repaired hashes
  against checkpoint B. Commit the unit and packet boundaries.

#### Task 6 — Establish typed findings and isolate decoder diagnostics

**Files** — Proposed `dvd_remux/findings.py`. Update `diagnostics.py`,
`review.py`, `summary.py` and `cli.py`. Test in `tests/test_recovery.py` and
`tests/test_stabilization.py`.

- [ ] Add `test_findings_render_consistently` and
  `test_failed_scan_is_never_media_damage`. Exercise CRC and non-CRC errors,
  unlocated and repeated messages, a shifted origin, missing packets,
  nonzero exits, unavailable decoders, disk failures and interrupted tools.
- [ ] Introduce a frozen `Finding` carrying category, stage, severity,
  optional file/title/track/packet, optional playback time, measurements
  with units and display text. Distinguish source defects, planned repairs,
  verified edits, output changes, failed checks and unavailable evidence.
  Link findings to decisions, actions and results by existing identities.
  Test accepted, declined, blocked and failed paths with and without a report.
  Produce stable codes at the measuring site. Convert to existing JSON keys
  and terminal text only at the output boundary.
- [ ] Confine unavoidable FFmpeg text recognition to `diagnostics.py`.
  First interpret process status and scan completeness. Preserve native
  frame timing, AC-3 CRC checks, packet-relative positioning and an unknown
  location when unconfirmed. A failed or indeterminate mandatory scan
  blocks publication even under force. Keep archive inspection distinct
  from source-to-output verification.
- [ ] Adapt `console_messages` and `decode_totals` to consume categories.
  Keep the first four and last example when truncating decoder warnings.
  Never truncate the underlying report. Migrate legacy notes at producer
  boundaries without making recovery decisions from message text.
- [ ] Run `python3 -m unittest tests.test_recovery tests.test_stabilization -v`.
  Check summary totals with JSON on and off. Commit the diagnostics boundary.

#### Task 7 — Separate clock detection, classification and filter rendering

**Files** — `dvd_remux/clocks.py`, `analysis.py`, `verification.py`, `review.py`,
`timing.py` and `remux.py`. Test in `tests/test_timebase.py`,
`tests/test_recovery.py` and `tests/test_stabilization.py`.

- [ ] Add `test_clock_plan_replay`. Check exact first and last packet,
  stream identity, tick shift, decode-only flag, step and reordered reference
  for each repair. Cover isolated spikes, a multi-packet DTS-only run, B
  frames, overlapping edits, two shared resets, a late track, subtitles,
  uncertain cadence, wrap and a clean title with no correction filter.
  Replan from fresh state and compare all corrections. Feed independently
  corrected packet times for a supported reset back through detection and
  require no further reset. Use the packet grid directly without treating
  a published MKV as DVD input.
- [ ] Keep a bounded per-stream detector for previous timestamps, active
  runs, references and jump evidence. Separate contiguous-run updates from
  classification. Keep only state needed to evaluate the next packet.
  Do not append tentative edits to a published title result.
- [ ] Return `ClockPlan(corrections, repaired_duration, findings)` after
  local and cross-track validation. Freeze completed `Correction` values.
  Preserve the eight-frame taper, current tick tolerances, shared-offset
  rule and refusal of ambiguous resets. Calculate per-title durations before
  chapter mapping and post-inventory preflight.
- [ ] Let `clock_filters` compile only the approved corrections with per-track
  offsets across joined titles. Keep `timing.expected_pts` mathematically
  independent of filter generation. Share units and plan values only.
  Inject a bad filter offset and require verification to catch it. Compare
  repaired packet times against an independently generated clean recording.
- [ ] Run `python3 -m unittest tests.test_timebase tests.test_recovery tests.test_stabilization -v`.
  Require no clean-input edits, unchanged trusted PTS and unchanged join
  positions. Commit the clock decomposition.

#### Task 8 — Centralize verification and recovery acceptance

**Files** — `dvd_remux/verification.py`, `timing.py`, `review.py`, `summary.py`,
`cli.py` and `findings.py`. Add `tests/test_policy.py` and extend
`tests/test_recovery.py` and `tests/test_stabilization.py`.

- [ ] Turn each row of the recovery matrix into `test_mode_matrix` cases.
  Combine each eligible mismatch with a failed required scan, invalid
  anchors, changed decoded PCM or changed intact video timing. Always stop,
  even with force. Distinguish incomplete ordinal alignment after packet
  loss from a failed scan. Test multiple accepted exceptions together,
  confirmed damage requiring recovery and source advisories alongside a
  passed remux check. Compare exit status, publication, JSON and summary.
- [ ] Split `verify` into checks for container and layout, metadata, duration,
  payload and canonical PCM, presentation timing and anchors, decoding and
  timeline mapping. Collect `VerificationResult(checks, findings, measurements)`
  per output. Reuse one staged-output packet scan. A missing prerequisite
  prevents dependent claims and cannot be represented as a passed check.
- [ ] Replace scattered acceptance branches with `decide(findings, mode)`
  returning stop, publish or publish damaged plus explicit accepted exceptions.
  Apply the same policy at early warning boundaries and after verification.
  Mandatory failures may stop immediately. Keep argument
  validation in the CLI and preserve each existing exit status.
- [ ] Retain the one common timing origin, spread limit of 1 ms plus two
  90 kHz ticks, independent trusted anchors, forced-mismatch reporting and
  loss of ordinal mapping after payload mismatches. Verify decoded DVD PCM
  samples independently of packet headers. An intact video timing shift
  remains fatal. Preserve language, palette, layout and chapter checks.
- [ ] Run `python3 -m unittest tests.test_policy tests.test_recovery tests.test_stabilization tests.test_folders -v`.
  Compare every existing `checks` key, status, accepted exception and summary
  with checkpoint B. Commit the centralized policy.

**Checkpoint C** — Run project checks and full tests. The CLI must still
work end to end before changing the DVD internals. Recheck both preview
and conversion on the PCM defect and rerun the simultaneous-change cases.

### Stage D

#### Task 9 — Separate DVD reading from planning

**Files** — Proposed `dvd_remux/dvd_reader.py`. Update `indexes.py`, `authored.py`,
`placement.py`, `managers.py` and `shared.py` under `dvd_remux/`.
Test in `tests/test_reconstruction.py` and `tests/test_folders.py`.

**Interfaces** — Move the existing `read_maps(path, prefix)`, `address_map`,
`navigation(path, minimum=3)`, `u32`, `short` and `table` contracts unchanged.
Keep `require` accessible to `program.py`. In `indexes.py` add
`collect_evidence(root: Path, fileset=None) -> Evidence`. In this task it
collects raw facts. Task 10 supplies the match results in a new value.

- [ ] Add `test_collect_keeps_both_paths` with a byte-identical pair in
  different folders. Assert `self.assertEqual(len(facts.files), 2)` and
  verify distinct paths, equal digests and no proposed output. Add a truncated
  table fixture and verify the recorded failure identifies its source.
- [ ] Run `python3 -m unittest tests.test_reconstruction -v`. Confirm that
  the missing collection interface causes the new test to fail.
- [ ] Move shared binary readers out of the current import cycle. Leave
  compatibility imports for consumers of `indexes` and `authored`. Keep
  existing size limits, malformed-input behavior and per-file hashing.
- [ ] Separate discovery and pairing from decisions. Use the supplied
  `Collection.files` when available. Retain each source path and distinguish
  a valid pair from duplicate same-extension files. Reuse parsed evidence
  within this audit, without retaining whole VOBs or removing independent
  checks at copy and publication time.
- [ ] Run `python3 -m unittest tests.test_reconstruction tests.test_indexes tests.test_folders tests.test_managers -v`.
  Check both import orders in fresh interpreters and verify the task 1
  snapshots. Commit as `Separate DVD index readers and source evidence`.

#### Task 10 — Match files globally and validate coverage once

**Files** — Update `dvd_remux/indexes.py`, `dvd_remux/managers.py` and
`dvd_remux/placement.py`. Test in `tests/test_indexes.py`,
`tests/test_placement.py` and `tests/test_reconstruction.py`.

**Interfaces** — `match_parts(evidence: Evidence) -> Evidence` produces
`PartMatch` records and rejected or unresolved alternatives.
`coverage_issues(mapping: Map, parts: tuple[PartMatch, ...]) -> tuple[str, ...]`
serves both placement eligibility and diagnostics.

- [ ] Add `test_nav_thresholds_and_competitors`. With 100 expected addresses,
  assert `self.assertEqual(match.missing_nav, (17, 43))` for those two
  omissions. Reject three omissions, an unexpected address and a competing
  majority map in another folder. Exercise the 32-block guard independently.
- [ ] Add `test_coverage_boundaries` for empty, touching, overlapping, short,
  overlong and internally gapped ranges. Assert `self.assertEqual(coverage_issues(mapping, contiguous), ())`.
  Ensure menu and title ranges are independent. Include identical maps in
  differently named folders and assert an empty executable plan.
- [ ] Run `python3 -m unittest tests.test_reconstruction tests.test_indexes -v`.
  Verify the new coverage interface is missing before extracting it.
- [ ] Move ordered address comparisons and the existing partial-match
  thresholds into one matcher. Retain binary search on sorted addresses.
  Record candidate reasons without copying the address arrays per candidate.
- [ ] Sort assigned parts once per map. Produce one set of coverage problems,
  preserving sector detail, the one-menu and nine-title-part limits and
  inclusive last sectors in JSON. Remove the duplicate contiguity loop in
  `place_titles`. Keep the existing folder proposal rules for now.
- [ ] Run `python3 -m unittest tests.test_indexes tests.test_placement tests.test_folders tests.test_reconstruction -v`.
  Compare snapshots and verify no new full-file scans. Commit as
  `Unify VOB matching and sector coverage checks`.

#### Task 11 — Return placement decisions without editing a copy plan

**Files** — Update `dvd_remux/managers.py`, `dvd_remux/placement.py`,
`dvd_remux/shared.py` and `dvd_remux/indexes.py`. Test in
`tests/test_managers.py`, `tests/test_shared.py` and `tests/test_placement.py`.

**Interfaces** — Start with one `Group` for the full collection.
`resolve_titles(group: Group, evidence: Evidence) -> tuple[TitleDecision, ...]`
returns the proposal, resolution and reasons per title set, including failed
comparisons. The digest identifies a set only after duplicate checks.
`decide_managers(group: Group, evidence: Evidence, titles: tuple[TitleDecision, ...]) -> tuple[ManagerDecision, ...]`
uses the selected prefixes without reading planned filenames.

- [ ] Add `test_repeatable_manager_decisions`. Run the decision twice on a
  split backup and assert `self.assertEqual(first, second)` and
  `self.assertEqual(evidence, original_snapshot)`. Check that an unknown
  alternative prevents moving a loose manager even with one positive match.
- [ ] Run `python3 -m unittest tests.test_managers tests.test_placement -v`.
  Confirm the new decision interface is absent.
- [ ] Separate counterpart validation, ownership, menu checks, recovery and
  sharing eligibility. Replace in-place mutation by `pair_split_indexes` with
  a new pairing. Derive the manager profile from title assignments directly,
  eliminating the current parsing of `dest.name[4:6]` from planned outputs.
- [ ] Evaluate `compare` consistently for both directions, including unknowns.
  Keep reverse placement conditional on validated programs. Retain independent
  menu verification and static reference checks. Supply the verified source
  index and menu identity to `shared.py` without consulting a mutable plan.
- [ ] Adapt the existing audit to render the decisions into today's plan
  temporarily. Run `python3 -m unittest tests.test_managers tests.test_placement tests.test_shared tests.test_reconstruction -v`.
  Check that missing manager menus and mixed intact swaps still withhold
  unsafe actions. Commit as `Separate manager decisions from file copying`.

#### Task 12 — Build and verify a single selected plan

**Files** — Proposed `dvd_remux/organization.py`. Update `dvd_remux/indexes.py`,
`dvd_remux/cli.py` and `dvd_remux/summary.py`. Test in `tests/test_reconstruction.py`,
`tests/test_shared.py`, `tests/test_managers.py` and `tests/test_stabilization.py`.

**Interfaces** — Use `Audit` as the read-only assessment. Keep `audit(root, fileset=None, include_menus=False)`
and the existing `organize(root, plan, original=None)` entry point as adapters.
`build_plan(audit: Audit, shared: frozenset[Path]) -> CopyPlan` takes the
approved manager source folders. `validate_plan(audit: Audit, plan: CopyPlan) -> None`
raises `RecoveryError` on any unsafe action. `publish(root: Path, plan: CopyPlan, original: Collection) -> CopyResult`
runs after final consent. Derive the legacy report view without mutating `Audit`.

- [ ] Add `test_plan_selection_is_pure`. Build default, accepted and default
  again from the same findings. Assert `self.assertEqual(before, after)`.
  For the nine-source sharing fixture expect 9 sources covered in both
  plans and 12 targets only after acceptance. Check the discarded choice
  cannot affect a later preview or prompt.
- [ ] Add `test_invalid_plans_never_stage`. Reject unknown sources, omissions,
  duplicate targets, unsafe relative paths, file/directory conflicts, changed
  digests and unauthorized fan-out. Assert `copyfile.assert_not_called()`.
  Test an existing directory and dangling destination symlink separately.
- [ ] Run `python3 -m unittest tests.test_reconstruction tests.test_shared -v`.
  Verify the new plan interface is missing.
- [ ] Construct an action sequence before indexing by target so collisions
  cannot be overwritten. Require containment, unique destinations, full input
  coverage and a digest per action. Allow repeated sources only for supported
  counterpart rebuilds and approved sharing. Keep displaced index bytes
  under `.originals/`. Recompute missing managers, repair totals and required
  bytes from the actions, counting every target and each original once for coverage.
- [ ] Move prompts to the CLI. Use the preview and consent rules above.
  Collect opt-ins, rebuild dependent actions and menu selection, validate
  and display the final proposal, then ask once for organization. Recheck
  input identities before staging. Preserve refusal, EOF, cancellation,
  strict warnings, existing-destination and no-change behavior. Assert that
  an altered choice cannot leave stale targets, space estimates or approvals.
- [ ] Reuse the current staging, disk preflight, per-copy SHA-256 comparison,
  exclusive destination creation and rollback. Verify published membership,
  keep final source and destination rechecks, and withhold success on failure.
  Keep a completed verified organization if later remuxing fails, as today.
- [ ] Run `python3 -m unittest tests.test_reconstruction tests.test_shared tests.test_managers tests.test_stabilization -v`.
  Check existing mutation and disk failure tests. Commit as
  `Validate reconstruction choices and separate copy results`.

**Checkpoint D — DVD parity** — Run the full suite and project checks here. Compare
the task 1 DVD snapshots and checkpoint B's generated MKV stream order, packet hashes, timestamps
and chapters. Ignore temporary roots and container-generated IDs only.
Resolve any unexplained differences before changing which layouts qualify.

### Stage E

#### Task 13 — Make preview and execution consume one media plan

**Files** — Proposed `dvd_remux/workflow.py`. Update `cli.py`, `analysis.py`,
`remux.py`, `organization.py`, `verification.py` and `summary.py`.
Test in `tests/test_reconstruction.py`, `tests/test_recovery.py`,
`tests/test_stabilization.py` and `tests/test_policy.py`.

- [ ] Add `test_same_media_plan_in_preview_and_execution`. Compare original
  and projected paths, selected and excluded VOBs, title boundaries, repair
  ranges, chapter sources, job destinations and known incompatibilities.
  Include clockless fragments, folder changes, rollover, skipped inputs,
  split jobs, a bare name versus an explicit directory and absent metadata.
  Test the unconfirmed default against a run with identical choices. Then
  project an accepted sharing choice through the planner without adding
  a flag. Compare that projection with verified execution of that choice.
  Allow changed menu selection between choices. Normalize temporary paths
  and pending verification states only. Check no prompting in preview.
- [ ] Leave argument validation, mode dispatch, interrupt handling, consent
  and presentation in `cli.py`. Keep manifest checks and existing-MKV
  inspection separate. Extract archive planning and execution into callable
  functions without prompts or dependencies on parsed CLI globals.
- [ ] Define `plan_archive(selection, options) -> ArchivePlan`. Record source
  and intended paths separately, approved copy result when present, ordered
  per-job titles, track layout, repairs, chapter intent, source hashes,
  capability findings and output and scratch estimates. Keep raw probe
  observations distinct from computed duration and repair choices. Replace
  parallel lists of jobs, digests and staged outputs with explicit per-job
  records. Preserve the existing scan count and stage-local mutable state.
- [ ] Extract the boundary decision in `analyze`. Preserve folder breaks,
  MPEG wrap, resets, gaps greater than one second, track compatibility by
  MPEG ID, fragment fallback and combined title re-probing. Retain full
  concat-layout checks, including NAV positions and automatic splitting
  only where currently authorized. Keep origin-relative destination rules.
- [ ] Keep the early space check. Inventory each job, then validate task 3
  capabilities, chapters and storage including reports, manifests and
  filesystem-specific reserves before any MKV staging. Test exit 1 for the
  same known PCM failure in both paths. Test preview warnings versus blocked
  writes on collisions separately. Mark checks requiring real output pending.
  Discard cached selections after changed consent and replan from verified
  copies. A later media failure leaves the verified copy intact.
- [ ] Implement `execute_archive(plan)` with the existing staging and final
  source checks. A failed split job prevents publication of all staged
  products. Retain verified organized copies separately. Validate membership
  and hashes including excluded menus, skipped inputs and report files.
- [ ] Run `python3 -m unittest tests.test_reconstruction tests.test_recovery tests.test_stabilization tests.test_policy -v`.
  Compare exit codes 0, 1, 2 and 130, clean no-prompt behavior and collision
  handling. Commit the thin CLI and common job plan.

**Checkpoint E** — Repeat the DVD parity checkpoint and the three defect
regressions through the public launcher. Check default and chosen projections
separately, including downstream invalidation. Enable broader layouts only
after parity for equivalent choices is established.

### Stage F

#### Task 14 — Isolate independent groups without hiding competing evidence

**Files** — Update `dvd_remux/placement.py`, `dvd_remux/indexes.py` and
`dvd_remux/managers.py`. Test in `tests/test_placement.py` and
`tests/test_reconstruction.py`.

**Interface** — `independent_groups(evidence: Evidence) -> tuple[Group, ...]`
replaces the single collection group. Pass each component to task 11.
Keep task 12's final validation collection-wide. Until task 15 supports
multiple choices, retain the original collection-wide sharing eligibility
gate and the task 1 offer counts.

- [ ] Add `test_unrelated_disc_does_not_change_placement`. Compare a pair
  of mixed sets alone and with a third self-contained disc. Use different
  NAV patterns but identical stream descriptors, menu templates and chapter
  counts. Strip only the added root prefix. Assert
  `self.assertEqual(alone_targets, combined_targets)` for the original sets,
  including evidence reasons. Vary discovery and mapping insertion order.
- [ ] Add `test_cross_folder_competitor_blocks_local_guess` and
  `test_unresolved_group_blocks_publication`. Introduce an external exact
  map, duplicate counterpart, contested slot and unknown structural claimant
  in separate cases. Each must survive grouping. A missing part in a separate
  blocking component preserves other findings but gives
  `self.assertFalse(audit_result.plan)`.
- [ ] Run `python3 -m unittest tests.test_reconstruction tests.test_placement -v`.
  Reproduce the missing independent grouping or changed placement before
  implementing it.
- [ ] Apply the structural rules in [Decision rules](#decision-rules) to
  global matches. Connect confirmed parts and pairs and keep competing
  assignments and destination collisions in one decision. Use a queue and
  visited set only where needed. Preserve the distinction between confirmed
  ownership and membership in a dispute.
- [ ] For loose sets and managers enumerate actual unresolved slots, including
  all plausible unclaimed homes of a loose parent. Keep unknown alternatives
  attached until evaluated. Do not connect unrelated complete discs through
  generic metadata. A structural competitor across folders must survive even
  when a local set looks complete. If isolation is uncertain, consider the
  larger group together and withhold ambiguous changes.
- [ ] Use the existing unique-assignment solver only on complete, balanced
  candidates. Preserve the intact-swap safeguard. Resolve manager ownership
  once after title placement. Do not repeatedly revise each side until they
  agree. Sort results for reproducibility without using lexical order to break ties.
- [ ] Cross-check the solver against exhaustive permutations on all Boolean
  candidate matrices of sizes 1 through 4. Accept exactly one complete matching.
  Add this as `test_assignment_agrees_with_enumeration` using `itertools` in
  tests only. Run `python3 -m unittest tests.test_placement tests.test_reconstruction tests.test_indexes -v`.
  Commit as `Resolve independent DVD groups from global evidence`.

#### Task 15 — Generalize shared manager offers and consent

**Files** — Update `dvd_remux/managers.py`, `dvd_remux/shared.py`,
`dvd_remux/organization.py`, `dvd_remux/workflow.py`, `dvd_remux/cli.py`
and `dvd_remux/summary.py`. Test in `tests/test_shared.py` and `tests/test_reconstruction.py`.

**Interfaces** — `sharing_candidates(group: Group, evidence: Evidence, manager: ManagerDecision) -> tuple[Path, ...]`
returns the complete eligible recipient list or an empty tuple. Keep the
reason on the final decision. `choose_sharing(audit: Audit, dry_run: bool) -> frozenset[Path]`
returns approved manager source folders only.

- [ ] Change `test_layout_baseline` to expect `1, 1, 1` offers. Add
  `test_two_independent_offers` with answers yes/no, no/yes, yes/yes,
  blank and EOF. Check `self.assertEqual(approved, frozenset({first_parent}))`
  for yes/no. Verify one final confirmation, no writes on cancellation and
  accurate missing-manager counts for the declined group.
- [ ] Add `test_no_cherry_picking_recipients`. Reject a parent with two
  supported descendants and a third unresolved potential recipient. Reject
  overlapping parent claims, missing backups, menu mismatch, unknown
  navigation, competing ownership, active buttons and missing menu entries.
  Repeat with a separately verified manager on an independent disc with
  identical descriptors and different NAV. Its presence must leave the offer
  intact. Introduce a competing exact map and verify the offer is withheld.
- [ ] Run `python3 -m unittest tests.test_shared tests.test_reconstruction -v`.
  Verify the immediate-child and collection-wide restrictions cause failures.
- [ ] Replace the global manager count and exact parent-depth check with
  group-local eligibility. For each loose parent, find descendant disc homes
  at any depth using the resolved title locations. Treat a separately
  established disc with its own verified manager as independent. Do not
  traverse into another unresolved manager's claim or share to a sibling
  outside the parent. Require at least two positively matched recipients
  and all current structural safeguards for every potential recipient.
- [ ] List recipients in natural relative-path order per eligible parent.
  Default to keeping the group in its parent. Acceptance produces one copy
  per recipient and no extra organized parent copy. Preserve originals.
  Identify each accepted choice explicitly as an inferred reconstruction.
- [ ] Select menus by original source identity in this plan. Include each
  shared source once with `--include-menus`, using its first natural target.
  Keep distinct original menus even if their hashes match. Preserve ordinary
  duplicate handling on a later standalone run of `organized/`.
- [ ] Run `python3 -m unittest tests.test_shared tests.test_managers tests.test_reconstruction tests.test_indexes -v`.
  Verify previews list all offers, each copy is in the manifest and modifying
  any duplicate fails verification. Commit as `Offer compatible shared managers per recording group`.

#### Task 16 — Verify DVD metadata, reporting and failure handling

**Files** — Review `dvd_remux/authored.py`, `program.py`, `cli.py`,
`summary.py`, `organization.py` and `workflow.py`. Update only consumers still inferring
identities or mutating findings. Extend `tests/test_folders.py`,
`tests/test_reconstruction.py` and `tests/test_stabilization.py`.
Update `docs/development.md`, `docs/recovery.md`, `docs/verification.md`,
`docs/usage.md`, `docs/release.md` and `CHANGELOG.md` for actual changes.

**Interfaces** — Use `report_view(audit: Audit, plan: CopyPlan, result: Optional[CopyResult]) -> dict`
for the existing `index_audit` shape. Introduce this adapter with task 12 and
finalize its consumer tests here. Derive terminal counts from the same
plan and result. Keep `Audit.report()` available for the unexecuted default.
Add group explanations only where they clarify a decision. Preserve all current
status names, source-relative paths, target-relative paths and null semantics.

- [ ] Add `test_layout_permutations_preserve_metadata` using deterministic
  renames, varying path depth, scrambled discovery order, split IFO/BUP pairs,
  mixed VOB locations, lowercase extensions and paths with spaces. Compare
  each supported layout to a pristine fixture with known title order. Keep
  ambiguous layouts separate and assert that no proposal guesses their order.
- [ ] Add `test_organized_collection_reaudit`. Re-audit the entire published
  `organized/` as a fresh input after complete supported reconstruction,
  including shared manager duplicates and damaged bytes under `.originals/`.
  Require no further corrective copy proposal or nested write. Retain any
  real ambiguity warnings and ordinary duplicate treatment. A previously
  declined optional sharing offer may recur, never as assumed consent.
- [ ] Add `test_preview_and_copy_report_agree`. Compare default preview with
  the same selected plan in a fresh run. For approved sharing compare the
  displayed final plan with the executed targets. Assert
  `self.assertFalse(preview["organization"]["verified"])` and
  `self.assertTrue(completed["organization"]["verified"])`. Verify the
  no-report summary gives the same totals. Test two groups with opposite choices.
- [ ] Run new tests first with `python3 -m unittest tests.test_reconstruction tests.test_folders -v`.
  Record any failed assumptions. For coverage-only cases already passing,
  keep the regression test and avoid unnecessary rewrites.
- [ ] Trace chapters, language tags and subtitle palettes to the selected
  index by explicit source and target mapping. Preserve fallback for incomplete,
  interactive or ambiguous programs. Keep `program.extract` limited to one
  exactly indexed, correctly organized title set, with no sharing prompt.
- [ ] Compare report, summary, manifest and actual directory membership.
  Inject a source change between consent and copying, an excluded menu change
  after staging, an interrupted publish and a full disk. Require no false
  success, no overwrite, no partial published copy and unchanged originals.
  Verify default recovery, strict warnings and forced timing exceptions
  cannot weaken these safeguards.
- [ ] Update the guides with supported layouts, withholding reasons, distinct
  consent steps, output examples and verification limits. Link this plan from
  development documentation when implementation begins. Remove superseded
  helpers, temporary single-group wiring and duplicated policy checks.
- [ ] Run the project checks and full regression suite. Commit as `Verify reconstruction parity and document supported layouts`.

**Checkpoint F** — Run the complete suite and verify the only newly permitted
organization actions are supported by the task 14–16 fixtures. Record the
approved differences from checkpoint E before changing report storage.

### Stage G

#### Task 17 — Unify timelines and bound report inheritance

**Files** — `dvd_remux/evidence.py`, `review.py`, `diagnostics.py`,
`summary.py`, `cli.py`, `playback.py` and `conceal.py`. Extend
`tests/test_folders.py`, `tests/test_stabilization.py` and
`scripts/check_resources.py`.

**17a — Feasibility review before implementation**

- [ ] Reproduce the current cost using small, 32 MiB and 512 MiB generated
  reports, including legacy layouts. Measure read, merge and write separately
  in fresh processes. Record peak RSS, scratch storage, elapsed time and
  time to first usable result. Include many unrelated outputs and a large
  selected timeline. Verify results outside the measured process.
- [ ] Compare standard-library approaches with maintained streaming JSON
  readers such as `ijson`. Check Python 3.9+, supported platforms, packaging,
  license, maintenance, malformed input handling, complexity and the budget
  below. Use disposable experiments. Record why the simplest adequate
  approach works, including identity checks when hashes follow events.
- [ ] Require evidence of need and explicit approval before introducing a
  dependency or designing a custom parser. If no acceptable approach meets
  the budget, retain the working reader, document the open limit and defer
  the parser work. Continue independent improvements. Never silently drop
  events or claim the memory gate passed.

**17b — Timeline and reporting implementation**


- [ ] Add `test_review_time_domains` for title-relative drift, joined and
  split origins, reordered pictures, a missing following packet, skipped
  files, forced misalignment and nonzero MKV start time. Compare terminal
  examples and JSON timestamps. Unknown positions stay null. Keep
  approximate packet locations distinguishable from exact edit positions.
- [ ] Give `review.event` one conversion boundary for findings and playback
  positions. Keep each split MKV's origin independent. Preserve source and
  derivative provenance, stable order at equal times, per-track offsets and
  confidence. Derive summaries from the same measurements, including
  aggregate clock reset counts, warnings, repairs and locally made edits.
- [ ] Add `test_large_split_report_inheritance` with irrelevant outputs,
  many sector ranges, escaped strings, Unicode and entries crossing read
  boundaries. Verify task 4's selection rules and event-for-event agreement
  between small, large, legacy and newly generated reports. Test malformed
  tails and read failures without partial inheritance or false success.
- [ ] With an accepted approach, retain `evidence.spool` and `Rows` for
  provisional timeline rows. Bound memory even when fields arrive out of
  order. Apply task 4's candidate and conflict rules identically at all sizes.
  Validate the complete candidate before exposing any inherited rows.
  Discard malformed or ambiguous evidence with a warning. Avoid substring
  searches, assumptions about line layout and redundant production readers.
- [ ] Stream merged timeline rows through `write_json` while the spool is
  open for both derivative commands. Preserve stable ties and unknown times
  last. Avoid whole-list sorting and whole-report serialization. Keep the
  existing shape, hash the final bytes and include the sidecar in the
  manifest. Count derivative edits before inheriting source events.
- [ ] Run `python3 -m unittest tests.test_folders tests.test_stabilization tests.test_playback -v`
  and `python3 scripts/check_resources.py`. Compare 32 and 512 MiB generated
  reports in fresh processes. Require less than 32 MiB additional Python
  peak RSS between sizes for the new inheritance case, matching the existing
  fragmented-damage growth budget. Check counts and order outside the measured
  process. Commit the shared timeline and bounded reporting changes.

### Stage H

#### Task 18 — Characterize audio decisions and establish the sample timeline

**Files** — Proposed `dvd_remux/audio_repair.py`. Update `playback.py` and
`timebase.py`. Test in `tests/test_playback.py`, `tests/test_folders.py` and
`tests/test_stabilization.py`. Use temporary generated signals only.

- [ ] Build a small deterministic corpus with clean speech-like transitions,
  musical attacks, quiet passages, sustained tones, isolated steps, bursts
  of high-frequency energy, static, CRC-only damage, missing frames and
  transitions at window edges. Include one-channel defects in multichannel
  samples. Save exact expected edit spans for established cases and record
  uncertain perceptual cases for listening. Do not tune thresholds in this task.
  Before splitting the renderer, capture independently aligned floating-point
  reference samples, including both sides of each transition. Establish the
  prepared integer PCM to decoded FLAC comparison at each bit depth.
- [ ] Add `test_audio_alignment_contract` for supported AC-3, MPEG audio
  and PCM combinations. Include 48 and 96 kHz PCM, known and unknown
  speaker order, negative AC-3 priming, repeated rounded PCM timestamps,
  short frames, mismatched ledgers and a mostly rejected strict decode.
  Retain one audio and one video track as required by the playback tool.
- [ ] Extract `align_frames(packets, strict, fallback, audio_format)`.
  Validate ledger time bases, monotonic frame offsets, sample counts,
  complete PCM file sizes and correspondence with archive packets.
  Never pair ambiguous frame lists. Distinguish per-codec frame lengths
  from durations expressed in milliseconds. Preserve the existing AC-3
  1,536-sample and MPEG 1,152-sample fallback rules where applicable.
- [ ] Keep signed absolute sample positions through alignment. Convert
  durations using the actual rate. Preserve cumulative PCM tolerance of
  2 ms, existing compressed-frame rounding rules, the 20 ms maximum PCM
  crossfade and rejection of gaps over one second. Bound neighborhood reads
  and avoid retaining full decoded audio in memory. Audit rate assumptions
  with short final windows and truncated files.
- [ ] Run `python3 -m unittest tests.test_playback tests.test_folders tests.test_stabilization -v`.
  Require the same selected samples, timeline origins and rejected cases as
  the corrected baseline. Commit alignment and corpus coverage.

#### Task 19 — Separate acoustic assessment, edit selection and rendering

**Files** — `dvd_remux/audio_repair.py` and `playback.py`. Test in
`tests/test_playback.py` and `tests/test_folders.py`.

**Interfaces** — `assess_window(samples, neighbors, audio_format)` returns
measurements and reasons. `plan_edits(aligned, audio_format)` yields ordered
`AudioEdit` records with half-open sample ranges, channel scope, action and
evidence. `render_audio(edits, sources, destination, audio_format)` applies
only validated decisions. Preserve `prepare` as a compatibility adapter while
migrating callers.

| Action | Eligibility |
| --- | --- |
| Preserve | Prefer strict samples. Keep plausible tolerant samples from a rejected frame. |
| Smooth | An isolated step at a recovered decoder boundary, with usable neighbors. |
| Blend | A supported overlap on a verified PCM sample grid. |
| Interpolate | A bounded hole of at most 4 ms with usable samples on both sides. |
| Silence | Missing or disruptive audio where bridging is unsafe. Fade only at actual holes. |
| Reject | Uncertain sample placement, invalid evidence or an unsupported gap or overlap. |

- [ ] Add `test_edit_decisions_are_replayable`. Check each action, adjoining
  defects, silent boundaries, invalid samples and a brief retained consonant.
  A CRC failure alone must not mute a frame. Rate-dependent windows of
  4 ms equal 192 samples at 48 kHz and 384 at 96 kHz. Preserve the current
  detector's applicable codec paths. Do not turn it on for clean PCM.
- [ ] Isolate peak, RMS and first-difference measurements, neighboring
  clean-frame selection, median baselines and present thresholds.
  Keep format constants separate from tunable judgments. Preserve the
  existing 48 kHz decisions and document any rate-related discrepancy for
  independent review before changing audible behavior.
- [ ] Resolve conflicting intervals once. Merge adjoining holes, validate
  interpolation endpoints and keep one-millisecond smoothing and up to
  two-millisecond fades within available samples. Declare each action's
  full half-open range `[start, end)` by channel, including both fade shoulders,
  smoothing, crossfades, interpolation and silence. Separate the original
  damage interval from the intervention, which can extend into clean audio.
  Preserve individual reasons. Count overlapping samples once per channel
  and use the time union across channels for elapsed duration.
- [ ] Render with bounded windows. Compare all samples outside those ranges
  exactly to the independently aligned floating-point reference **before**
  quantization. Include neighboring samples and unaffected channels. Check
  duration, endpoints, retained suspect frames and every rendered action
  against fixture expectations. Deliberately extend a fade by one sample and
  require detection. Replaying the same source with fresh state must reproduce
  decisions and pre-quantization samples. Do not repeatedly process a derivative.
- [ ] Run `python3 -m unittest tests.test_playback tests.test_folders -v`.
  Commit the audio decision and rendering split. Treat detector tuning as a
  separate evidence-based follow-up if listening reveals a problem.

#### Task 20 — Verify playback derivatives and share publication safeguards

**Files** — `dvd_remux/playback.py`, `conceal.py`, `review.py` and
`remux.py`. Test in `tests/test_playback.py`, `tests/test_folders.py` and
`tests/test_stabilization.py`.

- [ ] Add `test_derivative_integrity_and_local_counts`. Exercise separate
  eligible split sources for each tool. Chain derivatives only if the next
  input independently satisfies that tool's prerequisites. Verify inherited
  events appear once and are excluded from the new edit count.
- [ ] Reduce `playback.convert` to probing, validated decoding, alignment,
  planning, rendering, encoding and verification calls. Preserve triangular
  dither for default 16-bit FLAC and the existing `--bits 24` conversion
  without the 16-bit dither filter. Check bit depth, rate, sample count,
  speaker order, start, packet continuity, alignment and final duration.
  Dither can change samples anywhere. At each depth compare the exact hash
  of that run's prepared integer PCM to FLAC decoded in the same integer
  format. Inject a one-sample mismatch. Verify copied video payloads and
  timestamps and exercise subtitle passthrough on a generated fixture.
- [ ] Keep picture concealment separate. Preserve exact selectable error
  locations, preceding unselected frame, 64-picture and 200 ms safeguards,
  FFV1 output, every decoded frame hash and PTS, and nonvideo packet hashes
  and timestamps. Retain failure on ambiguous or unavailable matches.
- [ ] Reuse existing preflight, staging, source digest rechecks and manifests
  across derivatives. Share only genuinely identical sidecar and publication
  steps. Inject an archive change, output collision, failed encode, bad
  sample hash and disk failure. No incomplete product set may be published.
- [ ] Run `python3 -m unittest tests.test_playback tests.test_folders tests.test_stabilization -v`.
  Compare 16/24-bit and multichannel cases, report lineage and originals.
  Commit derivative integration. Perform listening and viewing checks in task 22.

### Stage I

#### Task 21 — Separate donor qualification from sector selection

**Files** — `dvd_remux/rebuild.py` and `tests/test_folders.py`,
`tests/test_stabilization.py`. Keep `sectors.parse` and the approved
`.reconstructed` publication workflow unchanged.

- [ ] Add `test_donor_order_and_eligibility` for agreeing donors, an unrelated
  donor, conflicting valid sectors, unknown packets, zero-filled sectors,
  agreeing and conflicting partial tails, and insufficient anchors.
  Permute donor order. Compare recovered bytes and decisions by source
  identity, allowing the displayed donor indices to reflect argument order.
- [ ] Extract `select_sector(blocks)` for local decisions and
  `qualify_donor(stats, base_size, donor_size)` for whole-file evidence.
  Keep the aligned maximum length, minimum 16 sectors per input, media
  anchors in at least three quarters, at least eight distinct matching
  media blocks and the existing disagreement limit. A conflicting partial
  prefix vetoes replacement. No voting among conflicting intact candidates.
- [ ] Preserve streaming hashes, the preview pass, confirmation, second-pass
  comparison and output digest. Reject the whole proposal if any required
  donor fails. Never silently drop an invalid donor or present a provisional
  replacement as verified. Do not add another full pass.
- [ ] Run `python3 -m unittest tests.test_folders tests.test_stabilization -v`.
  Require unchanged accepted bytes, refusal behavior and manifest checks.
  Commit the donor separation.

### Stage J

#### Task 22 — Qualify the complete workflow and document the result

**Files** — Review `README.md`, `docs/usage.md`, `docs/recovery.md`,
`docs/verification.md`, `docs/playback.md`, `docs/development.md`,
`docs/release.md`, `CHANGELOG.md` and `.github/workflows/ci.yml`.
Update only material affected by implementation. Preserve the historical
stabilization record. No release, hosted upload, push or tag is implied.

- [ ] Run the following independent cases in fresh directories. For compatible
  multi-title inputs exercise joined and explicit split archives with and
  without `--report`. Check report inheritance only when a matching report
  exists. Both derivative tools always write their own reports and manifests.

| Extracted fixture or injected condition | Required outcome |
| --- | --- |
| Clean compatible discs with authored chapters and real subtitle streams | Verify order, chapter positions, tracks, language, palette, payloads and timing for joins and splits. |
| Mixed folders with a supported shared manager | Accept and decline sharing separately. Check recipients, menu selection and complete copy coverage after consent. Decline final organization separately and require no writes. |
| Sustained reset shared by supported MPEG video and AC-3 audio only | Recover and verify the corrected timeline and joins against pristine anchors. |
| Same sustained reset with a real subtitle stream | Reject unsupported correction even with force. No archive publication. |
| AC-3 CRC damage alone with an otherwise usable decode | Stop by default. Recover as damaged, verify a listening copy and check retained useful samples. Audio damage alone cannot qualify for picture concealment. |
| Isolated timestamped video decode error with a matching frame and a preceding unselected picture within limits | Recover as damaged, select the error and verify FFV1 frame holds, PTS and untouched nonvideo streams. Reject a missing or ambiguous selection separately. |
| DVD PCM needing a packet clock filter | Reject in preview and execution under `--recover`, including with force. Preserve any previously verified organization. |
| Missing metadata or conflicting indexes | Check fallback on usable files. For blocking ambiguity withhold the whole copy, preserve independent findings, warn and allow existing remux behavior where eligible. Strict stops on warnings. |
| Eligible packet or audio mismatch, then the same mismatch plus a mandatory failure | Only forced recovery can publish the first as damaged. No mode may publish the second. |
| Independent donor rebuild and standalone program extraction | Recheck donor permutations and conflicting sectors, and retain exact-index requirements for program extraction. |

- [ ] Repeat the three defect reproductions. Reconcile source inventory,
  choices, actual targets, hashes, timing, diagnostics, edits and terminal
  totals with each applicable report. Check every manifest, including skipped
  inputs where applicable. Corrupt a disposable product and require detection.
- [ ] Run all final checks below and record tested revisions and limits.
  Update the code map, user examples and release checklist. Describe PCM
  limitations, split report matching, large timeline handling and uncertain
  acoustics. Commit the validation record and documentation.

## Final checks and rollback

Run from a checkout with spaces in its path. Run the project checks and full
suite on the supported CI combinations (Linux with Python 3.9 and macOS with
Python 3.14 at the baseline). Record versions, failures and skips. Require
zero skipped tests. Use the existing Linux resource job for the larger check.

```sh
git diff --check
python3 --version
ffmpeg -version
ffprobe -version
python3 scripts/check_project.py
python3 -m unittest discover -v
python3 scripts/check_resources.py
```

- [ ] Confirm clean ineligible collections never prompt. Reject unapproved
  dependencies, repeated full VOB scans for grouping and production use of
  exhaustive permutations.
  Instrument the audit in tests to count NAV scans. Keep verification reads
  independent. Measure elapsed time and peak memory on 2, 8 and 32 synthetic
  discs with both distinct and competing maps. Compare against task 1 on the
  same machine. Investigate regressions before release. The existing resource
  check measures fragmented damage, so it cannot substitute for this exercise.
- [ ] Review the final call graph. One owner must decide each of NAV eligibility,
  sector coverage, placement, sharing, plan validation and publication.
  `audit` coordinates evidence and placement. The workflow owns execution. No second planner, generic rules
  engine, unbounded command execution or fixture-specific production branches.
- [ ] If authorized private fixtures are available, compare read-only previews
  for a mixed pair, a shared parent and a missing-middle VOB. Verify recipient
  lists, inventory totals and refusal reasons. Use disposable copies for any
  write tests. Follow the [manual checks](../../release.md#manual-media-checks-before-a-stable-release)
  for actual playback. State untested limits explicitly.
- [ ] Compare the final change set against all stage reviews, especially B, C, E and F. Explain every
  new offer or withheld action. If grouping broadens an unsafe offer, revert
  the affected behavior commits in reverse dependency order and retain the
  parity refactor and regression fixtures. Never delete or rewrite a user's
  published archive as part of rollback.

- [ ] Compare declared playback interventions and untouched aligned float
  samples before quantization to checkpoint B. Verify prepared integer PCM
  against decoded FLAC separately for both depths. Listen to consonants,
  music, quiet sections and decoder boundaries. Inspect frame holds, visible
  claps, joins, chapters and unusual PCM or subtitle layouts. Record missing
  fixtures as untested. Measurements alone cannot establish perceived sync.
- [ ] Recheck donor decisions, simultaneous changes, PCM preview, split
  inheritance and memory measurements. Apply the [recovery matrix](#media-and-recovery-decisions)
  to every publication. Mandatory failures always block the affected product.
  Only `--recover --force` can accept the listed packet or audio mismatches,
  with each exception recorded and the result marked damaged. If a refactor
  fails, revert its dependent changes to the last passing checkpoint.
  Preserve independent fixes and their tests.
- [ ] Repeat task 1's measurements with the same fixtures and method. Compare
  decision ownership, conversion sites, duplicate branches, dependencies,
  adapters, call paths, tests, runtime, peak memory and scratch use. Explain
  any increases and remove unused layers and transitional paths. Verify that
  independent checks still catch deliberately wrong repairs. Retain essential
  format checks, checksums and staging. No line-count target justifies
  obscuring domain rules.

**Completion criterion** — All three reproductions pass as regression tests.
Equivalent supported DVD layouts produce equivalent placements, unrelated
groups no longer suppress legitimate offers and uncertain ownership stays
explicit. Preview catches known incompatibilities. Every published target
has a traceable verification result. Archive, derivative, terminal and report
evidence agree on timing, damage and interventions. All intended differences from
the reference are measured and documented. Each stage review is recorded.
Any unmet acceptance gate, including report memory, remains explicitly open
and precludes declaring this plan complete.
