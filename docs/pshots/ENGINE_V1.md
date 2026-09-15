# Pshots engine v0.1 — render and verify contract

Status: **Implemented (P1)** · 2026-09-15 · Schema: [EDITPLAN_V1.md](EDITPLAN_V1.md) · Decision record: [ADR-0001](../adr/0001-pshots-media-engine.md)

P1 proves the engine can take a valid EditPlan plus explicitly supplied media and
deterministically produce a verified video. **Nothing in production calls it.**
`PSHOTS_ENGINE_ENABLED` stays false, and the legacy faceless renderer is unchanged.

PromptToShort code may use only the names exported by `pshots` (`pshots.__all__`).
The modules whose names start with `_` are private.
`tests/test_pshots_import_boundary.py` enforces this.

## 1. API

```python
pshots.render(plan, inputs: pshots.Inputs, out_dir, *,
              control: pshots.Control | None = None,
              toolchain: pshots.Toolchain | None = None) -> pshots.RenderResult

pshots.verify(plan, output, *, inputs: pshots.Inputs | None = None,
              segments: dict[str, str] | None = None,        # scene_id -> segment path
              expected_output_sha256: str | None = None,
              control=None, toolchain=None) -> pshots.VerifyResult

pshots.Inputs(artifacts={sha256: file_path}, font_sets={font_set_sha256: directory})
pshots.Control(cancelled=callable, progress=callable(stage, done, total), deadline=monotonic_seconds)
pshots.Toolchain(ffmpeg="ffmpeg", ffprobe="ffprobe")
pshots.font_set_sha256(directory) -> str
```

A font set is named by the sha256 of canonical JSON
`{"domain": "ptshort.fontset/1", "files": [{"name", "bytes", "sha256"}, …]}`. The list covers
every regular, non-hidden file in the directory, sorted by name.

## 2. What `render` does, in order

1. **Validates the plan.** An invalid plan raises `plan_invalid` and never reaches ffmpeg.
2. **Resolves every referenced hash** to a supplied file: shot sources, the mix, the ASS file,
   and the font directory. Nothing is looked up anywhere else.
3. **Hashes every input** (sha256, size, mtime). Content that differs from the plan's hash raises `input_changed`.
4. **Probes every input.** Sources must be readable video or image media. The mix must be PCM at
   the plan's sample rate and channel count, with `clock.total_samples ≤ mix ≤ audio.samples`.
   The ASS file must be UTF-8 ASS. The font set must contain a font. Otherwise `input_invalid`.
5. **Creates the output directory.** It refuses with `output_conflict` if the directory already
   holds `render.mp4`, `render.rejected.mp4`, `result.json` or `segments`. Steps 1–4 write nothing.
6. **Conforms each shot** to exactly `frames[1] − frames[0]` frames, into a private temporary
   directory inside `out_dir`:
   - resample by timestamp to the plan's rate (`fps`);
   - overscan by 5/4 and crop;
   - Ken Burns zoompan from the plan's integer motion parameters;
   - encode with libx264 (profile v1).

   Seeks use `in_us`, and the fill policy is `loop` (`-stream_loop -1`), `hold` (an image) or `error`.
   Each segment's decoded frame count is checked. A source that runs out under `fill: error`
   raises `input_invalid`.
7. **Composes once.** Segments are decoded in plan order and every frame is renumbered by index
   (`settb` + `setpts`), so segment container timestamps never place a cut. The ASS file is burned
   with **only** the supplied fonts (fontconfig is restricted to them). The mix is padded to exactly
   `audio.samples`, loudness-normalised (I −14, TP −2, LRA 11) and encoded to AAC 128k.
8. **Hashes the inputs again.** Any difference in content, size or mtime raises `input_changed`,
   and nothing is promoted.
9. **Verifies the output** (§3) against the conformed segments.
10. **Promotes.**
    - Pass: `segments/` and `result.json` first, then `render.mp4` by a single rename. The rename is the commit point.
    - Fail: the file becomes `render.rejected.mp4`, `result.json` records the failed checks, and the error is `validation_failed`.

The temporary directory is removed in every case.

**`render` never:** writes outside `out_dir`, opens an input for writing, replaces an existing
render output, chooses footage, synthesises or alters narration, runs PromptToShort code, opens a
network connection (every input goes through `-protocol_whitelist file`), touches a database or
cloud storage, publishes, or makes a billing decision.

**Not supported in engine 0.1:** overlay kinds `band` and `floating` are refused up front with
`render_failed`. P2 has to implement them before engine renders can replace legacy ones.

## 3. What `verify` checks

Every check has a stable name. Media problems come back as failed checks; `verify` raises only
for an invalid plan (`plan_invalid`) or a missing toolchain (`environment`).

