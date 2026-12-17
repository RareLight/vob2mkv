# Development and testing

[Project overview](../README.md) · [Command reference](usage.md) · [Verification](verification.md)

## Working on a change

Start with the [contribution guide](../CONTRIBUTING.md) and check the
[stabilization plan](stabilization-plan.md) for regression fixtures,
measurements and remaining validation limits.
See the [implementation plan](superpowers/plans/2026-12-16-dvd-reconstruction-refactor.md)
and [local checks](implementation-checks.md) for the current refactor.
Use the [release checklist](release.md) for candidate builds.

Keep core remuxing on the standard library and the Python 3.9 compatibility
floor. Keep media fixtures reproducible with FFmpeg or small byte sequences
constructed in tests. Use `tempfile.TemporaryDirectory` for generated media.
A test should never depend on an existing home video, a mounted drive or a
particular checkout path.

When changing verification, compare against a pristine reference as well as
the proposed repair plan. Check default, strict and recovery behavior, and
exercise forced recovery separately when relevant. Verify that the input
bytes are unchanged and that unsupported cases fail with a useful message.
Report automated measurements separately from listening and viewing results.

## Run the tests

From the checkout, use the same Python and FFmpeg installation as the
command line. Install the pinned streaming reader in a virtual environment
with `python3 -m pip install -r requirements.txt`. No source recordings are needed.

```sh
python3 scripts/check_project.py
python3 -m unittest discover -v
```

[Project checks](../scripts/check_project.py) exercise both launchers, compare
help with the command reference, check local links and verify a disposable
archive and manifest. The [CI workflow](../.github/workflows/ci.yml) runs from
a checkout path containing spaces. It rejects skipped tests. A separate job runs
`python3 scripts/check_resources.py`. Allow several GiB for temporary media,
database pages and reports. The benchmark measures peak Python RSS in fresh
processes. It excludes FFmpeg child processes and validates report order
outside the measured process.

For a narrower check, select a test module.

```sh
python3 -m unittest tests.test_indexes tests.test_managers tests.test_placement tests.test_shared
python3 -m unittest tests.test_recovery
python3 -m unittest tests.test_folders
python3 -m unittest tests.test_playback
python3 -m unittest tests.test_stabilization
```

Tests build synthetic navigation tables and generate short recordings with
FFmpeg's `lavfi` sources in temporary directories. A minimal FFmpeg build
may lack the required encoders, filters or muxers. The suite exercises
MPEG-2 video, AC-3, MP2, DVD PCM, FLAC, FFV1, VOB and Matroska, including
the `setts` bitstream filter and `freezeframes` video filter.

## Code map

| Stage | Modules | Responsibility |
| --- | --- | --- |
| Invocation | [cli](../dvd_remux/cli.py), [workflow](../dvd_remux/workflow.py), [summary](../dvd_remux/summary.py) | Parse arguments, coordinate execution, print findings and optionally write JSON. |
| File selection | [discovery](../dvd_remux/discovery.py), [DVD readers](../dvd_remux/dvd_reader.py), [indexes](../dvd_remux/indexes.py), [organization](../dvd_remux/organization.py), [managers](../dvd_remux/managers.py), [placement](../dvd_remux/placement.py), [shared managers](../dvd_remux/shared.py) | Traverse folders, identify duplicates, match navigation and manager evidence, and verify approved copies. |
| Title planning | [analysis](../dvd_remux/analysis.py), [authored](../dvd_remux/authored.py) | Probe partial and joined streams, group titles and read bounded DVD metadata. |
| Source inventory | [sectors](../dvd_remux/sectors.py), [clocks](../dvd_remux/clocks.py), [timebase](../dvd_remux/timebase.py) | Inspect DVD packs and construct packet-level timestamp corrections. |
| Assembly | [remux](../dvd_remux/remux.py) | Plan destinations, build FFmpeg input and chapter metadata, stage outputs and publish without overwriting. |
| Verification | [verification](../dvd_remux/verification.py), [timing](../dvd_remux/timing.py), [diagnostics](../dvd_remux/diagnostics.py), [findings](../dvd_remux/findings.py) | Verify stream content, compare presentation timestamps and locate decoder errors. |
| Evidence | [evidence](../dvd_remux/evidence.py), [review](../dvd_remux/review.py), [fixity](../dvd_remux/fixity.py) | Map findings onto the final timeline and write or check relative SHA-256 manifests. |
| Optional recovery | [program](../dvd_remux/program.py), [rebuild](../dvd_remux/rebuild.py) | Extract a selected program or reconstruct damaged sectors from corresponding copies. |
| Playback | [playback](../dvd_remux/playback.py), [audio repair](../dvd_remux/audio_repair.py), [conceal](../dvd_remux/conceal.py) | Make and verify separate audio or video derivatives. |

The launcher `vob2mkv` is a relative symlink to [vob2mkv.py](../vob2mkv.py).
Keep paths relative to the checkout or resolve them from the user's inputs.
The companion commands use `python3 -m dvd_remux.<module>` from the checkout.

## Review checklist

- Keep source media and generated reports out of Git. Reports can contain
  personal paths, recording names and hashes. Use synthetic fixtures for
  reproducible tests.
- Exercise clean and damaged inputs, preview and publication, refusal to
  overwrite, and the existing output locations. A failed remux must leave
  originals intact.
- Compare summary counts with the underlying evidence. A warning about a
  source file and a mismatch introduced during remuxing have different causes.
- Test a fresh checkout from another directory when changing launchers,
  discovery or output paths. Run the command examples and check links after
  moving documentation.

## Validation limits

Synthetic tests exercise interleaved angle selection, competing donor
sectors and subtitle metadata. Real-world branching titles, alternate
extractions, unusual subtitle mappings and 20-bit DVD PCM still need
broader coverage. Automated checks cannot establish perceptual lip sync,
the audibility of an edit or whether a missing scene was ever extracted.
