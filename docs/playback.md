# Playback copies

For archive report inheritance, install the pinned streaming reader with
`python3 -m pip install -r requirements.txt` in your active virtual environment.

[Project overview](../README.md) · [Verification](verification.md) · [DVD recovery](recovery.md)

Keep the archive and use separate copies to reduce distracting damage.
Fix [clock discontinuities](recovery.md#internal-clock-resets) before
repairing sound. An incorrect timestamp can turn a brief glitch into a
long gap. Run these commands from the checkout. Each tool writes a new
MKV, a JSON report and a SHA-256 manifest. A matching archive report can
supply additional timeline events.

## Adaptive playback audio

The listening copy uses dithered 16-bit FLAC by default. Use `--bits 24`
for higher precision. Omit the destination for `Recovered.playback.mkv`
beside `Recovered.mkv`. A bare filename also goes beside the archive.
Allow about 5.5 GB of scratch space per hour of 48 kHz stereo audio in
addition to the output. Higher sample rates and more channels use more space.

```sh
python3 -m dvd_remux.playback "/path/to/Recovered.mkv" "Listening.mkv"
python3 -m dvd_remux.playback "/path/to/Recovered.mkv" "Listening-24.mkv" --bits 24
```

Use an MKV with one video and one audio track. Supported inputs are AC-3,
MPEG Layer II/III and 16/24-bit PCM, at 48 or 96 kHz with up to eight channels
and a known speaker layout for surround. Ambiguous packet alignment stops
conversion. Subtitle tracks are copied. The tool checks video packet hashes
and timestamps, the decoded FLAC against the prepared PCM, and the audio
start, continuity and end time. Each FLAC frame must start within 1 ms
of both the previous frame's end and the position calculated from the
first audio timestamp and all preceding decoded samples. This catches
temporary drift even when the final timestamp is correct.
For linear PCM, it keeps the samples
continuous when decoded timestamps stay within 2 ms of the cumulative sample
count. It can crossfade brief overlapping PCM packets.

### Deciding what to mute

A bad AC-3 checksum tells us the frame is suspect. It cannot say whether
an error is audible, or whether any usable sound survives. A decoder may
also conceal an error with nearby material. See [FFmpeg’s AC-3 decoder](https://ffmpeg.org/doxygen/7.1/libavcodec_2ac3dec_8c_source.html).
Duration alone is a poor guide. A single abrupt step can make a click,
while part of a 32 ms frame can preserve a consonant or a musical attack.

The strict pass keeps usable frames even when most AC-3 frames fail
their CRC check. The tolerant pass runs independently. The tool validates
sample counts, frame timestamps and PCM file lengths before combining the
passes. Failed processes, ambiguous alignment and a completely unusable
tolerant pass stop conversion. Edit times use the same playback origin as
the archive error list, including files with a nonzero starting timestamp.

The tool uses a strict decode wherever available. For rejected frames it
examines a more tolerant decode in windows of 192 samples (4 ms at 48 kHz).
It compares peaks, energy and sample-to-sample differences in each channel
against nearby accepted frames. Large steps suggest pops. Unusually energetic,
rapid changes can indicate static or a sudden high tone.

Plausible sound is retained. Isolated holes up to 4 ms can be interpolated
between usable samples. Longer gaps receive silence with edge fades.
The tool smooths sharp joins and keeps all channels on one timeline.
A cymbal strike may resemble noise and some artifacts can escape detection.
Listen around the edits listed in the report.

### Reading the edit record

`sample_edits` describes the action, reason and affected channels for each
repair. Sample positions start at zero at the first prepared audio sample.
Each interval includes `start` and excludes `end`. Divide by `sample_rate`
to get seconds relative to that first sample. Channels are numbered from zero.
`edited_samples` counts a position once even if two edits overlap.
`edited_samples_by_channel` gives the same measure separately for each channel.
`local_edit_count` counts local timeline events before adding archive history.
One timeline event can include several actions such as a mute and two fades.

The edit record describes changes to aligned floating-point samples before
quantization. The FLAC check compares the decoded file with the prepared
integer samples at the selected bit depth, including dither at 16 bits.
The subtitle check compares packet contents, timing and codec initialization data.

### Choosing a bit depth

The playback tool defaults to dithered 16-bit FLAC for a smaller listening
copy. Use `--bits 24` to keep more precision in quiet material and fades
if more editing is likely. Both represent full scale at 0 dBFS. Neither
creates additional space above full scale or reconstructs detail lost in
a lossy encode. Keep the original archive as the source of record.
See [iZotope on bit depth](https://izotope.com/community/blog/digital-audio-basics-sample-rate-and-bit-depth)
and [dithering](https://downloads.izotope.com/docs/rx6/39-dither/index.html).

## Optional picture concealment

```sh
python3 -m dvd_remux.conceal "/path/to/Performance.mkv"
python3 -m dvd_remux.conceal "/path/to/Performance.mkv" "Review.mkv" --at 00:07:11.998
```

This writes a **separate FFV1 playback file**. The default suffix is
`.concealed.mkv`. Repeat `--at` to select specific detected error times.
Without it the tool selects all timestamped video errors. It holds the preceding
unselected picture over a damaged picture, checks every decoded pixel hash
and presentation time against the intended sequence, and checks copied
non-video packets. It stops for a missing picture, lack of a preceding
picture, holds over 200 ms or over 64 selected frames. FFV1 can take much
more space than MPEG-2. This is concealment, and visible damage can persist
in later dependent frames. Keep the original archive.

## Check the result

For a subjective check, compare a visible clap or a clear consonant near the
beginning, immediately before and after each damaged interval, and near the
end. If the same delay exists throughout, investigate the original offset.
If it grows, investigate sample timing. A sudden step points to a missing
interval or a bad join. The verifier measures changes from the planned source
timeline and cannot detect pre-existing lip-sync errors.
