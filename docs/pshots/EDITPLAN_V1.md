# EditPlan v1 — normative specification

Status: **Accepted (P0)**, rendered by engine 0.1 (P1) · 2026-09-15 · Decision record: [ADR-0001](../adr/0001-pshots-media-engine.md) · Engine contract: [ENGINE_V1.md](ENGINE_V1.md)

The EditPlan is the contract between PromptToShort's product and creative state and
Pshots' deterministic media execution. PromptToShort decides what a video is and writes
that decision as a plan. Pshots renders exactly that plan and proves it did.

Code in `pshots/` (the engine side) and `edit_plan.py` (the product side, which builds plans)
implements this document. Where the two disagree, this document is right and the code has a bug.

**P0 scope:** the schema, the timebase, plan validation, cadence evaluation and media hashes.
**P1** adds `pshots.render` and `pshots.verify` ([ENGINE_V1.md](ENGINE_V1.md)). No production
module imports this code, and `tests/test_pshots_import_boundary.py` enforces that.

**Conform semantics (conform_version 1), as implemented in P1.** A source is resampled by
timestamp to the plan's rate before the Ken Burns move, so motion plays at real speed.
The legacy renderer feeds source frames straight into zoompan, which plays a 60 fps clip at
half speed; conform_version 1 deliberately does not. The first `in_us` of a video source is
skipped. `fill: loop` restarts the source from its beginning. An image is held.

---

## 1. Identity

| Concept | Representation |
|---|---|
| Project | `export.asset_id`: the export `Asset.id`. There is no separate project id. |
| Job | `export.job_id`: the job that rendered version 1. Kept for traceability. |
| Version | `version`: integer ≥ 1, allocated per export. `parent_version` is null only for version 1. |
| Scene | `scene_id = f"{beat}:{shot}"`, both 1-based. This is exactly the key `scene_review` already uses. No second identity is introduced. |
| Render | `media_sha256`: sha256 of the canonical `media` object. Two plans with equal media hashes describe the same video. |
| Document | `plan_sha256`: sha256 of the canonical plan, including lineage and product references. |
| Shot picture | `conform_key`: sha256 over the shot's source, motion, length, canvas and conform version (§3.3). |

## 2. Timeline contract

| Rule | Statement |
|---|---|
| **T1** | Frames are the unit of truth: integer frame indices at `media.canvas.fps = {num, den}`. Shot ranges are half-open `[start, end)`, contiguous from 0 to `clock.frame_count`, and each is at least one frame long. |
| **T2** | The audio clock is integer samples at `clock.sample_rate` (48 000). Beat lengths are measured sample counts of the narration, never float seconds. |
| **T3** | Shot boundaries inside a beat come from the planned shot lengths in milliseconds (`ms × 48`, exact). The last shot of a beat ends exactly on the beat's narration boundary. |
| **T4** | Interior cut: `f(S) = ⌊S·num / (sample_rate·den) + ½⌋`, applied to the **cumulative** sample position `S`, never to a length. Each shot records the `samples` it was cut from, so the rule can be checked. |
| **T5** | End and audio length: `frame_count = ⌈total_samples·num / (sample_rate·den)⌉`. The final mix is padded with silence to exactly `⌊frame_count·sample_rate·den/num + ½⌋` samples (1600 × `frame_count` at 30/1). Audio is **never trimmed**, because a beat's closing pause can be zero. |
| **T6** | Bound: every interior cut lies within ½ frame of its narration position, and the end within one frame, independent of shot count. |
| **T7** | No floats. In-points are integer microseconds and zoom is integer parts-per-million. |
| **T8** | Allowed rates: 24/1, 25/1, 30/1, 30000/1001, 50/1, 60/1, 60000/1001. The PromptToShort builder emits 30/1. Validators read the plan's rate, never a constant. |
| **T9** | `clock.rounding = "cumulative_half_up_v1"`. A different rule gets a different value. |

**Why.** The legacy renderer rounds each shot separately: `round(seconds × 30)`. Four
measured shots of 3.32, 4.32, 2.72 and 2.72 s come to 394 frames, 53.3 ms past the narration.
Shots cut from one beat share a fraction, so the errors add up, and `-shortest` then trims
whichever stream is longer. Under T4–T5 the same shots cut at frames 100, 229, 311 and end at
393, padded with 20 ms of silence.

## 3. Canonical encoding and hashes

### 3.1 Encoding

- UTF-8, keys sorted by code point, separators `,` and `:`, no whitespace.
- JSON types only: object, array, string, integer, `true`, `false`, `null`.
- **No floats**, including integral values such as `1.0`, NaN and Infinity. Integers are limited to ±(2⁵³ − 1).
- Strings and keys must already be NFC. Anything else is refused, not normalised.
- Duplicate keys are refused when parsing.
- Every field of schema v1 is always present. Nullable fields hold `null`, never an absent key.

