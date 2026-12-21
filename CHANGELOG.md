# Changelog

## Unreleased

### Console reports

- Align summary fields, wrap long values and explain automatic splits.
- Show which files block reorganization, including competing indexes,
  overlapping VOBs and gaps in sector coverage. Include the blocking reasons
  in `index_audit.blockers` in the optional JSON report.

### Corrections

- Stop recovery when a media probe is interrupted or fails for an unknown
  or operational reason. Preserve recognition of MPEG fragments.
- Check FLAC frame timestamps against elapsed samples so temporary drift
  cannot pass by returning to the expected end time.
- Exclude prior playback history when a sibling manifest fails to verify
  the MKV and report. Preserve local edits and warn.
- Allow exact copy proposals in strict previews. Stop strict runs before
  copying when index matches are inferred or shared ownership is uncertain.
- Publish organized files without replacing concurrent additions. Keep
  unexpected files during rollback and warn when cleanup is incomplete.
- Reject interleaved units with unknown or inconsistent angle identities.
- Use the audited index for program selection and recheck program and
  reconstruction inputs before publishing files.
- Include organized copies and destination conflicts in dry runs. Show
  the selected copy size after shared manager choices.
- Check the full decoder log so earlier media damage cannot hide a later
  fatal scan error during recovery.
- Block reorganization consistently when a loose manager menu and a
  proposed repair occur in different folders, regardless of folder order.
- Detect DVD PCM bit depth changes before remuxing. Recovery splits titles
  of different precision in either order.
- Resolve independent discs before mixed title assignments. Allow separate
  consent for nested shared managers while checking the full collection.
- Measure simultaneous A/V changes together and reject unsupported DVD
  PCM clock repairs in preview.
- Match split MKVs to verified collection reports after relocation. Stream
  prior history with ijson and sort events on disk.
- Record edited sample intervals and per-channel totals for listening copies.
  Verify FLAC sample counts and copied subtitle content and timing.
- Reject nonfinite packet timestamps and stop on missing decoders and
  unclassified scan failures even during forced recovery.
- Withhold ambiguous manager swaps when unrelated discs are present.
  Report failed copy verification when the last inventory check fails.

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
- Recheck folder membership and manifest coverage. Reject conflicting partial-sector donors.
- Preserve DVD manager files and menu footage in organized copies regardless
  of MKV menu selection. Check title references and menu navigation, recover
  supported index pairs and report file coverage and ambiguous placement.
- Use manager title references, sector limits, program chains and stream
  attributes to place mixed title sets when there is one supported assignment.
  Show placement totals in the summary and candidate evidence in the report.
- Offer separately approved copies of a compatible shared manager for
  simple DVD collections. Label inferred reconstructions and verify each copy.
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
