# ADR-0001: Pshots is PromptToShort's internal media execution engine

- **Status:** Accepted, 2026-09-15. The architecture and decisions D1–D9 were approved by the owner. P0 (contract) and P1 (`render` / `verify`, engine 0.1) are implemented, and neither is wired into production. P2 and later phases each need their own approval.
- **Date:** 2026-09-15
- **Schema:** [docs/pshots/EDITPLAN_V1.md](../pshots/EDITPLAN_V1.md) · **Engine contract:** [docs/pshots/ENGINE_V1.md](../pshots/ENGINE_V1.md)
- **Supersedes:** nothing in this repository. It **replaces by reference** parts of the Pshots decision log (`pshots-v0/docs/DECISIONS.md`, D-001…D-018). That log is kept unchanged as history. See the last section.

## Context

- PromptToShort renders faceless videos in a worker child process. Each shot is encoded as its own segment. The segments are joined with the concat demuxer, a headline band is drawn, audio is mixed, captions timed by Whisper are burned in, and the final MP4 is promoted to storage. The working directory is then deleted.
- Before this ADR, Pshots existed only as 8 proposal documents (2026-09-14) and a separate landing page with mock sign-in. There was no code.
- 34 of 47 production faceless exports (72%) were held for scene review. The only rebuild path, `scene_review.rerender`, does not reproduce the original render. It drops the music bed, sound effects and headline band. It also re-runs Whisper, renders inside the API process, and overwrites the only copy.
- Measured on 2026-09-15:
  - **Drift:** rounding shot lengths one at a time drifts +53.3 ms over four shots. `-shortest` then trims whichever stream is longer, so final frame counts differ from the per-shot plan by up to 2 frames.
  - **NVENC timestamps:** NVENC segments carry an MP4 edit list 5 ticks short. Joined by the concat demuxer, every join lands 5 ticks (0.33 ms) early, and the intermediate reports `avg_frame_rate 6051840/201713` although its 394 frames are all present and in order. All 4 production finals still in storage have an exact 30/1 cadence.
  - **Retained inputs:** 109 of 299 retained shots (36%) are gradient cards that lived in the deleted job directory. The legacy rebuild regenerates them, but isn't guaranteed to reproduce the original card.
  - **Storage cost:** raw stock sources are a median 137.7 MB per export. Conformed shot segments are about 0.9 MB per second of picture.

## Decision

### D1 — Architecture: Option B
- **Shape:** Pshots is a stdlib-only `pshots/` package inside the PromptToShort repository.
- **Boundary:** Pshots imports nothing from PromptToShort, and PromptToShort imports only the package's top-level names. `tests/test_pshots_import_boundary.py` enforces both.
- **Where it runs:** only inside the existing job child process (`worker.py` → `tool_runner.py`), from P2 on.
- **What it doesn't have:** a service, queue, database, storage, auth, AI, verification or publishing of its own.
- **Public surface:** P0 exposes the canonical encoding, timebase, `validate_plan`, `evaluate_cadence`, `media_sha256`, `plan_sha256` and `conform_key`. `render` and `verify` come in P1.

**Why:** it's the smallest design with a clean boundary. Execution already has process isolation, heartbeats, cancellation and credit settlement. Plans and results are JSON, so moving execution to a dedicated media worker later changes configuration, not the contract.

### D2 — Timeline contract
- **Units:** integer frame indices at a rational fps, with half-open, contiguous ranges. The audio clock is integer samples at 48 kHz, taken from measured narration.
- **Cuts:** interior cuts are `round_half_up(cumulative_samples × fps / sample_rate)`, applied to cumulative positions, never to lengths. Every interior cut lands within ½ frame of its narration position, and the error doesn't accumulate.
- **End:** the frame count rounds **up**. The mix is padded with at most one frame of silence to match it exactly, and audio is never trimmed, because a beat's pause can be zero.
- **Checkable:** each shot stores the sample positions it was cut from, so `validate_plan` can prove every cut.
- **No floats:** the media plan contains no floating-point numbers.

