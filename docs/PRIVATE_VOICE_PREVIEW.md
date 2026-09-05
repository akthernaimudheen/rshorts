# Amy private preview

Amy (`en_US-amy-medium`) has **unverified commercial status**. This is an
explicit private-test configuration, not approval for a public or paid release.
No commercial-clearance setting is enabled by the application or preview script.

## What runs

- Faceless: topic → script provider → Amy CLI narration → stock footage (or
  clearly disclosed generated cards) → captions → private MP4.
- Ranking: 2–6 authorised YouTube sources → countdown. Narration is optional
  and off by default; selecting it uses the same Amy gate as Faceless.
- Both use authenticated routes, durable jobs, cancellable worker subprocesses,
  owner-scoped storage, credit settlement and normal asset retention.
- AI Shorts, editor and thumbnail tools are unchanged and remain unavailable.

Missing files, a disabled voice or missing CLI refuses narration before credit
reservation. The worker checks again when executing a queued job. A selected
voice never silently becomes an un-narrated output. Production startup refuses
an enabled unverified voice unless an operator has explicitly supplied the
separate clearance flag after a documented review.

## Local start

From `/root/projects/shortsmith`, run `bash local/run-private-preview.sh`.
It uses the existing `preview.sqlite3` and `preview_storage`, builds the current
dashboard, then runs **both** API and worker. Open <http://localhost:8000>.
`PREVIEW_PORT=8020` changes the local port; `--no-build` reuses a verified build.
Stop any older preview process before starting a replacement.
The local launcher defaults to one clip render at a time (`CLIP_WORKERS=1`)
without reducing output quality. Worker diagnostics append to the ignored
`logs/private-worker.log`, separate from API access messages.

This script does not seed, delete or reset accounts. Existing preview-only
credentials are in the ignored `local/preview_credentials.json`. Keep that
file private. Do not reuse these credentials for a public deployment.

The normal `.env.example` keeps `PIPER_ENABLED=false`. This preview explicitly
sets `APP_ENV=private_preview`, `PIPER_ENABLED=true`, `PIPER_DEFAULT_VOICE=amy`
and `VOICE_COMMERCIAL_CLEARANCE=false`. Both processes use the same database
and storage. Provider credentials are read server-side from existing settings;
they are never written into the dashboard or test fixtures.

## Model and engine

Install the separate Piper CLI in the operator-managed environment. Override
`PIPER_BINARY` if it is not on PATH or in the project's `.venv/bin/piper`.
`PIPER_VOICES_DIR` overrides the model directory. `bash local/fetch_voices.sh`
fetches Amy's `.onnx` and `.onnx.json` pair; neither belongs in Git or the public
dashboard. Existing ignored files are retained locally, not deleted.

Source: [Amy medium model card](https://huggingface.co/rhasspy/piper-voices/blob/main/en/en_US/amy/medium/MODEL_CARD).
It identifies one US English speaker at 22,050 Hz, points to
[mimic3-voices](https://github.com/MycroftAI/mimic3-voices) for dataset terms and
records fine-tuning from Lessac medium. That reference is not a commercial
clearance assessment. Engine licence, model, dataset and intended output use
need separate review. Using a CLI does not automatically remove licence obligations.

## Credits and a blocked queue

The new admin-only reset endpoints settle **terminal** holds and top up the
available balance to a target; they never reduce a higher balance. Successful
jobs are charged, failed/cancelled jobs are refunded. Repeating a reset does
not add the same top-up twice. Active holds are preserved.

Studio owners have a “Top up test credits to 200” button. Members cannot grant
themselves credits. The existing admin reset endpoint can target a member.
These mutations require authentication, admin role and CSRF protection and
are recorded in the audit log.

A queued job counts against concurrency even with hundreds of credits left.
Start the worker to finish that job, or cancel it explicitly from Studio.
Adding credits is not a worker or queue repair.

## Verification

`PYTHON_DOTENV_DISABLED=1 .venv/bin/pytest -q` runs isolated tests without
developer provider keys. `cd dashboard && npm run build` verifies the build.
The optional real-Piper smoke is separate from provider calls and uses a
synthetic script, local narration and generated visual cards.

No production deployment, upstream history rewrite, commercial clearance or
payment integration is part of this change.

## Completion handoff — 2026-09-05

- Continued Claude's existing dirty work on `commercial-beta-foundation`; no
  reset, history rewrite or push. Changes remain available for review.
- Completed voice gates, execution-time checks, Ranking request fields,
  protected UI forms, admin credit top-ups and API/worker startup checks.
- Fixed a duplicate `ResetBody` name that broke password-reset validation;
  successful orphaned holds are charged rather than incorrectly refunded.
- Long tool renders now use a child process so the worker can keep its lease
  alive and stop the process tree on cancellation. A cancellation exception
  from the polling branch now also stops the child.
- Full suite: **940 passed, 3 skipped**. Separate real-Amy smoke plus voice
  failure/refund and cancellation checks: **3 passed**. Dashboard build and
  targeted frontend lint passed. Desktop tool forms were checked in Chrome.
- A final Ranking check found source audio was stripped in the legacy
  non-narrated path and narration slots could drift/truncate the countdown.
  Those paths are corrected. The two added media regressions and related voice
  and Ranking checks passed (**50 passed**); the dashboard was rebuilt again.
- The smoke uses real Piper 1.7.0, local generated cards, Whisper captions and
  FFmpeg at a reduced test resolution, with a fixed synthetic script and no
  provider keys. It is not an external-provider or full-resolution quality test.
- Both existing preview logins were verified. Creator has **396 available
  credits, zero held** after recovery of `59ce9957`. That old YouTube process
  ended without a saved export but left its row running; after verifying the
  worker and media process had stopped, the attempt was marked failed and its
  hold returned, with an audit entry. The original failure cause was not
  recovered. Do not describe that video as successfully processed or its root
  cause as fixed. Capture the new worker log if it recurs.
- Aikido scanning was attempted but requires operator sign-in; no automated
  security clearance is claimed. `.env` remained mode 0600; no new key rotation
  was performed or independently verified here.
- Amy commercial status remains **unverified**. No paid/public launch was done.
- Voice configs were already staged for untracking by Claude. Both installed
  voice pairs remain on local disk; only Amy is in the protected catalogue.

Live Faceless verification also succeeded through the configured provider and
installed Amy model: admin job `7e807f86` produced “Why Leaves Appear Green”,
18.03 seconds, approximately 16.2 MB, with narration and captions in private
storage. The admin top-up endpoint granted 200 test credits; the job consumed
3, leaving 197 available and zero held. Creator credits were not used.

The remaining integration check is one small Ranking run against external
YouTube sources with narration selected. The source-audio and narration timing
regressions already have local tests. Do not repeat the broad audit or redo
working UI/auth/credits without new evidence.
