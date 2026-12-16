# Contributing to vob2mkv

Small, focused changes are welcome. See the [stabilization plan](docs/stabilization-plan.md)
for test evidence and limits and the [development guide](docs/development.md) for a code map.

## Report a problem

Include the command with anonymized paths, your operating system, Python
and FFmpeg versions, the expected result and the relevant terminal summary.
For timing problems, include the player timestamp and whether the issue is
present in the source, archive or playback copy.

Use synthetic examples whenever possible. Keep home movies, disc images,
raw reports, manifests and identifying filenames out of issues and pull
requests. If a report is useful, redact a separate excerpt. Keep the original
unchanged so its manifest remains valid.

## Submit a change

1. Create a branch from `main`. Describe the behavior you want to change.
2. For a bug fix, add a small regression test that fails on the old behavior.
   Use a temporary directory and generated fixtures.
3. Keep the originals untouched, preserve explicit copy confirmation and
   test failure cleanup. Check the summary with and without `--report`.
4. Run `python3 -m unittest discover -v` from the checkout. Include the
   environment, results and any untested cases in the pull request.
5. Update the relevant guide and [unreleased changes](CHANGELOG.md#unreleased)
   for user-facing changes. Check the diff for private data.

Only submit work you have the right to contribute. Contributions are
provided under the project's [GNU AGPL version 3 only](LICENSE).