| Check | Gate | Pass condition |
|---|---|---|
| `output.exists` | error | a non-empty file |
| `output.hash` | error | sha256 equals `expected_output_sha256` (when given) |
| `output.decodes` | error | ffmpeg decodes every stream with exit 0 and no error output |
| `output.container` | error | MP4 with exactly one video and one audio stream |
| `output.codec` | error | H.264 video, AAC audio |
| `output.geometry` | error | canvas width × height and SAR |
| `output.pixel_format` | error | canvas `pix_fmt` |
| `output.timebase` | error | one frame at the plan's fps is a whole number of time-base ticks |
| `output.frame_count` | error | decoded frames equal `clock.frame_count` exactly |
| `output.timestamps_increasing` | error | presentation timestamps strictly increase |
| `output.cadence` | error | every frame within ½ frame of its index at the plan's fps |
| `output.start` | error | the first frame within ½ frame of 0 |
| `output.end` | error | the last frame's end within ½ frame of `frame_count` |
| `output.cadence_exact` | warning | maximum deviation is 0 ticks |
| `output.audio_stream` | error | plan sample rate and channels |
| `output.audio_start` | error | audio start within 1024 samples of video start |
| `output.audio_duration` | error | decoded samples within 1024 of `audio.samples` |
| `output.shot_ranges` | error when segments are supplied, otherwise a warning "not evaluated" | each shot's first and last output frame matches its own segment (≥ 18 dB PSNR on 32×32 grey), and at every cut the correct side wins by ≥ 3 dB (skipped when both sides are within 35 dB of each other) |
| `output.metadata` | error | no `creation_time`, `encoder`, `location` or `date` tags |
| `inputs.unchanged` | error | inside `render`: hashed identically before and after. Standalone: every referenced input still has its plan hash |

**`avg_frame_rate` and `r_frame_rate` never gate.** They are recorded in `diagnostics`. A file
with the recorded NVENC join timestamps (three joins 5 ticks early, `avg_frame_rate` not 30/1)
passes with `output.cadence_exact` as a warning.

## 4. Errors

| Code | Retryable | Meaning |
|---|---|---|
| `plan_invalid` | no | `validate_plan` found problems (`error.problems`) |
| `input_missing` | no | a referenced hash has no supplied file or directory |
| `input_invalid` | no | supplied and matching, but not usable media, or too short under `fill: error` |
| `input_changed` | no | content differs from the plan, or changed during the render |
| `output_conflict` | no | `out_dir` already holds render outputs; nothing was replaced |
| `render_failed` | no | a deterministic execution failure, or an unsupported overlay |
| `validation_failed` | no | the output failed a gate (`error.result`); quarantined as `render.rejected.mp4` |
| `cancelled` | no | `control.cancelled()` returned true |
| `deadline_exceeded` | yes | `control.deadline` passed |
| `environment` | yes | a tool is missing or cannot start, or the output directory cannot be created |

Every child process gets its own process group, which a cancel or deadline kills. Each child
also receives `PSHOTS_STAGE` (`version`, `probe:<scene>`, `conform:<scene>`, `count:<scene>`,
`compose`, `verify:*`) as a documented diagnostic hook.

## 5. Determinism

Profile `ptshort_vertical_h264` v1 pins every choice that decides the output bytes:

- libx264 with a **fixed thread count (4)**;
- single-threaded filter graphs;
- `+bitexact` everywhere;
- metadata and per-stream `encoder` tags stripped;
- explicit encoder time bases and MP4 timescales (15360 at integer rates; `num` at /1001 rates).

The claim is measured at three levels, each asserted in `tests/test_pshots_render_determinism.py`
and `tests/test_pshots_render.py`:

| Level | Meaning | Result on this host (ffmpeg 8.0.1, WSL Ubuntu) |
|---|---|---|
| Logical | `RenderResult.deterministic()`: frame counts, ranges, all hashes, versions | identical at all 7 allowed rates |
| Media | md5 over every decoded video frame and audio sample | identical at all 7 allowed rates |
| Bytes | sha256 of `render.mp4` and every segment | identical at all 7 allowed rates, for a 1080×1920 captioned render, across output directories, and pinned to 1 CPU core vs 4 |

**Not established:** byte identity across different ffmpeg, libx264, libass or fontconfig builds,
or across CPU architectures. Treat those as producing a *different* render that must be verified
on its own terms. Never assume they match.

## 6. Performance (informative)

The engine renders the whole video. It does no caching, selective encoding or parallelism.
Measured: 3.3 s of 1080×1920 captioned video in 8.2 s on 4 cores (12.0 s on 1 core).
Optimisation is P5.
