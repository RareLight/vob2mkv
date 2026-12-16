# Stabilization plan and validation record

[Development](development.md) · [Release checklist](release.md) · [Verification](verification.md)

The initial review covered `e9ae1aa`. Its 59 tests passed but missed failure
cases involving corrupted clocks, audio and changing folders. The fixes and
generated regression tests landed in
[6a9753b](https://github.com/RareLight/vob2mkv/commit/6a9753b6b8e1db9035bf2a1700d7f3ab40a85316).
The project remains pre-release. Public availability does not establish
perceptual synchronization or compatibility with every DVD.

## Implementation record

The numbers correspond to the review. The tests below passed locally.
See the [regressions](../tests/test_stabilization.py), [remux tests](../tests/test_recovery.py),
[folder tests](../tests/test_folders.py) and [index tests](../tests/test_indexes.py).

| Finding | Change and evidence |
| --- | --- |
| 1 · Presentation times | `test_dts_only_run_keeps_pristine_presentation` shifts 60 video DTS values by 200 ms. Output PTS match a pristine remux. Reordered timestamps and an ambiguous return are tested separately. |
| 2 · Audio damage | `test_crc_damage_is_visible_in_every_mode` changes ten AC-3 CRCs. Default and strict modes stop. Recovery retains the packets and reports the damaged audio. Standalone inspection flags it too. |
| 3 · Temporary drift | `test_drift_returns_to_original_offset` catches both 15 and 22 ms ramps despite matching endpoints. Strict publication stops. The warning and timeline identify the peak. A second test covers constant delay, reordering, shared resets and a one-track gap. |
| 4 · Source inventory | `test_inventory_changes_stop_publication`, `test_replacement_removal_and_organized_mutation` and `test_split_manifest_and_inventory` cover added files, replacements, removals, organized copies and changing every manifest entry. |
| 5 · False decode warnings | `test_native_timebase_decode` passes a valid 24 ms timestamp adjustment. `test_failed_diagnostic_process_is_fatal` rejects failed inspection. The picture concealment test still locates actual corruption. |
| 6 · Partial audio decode | `test_tolerant_pass_survives_high_error_rate` rejects 98 of 126 frames in the strict pass, keeps useful tolerant samples and verifies FLAC and video. Failed processes, truncated ledgers and empty output stop conversion. |
| 7 · Donor conflicts | `test_partial_donor_veto` retains the base on a conflicting 1,024-byte prefix in either donor order. An agreeing prefix permits repair. |
| 8 · Manager menus | `test_organization_keeps_requested_manager` verifies selection and manifest coverage. `test_menus_preview_refusal_and_ambiguous_placement` checks defaults, refusal and ambiguous placement. |
| 9 · Playback origin | `test_playback_origin` puts a damaged packet at 1.024 seconds on the player clock despite a five-second container offset. `test_video_concealment_verifies_frames_and_preserves_archive` checks the offset picture hold. |
| 10 · Fragmentation | [Resource checks](../scripts/check_resources.py) verify exact source and timeline totals and order. See measurements below. |
| 11 · Interactive chapters | `test_interactive_chains_are_not_trusted` rejects cell commands and stills. `test_angle_uses_dsi_ids_and_rejects_bad_extents` covers explicit angle selection. |
| 12 · Storage | `test_disk_reserves_and_independent_volumes` checks 96 kHz multichannel estimates, shared and separate volumes, reserve boundaries and unknown output sizes. `test_full_disk_rolls_back_evidence_and_media` simulates a failed report write. |

The three cross-cutting recommendations are covered by the
[CI workflow](../.github/workflows/ci.yml), the shared
[verification decision](../dvd_remux/verification.py) and the
[license](../LICENSE), [contribution guide](../CONTRIBUTING.md), templates
and [release checklist](release.md). The [report guide](verification.md)
explains each result, including unavailable evidence and forced mismatches.

## Test matrix

- Local macOS with FFmpeg and FFprobe 9.1, Python 3.9.6 and 3.15.3.
  Both interpreters passed all 79 tests without skips.
- [Hosted results by commit](https://github.com/RareLight/vob2mkv/actions/workflows/ci.yml)
  cover Linux and macOS. Each job records its tool versions. Check the run
  for the specific commit under consideration before relying on it.

## Fragmented input measurements

The fixture has a two-second playable prefix followed by alternating
zero-filled and invalid 2,048-byte sectors. Each measurement uses a fresh
Python process on the same Mac with Python 3.9.6. RSS excludes child
processes. Database size measures SQLite pages and excludes logs, staged
outputs and the final report. Elapsed time is in seconds.

| Added MiB | Ranges | Database MiB | No report RSS MiB | Seconds | Report RSS MiB | Seconds |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 0 | 0.01 | 18.66 | 0.25 | 18.64 | 0.24 |
| 32 | 16,384 | 9.29 | 21.89 | 1.58 | 21.92 | 1.54 |
| 128 | 65,536 | 37.37 | 23.69 | 4.58 | 23.83 | 4.44 |
| 512 | 262,144 | 152.59 | 23.75 | 16.14 | 21.81 | 16.33 |

The 32 to 512 MiB growth stayed below the 32 MiB budget in both modes.
The benchmark covers fragmented sector reports. Decoder message volume,
duration, number of tracks and playback tools loading a prior JSON report
can also affect memory use.

## Remaining validation

Use the [manual checks](release.md#manual-media-checks-before-a-stable-release)
before a stable tag. In particular, compare playback around real joins and
repairs and listen to quiet speech. Confirm unusual subtitle palettes,
20-bit multichannel DVD PCM, branching and multi-angle discs, real alternate
extractions and interrupted network storage with appropriate fixtures.
Generated tests and packet measurements cannot establish those results.