### D3 — Validation is frame/timestamp correspondence
- **Gates:** decoded frame count equals the plan, and every frame's timestamp is within ½ frame of `i × den/num` at the plan's fps, with the start and end within ½ frame.
- **Not gates:** `avg_frame_rate` and `r_frame_rate` are recorded as diagnostics only.
- **Result:** the NVENC intermediate (15 ticks at worst) and all production finals pass.
- **Engine outputs (P1):** timestamps are regenerated from frame index, and segments are never placed by container duration. Profile v1 uses libx264; NVENC is allowed later without changing the validator.

### D4 — EditPlan v1 is the authority
- **Format:** a versioned, canonical JSON document (sorted keys, integers only, NFC strings, every field always present).
- **Identity:** the export `Asset.id` plus the existing `beat:shot` scene id.
- **Layers:** `media` is all the engine reads, and its sha256 is the render identity. `product` holds provenance references, decisions and verification state, and stays in PromptToShort. A replaced scene must be verified.
- **Representation:** plans are plain dicts checked by `validate_plan`. There is no parallel object model.
- **Builder:** `edit_plan.py` is the only place plans are made, via `build_initial`, `derive`, `rollback` and `diff`.
- **Storage (P2):** plans go in `export_versions`, and `Asset.meta.attribution` becomes the current-version projection.

### D5 — Rebuildable-export storage in the existing backend (P2)
- **Retained for engine-rendered exports:**
  - one conformed segment per shot
  - the final audio mix as heard
  - the burned ASS plus word timings
  - the resolved overlay spec
  - the plan, provenance entries and render metadata
  - pinned raw clips for pending replacements, kept only until conformed
- **Where:** everything goes in `storage.backend()` under per-export keys (`rb-<asset>-<sha40>`, `rv-<asset>-<NNN>`), indexed by `export_artifacts`.
- **Not retained:** cross-export dedupe, raw stock for unchanged shots, a separate narration stem, or the final MP4 as a source.

### D6 — Worker and jobs (P2/P3)
- **First render:** runs inside `JobKind.faceless` behind `PSHOTS_ENGINE_ENABLED` (default false).
- **Scene fixes:** a new `JobKind.recompose` on the existing `jobqueue`. One active version per export.
- **Staleness:** promotion is a compare-and-swap on the parent version.
- **Admin rebuilds:** queued as jobs. Nothing renders in the API process.

### D7 — Provenance
- **PromptToShort owns product provenance:** attribution entries, music credit, narration receipts and verification evidence. Each is stored once, in the version that introduced it, and referenced from the plan by hash and `introduced_in`.
- **Pshots returns engine metadata only:** hashes, profile, versions and opaque diagnostics. It stores nothing.

### D8 — Versioning and retention
- **Append-only:** every scene fix creates the next EditPlan version and its render. Several pending fixes batch into one version.
- **Rollback:** a new version that copies an earlier version's media, with an equal media hash, and reuses its retained render with no re-encode.
- **Limits:** at most 10 versions per export.
- **Retention:** everything follows the export's `expires_at`. That's 24 h normally, reset by a new version, capped at 7 days from first completion. Failed render media is never stored. Provenance rows live as long as the `Asset` row.

### D9 — Billing on the existing credit ledger (P3)
- **Successful recompose:** consumes 1 credit through `entitlements.reserve` / `commit_for_job`.
- **Failed, cancelled or stale:** releases the hold.
- **Held exports:** the charge waits with the export's own review decision.
- **Free:** rollback to a retained version costs 0 credits, and admin recomposes are free.
- **Not per shot:** there is no per-shot pricing.

### P1 record (engine 0.1)
- **Contract:** `render` and `verify` are implemented to [ENGINE_V1.md](../pshots/ENGINE_V1.md). Two stable error codes were added: `input_invalid` (usable-media failure) and `output_conflict` (never replace existing outputs). Neither is retryable.
- **Determinism, measured on this host and toolchain:**
  - logical, decoded-media and byte identity at all 7 allowed frame rates;
  - byte identity for a 1080×1920 captioned render;
  - byte identity pinned to 1 CPU core vs 4, which is why the x264 thread count is fixed.

  Cross-build identity is **not** established.
