# vob2mkv

Turn a folder of extracted DVD video files into a verified MKV. Give
`vob2mkv` the parent folder of a multi-disc recording to join it in playback
order, or keep the titles separate. It works with local, unencrypted VOB
files even when the disc, ISO image or DVD indexes are missing.

- **Preserve the original media.** Compressed tracks are copied without
  re-encoding. DVD linear PCM is unpacked losslessly. Source files stay in place.
- **Recover damaged recordings.** Check for mixed-up files, repair supported
  clock resets and locate decoding errors on the finished timeline.
- **Check what changed.** Every remux checks stream layout, packet counts,
  content hashes, audio/video timing and decoding. The terminal summary
  distinguishes source damage from changes introduced during conversion.

> **Pre-release** — Keep your originals. A verified copy can contain source
> damage. Review warnings, listen around edits and check synchronization
> at joins. See the [validation record and limits](docs/stabilization-plan.md).

## Install

Use Python 3.9 or newer with `ffmpeg` and `ffprobe` on your PATH. Use a full
build with the [required codecs and filters](docs/development.md). We recommend
FFmpeg 6.1.1 or newer. Version 5.1.9 failed clock repair and PCM playback
checks in [local testing](docs/implementation-checks.md#j--integrated-checks).

Core remuxing uses the Python standard library. Inheriting an archive report
in a playback copy also requires [ijson](https://pypi.org/project/ijson/3.4.0.post0/).

On macOS with Homebrew, install any missing dependencies.

```sh
brew install git python ffmpeg
```

Clone the repository and check the commands from the project directory.

```sh
git clone https://github.com/RareLight/vob2mkv.git
cd vob2mkv
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 --version
ffmpeg -version
ffprobe -version
./vob2mkv --help
```

You can also run `python3 vob2mkv.py`. Keep the `dvd_remux` directory beside
the script. To use `vob2mkv` from any directory, run `export PATH="$PWD:$PATH"`
from the checkout for the current shell session.

## Make your first archive

Choose a folder containing **one recording**. The scan includes subfolders.
Replace the example path with your own and preview the order first.

```sh
./vob2mkv "/path/to/Show" --dry-run
./vob2mkv "/path/to/Show" --chapters --report
```

The second command writes these files inside `Show`.

| File | Purpose |
| --- | --- |
| `output.mkv` | Joined video with available DVD chapters or title markers |
| `output.sha256` | Checksums for the source files, archive and any requested report |
| `output.report.json` | Optional detailed record of inputs, decisions and verification |

Existing files are never overwritten. A bare output name such as
`"Concert.mkv"` goes in the input folder. If an index check suggests moving
or renaming files, you can approve verified copies in `organized/`.
The copy preserves all discovered VOB, IFO and BUP files, including
disc-level `VIDEO_TS.*` files. Menus stay out of the MKV unless you pass
`--include-menus`. Declining stops the remux. Check the
[manager audit](docs/recovery.md#disc-manager-files) before relying on
the organized folder as an archive.

## If the recording is damaged

For an internal clock reset, preview recovery and then use a fresh output name.

```sh
./vob2mkv "/path/to/Show" --recover --dry-run
./vob2mkv "/path/to/Show" --recover --chapters --report "Recovered.mkv"
```

**Read the run summary.** Recovery can skip unrecognizable files, split
incompatible titles or retain a damaged recording. Matching checksums can
coexist with decoding errors already present in the source. Keep your
originals and check playback around joins and reported timestamps.

## Documentation

| I want to… | Guide |
| --- | --- |
| Choose options, control ordering or split titles | [Command reference](docs/usage.md) |
| Resolve mixed files, repair clocks or recover from another extraction | [DVD recovery](docs/recovery.md) |
| Interpret results, locate a glitch or recheck a checksum manifest | [Verification and reports](docs/verification.md) |
| Reduce audio glitches or hold a damaged picture in a separate copy | [Playback copies](docs/playback.md) |
| Run tests or understand the implementation | [Development](docs/development.md) |

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for bug reports and pull requests,
the [development guide](docs/development.md) for tests and architecture,
and the [changelog](CHANGELOG.md) for unreleased changes.

## License

vob2mkv is licensed under the [GNU Affero General Public License, version 3 only](LICENSE)
(`AGPL-3.0-only`). This applies to the project's code and documentation.
FFmpeg and FFprobe are separate tools distributed under their own licenses.
