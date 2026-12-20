# Recovery and playback verification plan

[Development](../../development.md) · [Recovery](../../recovery.md) · [Verification](../../verification.md) · [Playback](../../playback.md)

Baseline `fe2ed06` on 2026-12-20. Keep the Python 3.9 floor, existing CLI,
report keys, copy consent and staged publication. Use generated recordings
and disposable folders throughout. No new dependencies or data migration.

## 1. Keep failed probes from removing footage

A killed FFprobe process caused recovery to skip a playable second VOB
with a damaged prefix. The remaining 4.032 seconds passed verification
even though the complete recording lasted 8.064 seconds.

- Request structured FFprobe errors in `analysis.probe`. Allow only
  recognized end-of-file and invalid-media results into the existing
  pack and fragment checks. Stop on signals, I/O errors, malformed output
  and unknown failures. Include the input and reason in the diagnostic.
- Test the interrupted second probe with recovery and forced recovery.
  Require failure before publication. Retain tests for invalid input,
  tiny fragments and normal recovery of the prefixed recording.

## 2. Verify listening copies against elapsed samples

A 20-second FLAC copy drifted 104 ms and returned to its correct end time
with identical samples. Comparing adjacent packet times alone missed it.

- In `playback.verify_playback`, measure frame starts against the initial
  sample position plus all preceding decoded samples. Keep integer sample
  units, allow millisecond timestamp rounding and check continuity, total
  sample count and end position. Keep the independent PCM hash check.
- Retain the original video, audio data and endpoints while introducing
  gradual drift in a test copy. Require rejection. Accept clean 48 and
  96 kHz copies, including fractional millisecond frame lengths.

## 3. Check sibling history against its manifest

An edited report failed its original checksum yet supplied events to a
new listening copy. Both playback tools use `review.report_candidates`.

- Reuse the manifest lookup for the known MKV and report names only.
  Pass the expected digest to the streaming report reader. Reject
  conflicting, incomplete or ambiguous bindings with a warning and
  retain local events. Never follow manifest entries to other files.
- Verify intact and edited siblings, standalone reports without manifests,
  duplicate entries and relocated split collections. Check the derivative
  manifest and local edit counts.

## 4. Apply strict warnings consistently

Preview treated an exact proposed rename as a warning, while execution
treated it as a copy operation. An inferred match could lose its warning
when combined with a rename.

- Separate audit warnings from copy proposals at their source. Preserve
  the combined `index_audit.issues` field and display proposed operations.
  Apply the same warning decision in preview and execution.
- Verify strict preview reaches planning on an exact match without
  prompting or writing. Verify inference and unresolved evidence still
  stop strict runs. Keep confirmation mandatory for execution.

## Completion checks

Reproduce each issue before changing its implementation. Run focused
regressions after each fix, update the guides and unreleased changelog,
then run `python3 scripts/check_project.py`, `python3 -m unittest discover -v`
and `git diff --check`. Inspect changes for accidental scope or private
data. These independent fixes can be reverted individually. Automated
timing checks cannot establish perceptual lip sync on real recordings.