- **Conform semantics:** conform_version 1 resamples sources by timestamp. The legacy renderer plays 60 fps stock at half speed; the engine does not. This is a known P2 parity difference.
- **Not yet rendered:** `band` and `floating` overlays are refused up front and must be implemented in P2.

## Consequences

- **What gets better:**
  - A rebuild uses the same code path as the first render (from P2).
  - Unchanged shots are proven unchanged by hash.
  - Stock-cache eviction and deleted working directories can no longer break a rebuild.
  - Captions and audio can't drift between versions.
- **What it costs:**
  - About 75 MB of retained media per export plus about 30 MB per previous version (estimate), inside the existing quota and retention window.
  - Two new tables and one job kind (P2/P3).
  - Engine renders move cut positions by up to ±2 frames compared with legacy renders (the cuts become more accurate).
- **Kept as is:** legacy exports rendered with the flag off keep the legacy paths until they expire.
- **P0 itself:** zero runtime effect. No production module imports `pshots` or `edit_plan`, no migrations, no flag enabled.

## Rejected alternatives

- **0 — Extend `assemble` / `rerender`:** shown to be unfaithful, and it tangles execution with product code.
- **A — Import Pshots internals where needed:** the most coupling, and no single contract.
- **C — Pshots render service:** a network surface, service auth and a second deploy, with no evidence of need on one host.
- **D — Dedicated media worker pool now:** premature. It stays reachable because plans and results are serialisable.
- **E — CLI subprocess as the production path:** an extra hop with no extra isolation. Kept as a debug entry point.
- **Separate Pshots repository:** two repos moving in lockstep for one developer and one consumer.
- **Retaining raw stock for every shot:** about 138 MB median per export, and re-conforming isn't reproducible across hosts.
- **The final MP4, or a persisted picture master, as the source:** captions, overlay and mix are baked in, and splicing breaks when durations change.
- **Gating on `avg_frame_rate == 30/1`:** rejects valid NVENC intermediates and assumes a constant the plan already declares.
- **Per-shot rounding with a `-shortest` mux:** cumulative drift, with the length decided by whichever stream ends first.

## Relationship to the Pshots decision log (history preserved, not edited)

| Pshots ADR | Disposition here |
|---|---|
| D-001 V0 deterministic only | Modified: deterministic permanently; generation stays in PromptToShort (D1) |
| D-002 Shot-level promise | Accepted |
| D-003 Frame-based half-open rational ranges | Accepted, extended with the sample clock (D2) |
| D-004 Reject VFR rather than normalise | Modified: sources resampled at conform; outputs judged by cadence (D3) |
| D-005 Whole re-encode, audio copy | Modified: single compose encode; audio is the retained mix (D5) |
| D-006 project.json + SQLite jobs | Superseded by D4, D6 |
| D-007 Render from originals + active edits | Accepted: originals = retained segments, mix, captions (D5) |
| D-008 argv subprocess, pure planner | Accepted (internal to Pshots, P1) |
| D-009 Native Windows primary | Superseded: Linux/WSL primary |
| D-010 Short replacements are errors | Modified: explicit `fill` policy in the plan |
| D-011 Standalone package | Modified: in-repo package with import guard (D1) |
| D-012 No local AI generation | Accepted (moot) |
| D-013 Service layer enforces permissions/budgets | Superseded: PromptToShort authorises and bills (D9) |
| D-014 Approval as recorded state | Superseded: `sceneDecisions` + audit log |
| D-015 Validation part of rendering | Accepted (D3) |
| D-016 No publishing | Accepted |
| D-017 Strip metadata | Modified: engine strips; PromptToShort stamps disclosure |
| D-018 Build order M0–M9b | Superseded by P0–P5 |