### 3.2 Hashes

`media_sha256 = sha256(canonical(plan.media))` and `plan_sha256 = sha256(canonical(plan))`,
both as lowercase hex.

Product records referenced from `product` (attribution entries, music credits) carry floats and
are not plan JSON. `edit_plan.provenance_sha256` hashes them as sorted-key JSON with Python's
shortest float spelling. The plan stores only that hash.

### 3.3 Conform key

```
conform_key = sha256(canonical({
  "domain": "ptshort.conform/1",
  "canvas": media.canvas,
  "conform_version": shot.picture.conform_version,
  "frame_count": shot.frames[1] - shot.frames[0],
  "motion": shot.picture.motion,
  "source": shot.picture.source
}))
```

The conform key excludes position. A shot that moves along the timeline with the same length
keeps its segment.

## 4. Document

```jsonc
{
  "schema": "ptshort.editplan",
  "schema_version": 1,
  "export":  { "asset_id": "<uuid>", "job_id": "<uuid>|null" },
  "version": 2,
  "parent_version": 1,                 // null only for version 1
  "rollback_of": null,                 // earlier version restored; only when reason = rollback
  "created": { "actor": "user:<uuid>|admin:<uuid>|system:<name>",
               "at": "2026-09-15T10:02:11Z", "reason": "initial|scene_fix|rollback" },
  "media": {
    "canvas":  { "width": 1080, "height": 1920, "sar": {"num": 1, "den": 1},
                 "pix_fmt": "yuv420p", "fps": {"num": 30, "den": 1} },
    "clock":   { "sample_rate": 48000, "total_samples": 627840, "frame_count": 393,
                 "range": "half_open", "rounding": "cumulative_half_up_v1" },
    "shots": [
      { "scene_id": "1:1", "beat": 1, "shot": 1,
        "samples": [0, 159360], "frames": [0, 100],
        "picture": {
          "conform_key": "<sha256>",
          "source": { "sha256": "<sha256>", "kind": "video|image|card",
                      "in_us": 0, "fill": "loop|error|hold" },
          "motion": { "kind": "ken_burns", "direction": "push_in|pull_out",
                      "zoom_per_frame_ppm": 800, "zoom_limit_ppm": 1150000 },
          "conform_version": 1 } }
    ],
    "overlay":  { "kind": "none" } ,   // or { "kind": "band|floating", "spec_sha256": "<sha256>" }
    "audio":    { "mix_sha256": "<sha256>", "samples": 628800, "sample_rate": 48000, "channels": 1 },
    "captions": { "kind": "none" },    // or { "kind": "ass_burn", "ass_sha256": "…", "font_set_sha256": "…" }
    "profile":  { "name": "ptshort_vertical_h264", "version": 1 }
  },
  "product": {
    "script_sha256": "<sha256>|null",
    "scenes": { "1:1": { "provenance_sha256": "<sha256>", "introduced_in": 1,
                         "decision": "pipeline|replaced|accepted",
                         "verification_state": "verified|rejected|uninspected|unknown" } },
    "audio":    { "provenance_sha256": "<sha256>|null", "introduced_in": 1 },
    "captions": { "timings_sha256": "<sha256>|null", "source": "whisper|estimated|none",
                  "introduced_in": 1 }
  }
}
```

### 4.1 Rules checked by `validate_plan`

