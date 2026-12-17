# Maintainer release checklist

[Development](development.md) · [Stabilization plan](stabilization-plan.md) · [Changelog](../CHANGELOG.md)

Use this checklist to evaluate a candidate commit. Repository visibility,
tagging and publishing are separate maintainer decisions. Record each check
as passed, failed or untested, with a short reason. Keep media and detailed
reports in private scratch storage.

## Public repository checks

- [ ] Recheck the four P1 regressions in the [stabilization plan](stabilization-plan.md).
  Confirm that a passing hash check cannot hide reported source or timing risks.
- [ ] Review the complete history intended for publication, including tags
  and branches, for personal recordings, reports, local paths and secrets.
  Ignore rules only affect untracked files.
- [ ] Check the [license](../LICENSE), [contribution guide](../CONTRIBUTING.md),
  README, issue template and pull request template. Confirm that the project
  explicitly selects `AGPL-3.0-only` and ships the unmodified license text.
- [ ] Check the README installation instructions from a fresh clone and
  describe known limitations and supported environments accurately.

## Automated validation

Run from an unmodified checkout of the candidate.

```sh
git status --short --branch
git rev-parse HEAD
python3 --version
ffmpeg -version
ffprobe -version
./vob2mkv --help
python3 vob2mkv.py --help
python3 -m pip install -r requirements.txt
python3 scripts/check_project.py
python3 -m unittest discover -v
python3 scripts/check_resources.py
```

- [ ] Record the actual results on macOS and Linux and the Python and
  FFmpeg versions used. Record skipped tests and unsupported tool builds.
  Check any hosted CI results against the same commit.
- [ ] Smoke-test the launcher from another working directory and a checkout
  path containing spaces. Follow the [quick start](../README.md#make-your-first-archive).
  Repeat with and without JSON, using fresh output names.
- [ ] Verify a generated manifest with `./vob2mkv "/path/to/output.sha256"`.
  Change only a disposable fixture copy and confirm the check fails.
- [ ] Test destination collisions, interrupted publication and insufficient
  space. Verify the source files and any existing destination remain intact.
- [ ] Measure memory, elapsed time and scratch storage for the fragmented
  damage cases in the plan. Include runs with and without a report.

## Manual media checks before a stable release

Use authorized, already extracted DVD folders. A disc or ISO is unnecessary.
Work from disposable copies. Keep a separate baseline of original hashes.

| Case | What to verify |
| --- | --- |
| Mixed collections | Check nested manager offers, separate consent, complete file coverage and a fresh audit of organized copies. Confirm competing unresolved NAV maps block copying. |
| Moved split archives | Move a disposable collection intact. Check each derivative inherits only its own history, including when outputs have equal hashes. |
| Clean and damaged multi-disc recordings | Inspect ordering, every join, chapter starts, the last frame, packet checks and timing warnings. |
| Audio repairs | Listen before, during and after flagged intervals. Compare speech or visible claps near the beginning, middle and end. Check that quiet useful sound survives and repairs introduce no new clicks. |
| Multiple audio tracks | Check each archive track, language, channel layout and offsets. Confirm the single-audio playback tool rejects unsupported layouts clearly. |
| Picture concealment | Seek to a reported error. Confirm the held picture covers only the intended interval and audio remains aligned. |
| Multi-angle or branching material | Compare the chosen chain with known playback order. Confirm unsupported interactive behavior is reported. |
| Real alternate extractions | Compare the reconstruction ledger with known good sectors. Check donor disagreements and partial tails. |
| Unusual subtitles and DVD PCM | Check subtitle colors and language mappings. Compare canonical decoded samples for 20-bit PCM and verify multichannel ordering. |
| Network storage | In an isolated test share, check interrupted writes, low space and unavailable hard links. Confirm that no incomplete output set is presented as verified. |

Record unavailable cases as validation limits. Restrict compatibility claims
to the evidence collected. Automated checks cannot replace watching and listening.

## Prepare a release

- [ ] Resolve outstanding stable-release items or narrow the stated support
  scope and explain the remaining limitations. Review the exact diff and
  test evidence for the candidate.
- [ ] Move completed entries from [Unreleased](../CHANGELOG.md#unreleased)
  into a dated version section, retain an Unreleased heading and remove
  pre-release wording when it becomes obsolete.
- [ ] Check relative links, example commands, output paths, exit codes,
  included source and license files. Confirm that the candidate still has a
  clean working tree and matches the reviewed commit.
- [ ] Record the version, commit, tool matrix, manual checks, unresolved
  risks and release decision. Tag and publish only after maintainer approval.
