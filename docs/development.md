# Development and testing

[Project overview](../README.md) · [Command reference](usage.md) · [Verification](verification.md)

## Run the tests

From the checkout, use the same Python and FFmpeg installation as the
command line. No package installation or source recordings are needed.

```sh
python3 -m unittest discover -v
```

For a narrower check, select a test module.

```sh
python3 -m unittest tests.test_indexes
python3 -m unittest tests.test_recovery
python3 -m unittest tests.test_folders
python3 -m unittest tests.test_playback
```

Tests build synthetic navigation tables and generate short recordings with
FFmpeg's `lavfi` sources in temporary directories. A minimal FFmpeg build
may lack the required encoders, filters or muxers. The suite exercises
MPEG-2 video, AC-3, MP2, DVD PCM, FLAC, FFV1, VOB and Matroska, including
the `setts` bitstream filter and `freezeframes` video filter.

## Code map

| Stage | Modules | Responsibility |
| --- | --- | --- |
| Invocation | [cli](../dvd_remux/cli.py), [summary](../dvd_remux/summary.py) | Parse arguments, coordinate execution, print findings and optionally write JSON. |
| File selection | [discovery](../dvd_remux/discovery.py), [indexes](../dvd_remux/indexes.py) | Traverse folders, identify duplicates, match navigation evidence and verify approved copies. |
| Title planning | [analysis](../dvd_remux/analysis.py), [authored](../dvd_remux/authored.py) | Probe partial and joined streams, group titles and read bounded DVD metadata. |
| Source inventory | [sectors](../dvd_remux/sectors.py), [clocks](../dvd_remux/clocks.py) | Inspect DVD packs and construct packet-level timestamp corrections. |
| Assembly | [remux](../dvd_remux/remux.py) | Plan destinations, build FFmpeg input and chapter metadata, stage outputs and publish without overwriting. |
| Verification | [verification](../dvd_remux/verification.py), [timing](../dvd_remux/timing.py), [diagnostics](../dvd_remux/diagnostics.py) | Verify stream content, compare presentation timestamps and locate decoder errors. |
| Evidence | [review](../dvd_remux/review.py), [fixity](../dvd_remux/fixity.py) | Map findings onto the final timeline and write or check relative SHA-256 manifests. |
| Optional recovery | [program](../dvd_remux/program.py), [rebuild](../dvd_remux/rebuild.py) | Extract a selected program or reconstruct damaged sectors from corresponding copies. |
| Playback | [playback](../dvd_remux/playback.py), [conceal](../dvd_remux/conceal.py) | Make and verify separate audio or video derivatives. |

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