| Area | Rule | Problem code |
|---|---|---|
| Encoding | §3.1 | `plan.float_forbidden`, `plan.not_canonical`, `plan.wrong_type`, `plan.not_object` |
| Shape | exactly the fields above | `plan.missing_field`, `plan.unknown_field` |
| Schema | `ptshort.editplan` v1 only; a newer schema is not read further | `plan.schema_unsupported` |
| Lineage | v1: no parent, reason `initial`. v>1: `1 ≤ parent < version`, reason not `initial`. `rollback_of` set if and only if reason is `rollback`, and `< version`. | `plan.version_invalid`, `plan.parent_invalid`, `plan.created_invalid` |
| Ids | lowercase UUIDs; actor and timestamp patterns | `plan.id_invalid`, `plan.created_invalid` |
| Canvas | 16–4096, even; SAR positive; `yuv420p`; allowed rate | `plan.canvas_invalid`, `plan.frame_rate_unsupported` |
| Clock | sample rate 48 000; `frame_count = end_frame(total_samples)`; ≤ 180 s | `plan.sample_rate_unsupported`, `plan.clock_invalid`, `plan.frame_count_mismatch`, `plan.too_long` |
| Shots | 1–64 | `plan.shots_empty`, `plan.too_many_shots` |
| Identity | `scene_id` matches `beat:shot` and is unique; order 1:1, then the next shot in the same beat or shot 1 of the next beat | `plan.scene_id_invalid`, `plan.scene_id_duplicate`, `plan.scene_order_invalid` |
| Samples | contiguous from 0 to `total_samples` | `plan.samples_invalid` |
| Frames | contiguous from 0 to `frame_count`, non-empty | `plan.range_gap`, `plan.range_overlap`, `plan.range_empty`, `plan.range_out_of_bounds` |
| Cuts | frames equal T4/T5 applied to the shot's samples | `plan.cut_mismatch` |
| Picture | hashes; kind/fill (image uses `hold`, no in-point); motion ranges; conform version 1; `conform_key` matches §3.3 | `plan.hash_invalid`, `plan.source_invalid`, `plan.motion_invalid`, `plan.conform_version_unsupported`, `plan.conform_key_mismatch` |
| Audio | `sample_rate` equals the clock; channels 1 or 2; `samples` equals T5 | `plan.audio_mismatch` |
| Overlay / captions | known kinds with their hashes | `plan.overlay_invalid`, `plan.captions_invalid` |
| Profile | `ptshort_vertical_h264` v1 | `plan.profile_unsupported` |
| Product | exactly one entry per scene; `introduced_in ≤ version`; **a `replaced` scene is `verified`**; burned captions record timings and source; no captions means source `none` | `plan.product_mismatch`, `plan.enum_invalid` |
| Safety net | an internal validator failure never accepts a plan | `plan.validator_error` |

`validate_plan` never raises. A plan with any problem gets no `media_sha256` and no `frame_count`.

## 5. Cadence validation

`pshots.evaluate_cadence` judges presentation timestamps read from a video against the plan.

| Rule | Statement |
|---|---|
| **V1** | The expected rate is `media.canvas.fps`. There is no 30/1 constant in the validator. |
| **V2** | Gate: decoded frame count equals `clock.frame_count` exactly. |
| **V3** | Gate: timestamps strictly increase, and frame *i* is presented within ½ frame of `t₀ + i·den/num`. Also gated when supplied: start within ½ frame of the expected start, and end within ½ frame of `t₀ + frame_count·den/num`. |
| **V4** | `avg_frame_rate` and `r_frame_rate` are diagnostics only and never gate. |
| **V5** | Engine outputs are expected to be exact. A non-zero deviation within tolerance is a *warning* (`output.cadence_exact`), not a failure. |
| **V6** | Implemented (P1): segments are never placed by container timestamps or durations. Frames are consumed in order, counted, and renumbered by index. |
| **V7** | Implemented (P1): audio starts within one AAC frame (1024 samples) of the video start, and decoded audio is within 1024 samples of `audio.samples`. |
| **V8** | Legacy finals in the P1 parity harness use the same cadence rule. Only the harness tolerates the documented legacy ±2-frame end mismatch. |

**Why.** NVENC shot segments carry an MP4 edit list 5 ticks shorter than their frames.
Joined by the concat demuxer, every join lands 5 ticks (0.33 ms) early, and the track reports
`avg_frame_rate 6051840/201713` although all 394 frames are present and in order. That is a
15-tick maximum deviation against a 256-tick tolerance, so it passes. All delivered production
finals measure an exact 512/15360 s cadence. The recorded timestamp lists are in
`tests/fixtures/pshots_cadence/`.

## 6. Versions

- `edit_plan.build_initial` makes version 1 with reason `initial`.
- `edit_plan.derive` makes the next version with reason `scene_fix`. It replaces the named scenes' sources with **verified** footage, recomputes their conform keys and sets `introduced_in` to the new version. Everything else is carried over byte for byte. Several pending fixes become one version. A replacement identical to the current source is refused.
- `edit_plan.rollback` makes the next version with reason `rollback`. Its media and product are copied from an earlier version, so `media_sha256` equals the target's and the retained render can be reused.
- An export has at most **10** versions (approved retention policy).
- `edit_plan.diff` reports changed, added and removed scenes and whether timeline, audio, captions, overlay, canvas or profile changed.

## 7. Retained inputs (P2, for reference)

A scene-fixable export retains, in PromptToShort's existing storage backend, every artifact whose
hash its current plans reference: conformed shot segments, the final mix, the burned ASS and word
timings, the overlay spec, and pinned raw clips for pending replacements. Plans and provenance
entries live in the database. Retention follows the export's own expiry (24 h, reset by a new
version, capped at 7 days). None of this exists in P0.

## 8. Not in P0 or P1

Storage, database tables, migrations, job kinds, pipeline wiring, SceneInspector, scene
replacement flows, billing, feature-flag activation, and rendering of `band` and `floating`
overlays. `PSHOTS_ENGINE_ENABLED` defaults to false and nothing branches on it.
