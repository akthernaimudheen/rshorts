# Post-render quality critic

The supplied Ruthless Video Quality Critic brief is preserved in
quality_critic_prompt.txt. New clip, faceless and ranking exports pass through
the same optional review stage after rendering and before private storage.
No video, credit balance or existing export is rewritten by the critic.

Enable QUALITY_CRITIC_ENABLED=true in the worker environment and restart the
worker. It defaults false. The existing GEMINI_API_KEY and GEMINI_MODEL are used;
no new provider account, database table or migration is needed. Build the
dashboard and restart the API to expose the new qualityReview metadata field.
API and worker must use the existing matching database/storage configuration.

The critic sends a compressed analysis copy of each new export, including its
audio, to the configured Gemini model. The original export stays intact.
The model also receives actual render dimensions, duration, frame rate, and
measured silence/loudness. It does not receive source footage outside the cut.
The analysis copy fits 540x960; fine caption sync or illegible visual details
must be marked unassessed. All revision times use rendered seconds from zero.
Source B-roll indices are unavailable, so indexed B-roll modifications are
suppressed; semantic feedback can describe better visuals/search queries.

Scoring uses the brief's eight weights. The backend recomputes the weighted
score and applies fatal-defect precedence. Missing or low-confidence dimensions
produce an incomplete review and no aggregate score. Automatic edits are always
disabled. Model advice is advisory and must be reviewed by the creator.

Studio export cards show Ready / Needs revision / Reject / Needs human review,
dimension scores, evidence, confidence and timestamp changes. Download review
JSON returns the brief's result structure. Review provenance/coverage is stored
alongside it in the existing private Asset metadata and is returned only through
the existing owner-scoped clip endpoints. Old exports say review not run.

Limits: three exports per job, 180 seconds of media per export, 12 MiB maximum
analysis copy, one model request per review attempt, and a 180-second child
process timeout per export. Worker heartbeats and cancellation remain active.
Provider errors, malformed JSON and timeouts retain the rendered export with an
unavailable review. No automatic provider retry is made. Previously stored
exports are skipped on worker retry. If the process dies after a provider call
but before storage, that call may repeat during job retry; provider charges are
not guaranteed exactly once. No additional user credits are charged for review.

Tests cover weighted scoring, fatal defects, incomplete evidence, thresholds,
invalid timestamps, disabled/missing providers, persisted metadata, timeout and
malformed-output recovery, cancellation, and unchanged credit settlement.
Gemini reviews are probabilistic, not proof of publication quality.

## Verification on 2026-09-06

- 160 targeted tests passed, one skipped; changed frontend lint and build passed.
- Preview port 8016 displays the synthetic test export and its honest unavailable
  review state; its video remains downloadable.
- A real six-second synthetic video was submitted to the configured provider.
  Gemini returned HTTP 503 high demand on both attempts after the request schema
  compatibility fix. A successful live model grade is not yet verified.
- QUALITY_CRITIC_ENABLED remains default-disabled. No production flag was changed.
- Aikido scan was attempted but requires connector sign-in; no security scan pass
  is claimed.
