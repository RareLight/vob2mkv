# Changelog

## Unreleased

### Initial implementation

- Recursively join extracted DVD recordings or split incompatible titles.
- Audit title-set indexes and offer verified, separately organized copies.
- Recover supported clock resets and import available DVD chapter markers,
  language tags and subtitle palettes.
- Compare packet content and timing, check decoding and write checksum
  manifests. Print a terminal summary and optionally save a JSON report.
- Provide separate tools for program selection, reconstruction from matching
  extractions, audio repair and picture concealment.

### Verification and recovery fixes

- Preserve valid presentation times during supported decode-clock repairs,
  compare unaffected timestamps independently and flag temporary source drift.
- Check AC-3 CRCs and native video timing. Reject incomplete decoder runs.
  Preserve usable audio from high-error recordings in listening copies.
- Recheck folder membership and manifest coverage. Keep requested manager
  menus during organization and reject conflicting partial-sector donors.
- Exclude interactive cells from automatic chapters. Align playback review
  times across derivatives, including nonzero recording origins.
- Stream archive evidence, estimate scratch space by filesystem and run
  regression, documentation and resource checks in GitHub Actions.

### Project documentation

- License the project under GNU AGPL version 3 only.
- Add contribution guidance, issue and pull request templates, and a release
  checklist.
- Record regression coverage and remaining validation limits in the
  [stabilization plan](docs/stabilization-plan.md).

No stable release has been tagged.
