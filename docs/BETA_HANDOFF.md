# Commercial beta — implementation handoff

Branch: `commercial-beta-foundation`
Starting commit: `b8a9789` (on `local-free-lowspec`)
Commits added: 8

**Status: foundation complete and tested; product surface NOT yet wired.**
This document separates what is technically verified from what still needs
legal, security or operator decisions. Nothing here says the product is
legally cleared or production-ready, because it is neither.

---

## 1. What changed

### Legal boundary
- **Ultralytics / YOLOv8 removed** (AGPL-3.0 — incompatible with a closed
  hosted service), along with the `yolov8n.pt` weights. Replaced by
  `person_detect.py` on MediaPipe Pose (Apache-2.0). Verified on rendered
  footage: subject found on 11 of 13 sampled frames.
- **`piper-tts` removed** (GPL-3.0-or-later). Only used by the faceless-video
  mode, which the beta closes.
- **`cloud/__pycache__` purged** — compiled bytecode of the deleted
  commercially-licensed package was still on disk.
- **`THIRD_PARTY_NOTICES.md`** created: every retained dependency, model,
  font, binary and external service, with licences read from installed package
  metadata rather than assumed, and a flagged list of what still needs
  approval.
- **`LICENSE`** retains the upstream MIT notice, claims no exclusive ownership
  of upstream code, states that `cloud/` is not reused, and carries
  `[LEGAL_OPERATOR_NAME]` marked plainly as a placeholder.

### Beta surface
- `product_config.py` — one place for `[NEW_PRODUCT_NAME]`,
  `[LEGAL_OPERATOR_NAME]`, `[PRODUCT_DOMAIN]`, `[SUPPORT_EMAIL]`, plus the
  route allow-list and the documented reasons each feature is disabled.
- `beta_gate.py` — ASGI middleware refusing anything outside the allow-list
  with 404. Closes social publishing, public galleries, AI spokesperson,
  thumbnail studio, faceless/ranking modes, the editing suite, Remotion render
  and URL ingestion.
- **CORS fixed**: was `allow_origins=["*"]` *with* `allow_credentials=True`,
  which lets any site make authenticated requests as a signed-in user.
- **Public media mounts removed**: `/videos` and `/thumbnails` served every
  tenant's output from a guessable path with no authentication.

### Clean-room SaaS foundation
None of this is derived from the deleted `cloud/` package.

| Module | Purpose |
|---|---|
| `db.py` | 16 tables; UUID keys; hashed session tokens; job heartbeat/attempt fields; user-safe vs internal error split; Stripe-shaped inert billing tables |
| `accounts.py` | Argon2id, server-side sessions, invite-only registration bound to the invited address, single-use hashed tokens, enumeration resistance, CSRF, roles |
| `entitlements.py` | Derived balance (grants − usage − holds); reserve → commit \| release; every step idempotent |
| `storage.py` | Private backend behind an interface; unguessable keys; magic-number validation; atomic writes; signed short-lived links bound to asset **and** user |
| `jobqueue.py` | Postgres as source of truth, Redis only a wake-up hint; atomic claim; heartbeats; stale reclaim; bounded retries; terminal states; kill switch |
| `migrations/` | Alembic owning the production schema |

---

## 2. Tests and builds run — exact results

```
tests/test_beta_scope_gate.py          27 passed
tests/test_entitlements_credits.py     24 passed
tests/test_accounts_auth.py            31 passed
tests/test_storage_private.py          26 passed
tests/test_jobqueue_durability.py      25 passed
                                      ------------
                                      133 passed
```

Migrations, verified against SQLite:
- `alembic upgrade head` on an empty database → 17 tables
- `alembic check` → *No new upgrade operations detected* (no model drift)
- `alembic downgrade base` → clean

Person detector, verified on real rendered footage: 11/13 sampled frames.

**Not run:** frontend tests, production frontend build, lint/type checks, and
the end-to-end smoke test. They depend on work in §3.

---

## 3. NOT implemented — remaining launch blockers

This is the honest gap. The foundation is complete; the product is not wired
to it.

1. **API wiring.** The auth, upload, process, status and private-download
   endpoints named in `BETA_ALLOWED_ROUTES` do not exist yet. The gate
   currently allows them through to routes that are absent (upload/process/
   status still run on the upstream in-memory path). Until this is done the
   product loop does not use accounts, credits, private storage or the durable
   queue.
2. **Worker process.** No separate worker binary consuming `jobqueue.claim()`.
   The pipeline still runs as a subprocess spawned by the API.
3. **Security middleware.** Security headers, CSP, distributed rate limiting,
   CSRF enforcement on cookie-authenticated mutations, request-size limits and
   log redaction are designed for but not implemented. `accounts.check_csrf`
   exists; nothing calls it yet.
4. **Deployment.** No reverse proxy, compose file, Dockerfile updates,
   readiness/liveness wiring, or backup/restore documentation.
5. **Observability.** No structured JSON logging, correlation IDs, metrics, or
   the retention-cleanup / stale-recovery / user-deletion commands.
6. **Branding.** `product_config` is not consumed by the dashboard, page
   titles, manifest, SEO pages or emails. Upstream OpenShorts branding, GitHub
   star links and marketing copy are still customer-facing.
7. **Legal pages.** No terms/privacy with operator placeholders.
8. **Email delivery.** `accounts.py` issues verification and reset tokens but
   nothing sends them; no mock mail provider.
9. **Tests still importing the deleted cloud package.** These fail to collect
   and must be removed or rewritten:
   `test_billing_states.py`, `test_metering_free_plan.py`, `test_mcp_oauth.py`,
   `test_source_access.py`, `test_job_error_text.py`.

### Smoke-test criteria — current honest status

| # | Criterion | Status |
|---|---|---|
| 1 | User A cannot see/download User B's assets | **Not demonstrable** — no authenticated asset endpoints yet |
| 2 | Anonymous users cannot access generated files | **Partly** — public mounts removed and proven gone by test; no replacement endpoint to test against |
| 3 | A job survives an API restart | **Proven at the module level** (`test_job_survives_an_api_restart`), not end-to-end |
| 4 | Failed job reaches a durable terminal state | **Proven at the module level** |
| 5 | Credits not permanently consumed by a failed job | **Proven at the module level** |
| 6 | Retained asset deleted when retention expires | **Not implemented** — `expires_at` exists, no sweeper |
| 7 | URL ingestion unavailable | **Proven** by the route gate; the code path still exists behind it |
| 8 | No upstream legal identity in customer-facing pages | **Not done** — dashboard still shows upstream branding |

---

## 4. Needs legal or commercial approval

From `THIRD_PARTY_NOTICES.md` §8:

1. **FFmpeg / libx264** — the development build is very likely GPL. Pin a known
   build and record configure flags. Invoking a GPL binary as a subprocess is
   widely held not to create a derivative work, but confirm rather than assume.
2. **Model weights, individually** — MediaPipe `.tflite`, Faster-Whisper,
   TransNetV2. A package licence does not cover the models it ships or
   downloads. MediaPipe Pose fetches its model at first use; pre-bake it.
3. **`psycopg` LGPL-3.0** — fine for a hosted service that ships no binary;
   confirm, and revisit if you ever distribute on-prem.
4. **LLM provider terms** (Groq, Gemini) — commercial use, retention, and
   training. **Transcript text leaves the machine; uploaded video does not.**
   The privacy notice must state this accurately.
5. **`fonts/OFL.txt` is missing** and must accompany the bundled OFL fonts.
6. **Piper voice models** — CC BY / CC BY-SA vary per voice. Share-alike would
   affect derived audio. Resolve before enabling faceless mode.

---

## 5. Operator placeholders to fill

| Placeholder | Where |
|---|---|
| `[NEW_PRODUCT_NAME]` | `product_config.PRODUCT_NAME`, env `PRODUCT_NAME` |
| `[LEGAL_OPERATOR_NAME]` | `product_config`, `LICENSE` line 4, env |
| `[PRODUCT_DOMAIN]` | `product_config`, env |
| `[SUPPORT_EMAIL]` | `product_config`, env |

`product_config.unresolved_placeholders()` lists any still bracketed; wire it
into the readiness endpoint so production cannot start unconfigured.

---

## 6. Environment variables

**Required in production** (no safe default — startup should refuse):
`DATABASE_URL`, `DOWNLOAD_SIGNING_KEY`, `APP_ENV=production`,
`ALLOWED_ORIGINS`, `PRODUCT_NAME`, `LEGAL_OPERATOR_NAME`, `PRODUCT_DOMAIN`,
`SUPPORT_EMAIL`, `IP_HASH_KEY`

**Storage / queue:** `STORAGE_BACKEND` (`local`), `STORAGE_ROOT`, `REDIS_URL`

**Limits:** `BETA_MAX_CONCURRENT_JOBS`, `BETA_MAX_STORAGE_BYTES`,
`BETA_MAX_UPLOAD_BYTES`, `BETA_MAX_SOURCE_SECONDS`, `BETA_RETENTION_HOURS`,
`CREDITS_PER_MINUTE`

**Jobs:** `JOB_STALE_SECONDS`, `JOB_HEARTBEAT_SECONDS`, `ACCEPT_NEW_JOBS`
(operator kill switch)

**Auth:** `SESSION_TTL_DAYS`, `INVITATION_TTL_DAYS`, `EMAIL_TOKEN_TTL_HOURS`,
`MIN_PASSWORD_LENGTH`, `ARGON2_*`

**Pipeline:** `WHISPER_MODEL`, `WHISPER_DEVICE`, `WHISPER_COMPUTE`,
`FFMPEG_ENCODER`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY`, `GEMINI_API_KEY`

`.env.example` still carries the previous self-host profile and has **not** yet
been rewritten to placeholders-only.

---

## 7. Local startup (current state)

```bash
cd ~/projects/shortsmith
source local/env.sh

export DATABASE_URL="sqlite+pysqlite:///./local_dev.sqlite3"   # Postgres in prod
python -m alembic upgrade head

PYTHONPATH=. python -m pytest tests/test_beta_scope_gate.py \
  tests/test_entitlements_credits.py tests/test_accounts_auth.py \
  tests/test_storage_private.py tests/test_jobqueue_durability.py -q
```

The API still starts via `bash local/run-backend.sh`, but on the upstream
in-memory path — it does not yet use the modules above.

---

## 8. Production deployment outline (designed, not built)

Separately runnable: reverse proxy → web/API → worker, with PostgreSQL, Redis
and private storage **not** publicly exposed. Migrations run as a controlled
release step, never at container start. Dependencies are pinned; no repository
cloning or nightly packages in image builds.

---

## 9. Confirmations

- **Deleted cloud code was not restored or reused.** The `cloud/` package was
  not read, copied, translated or derived from. Its leftover compiled bytecode
  was deleted. `BILLING_ENABLED` is pinned `False` and the dead
  `cloud.setup_sync()` call removed. Five test files still importing it are
  listed in §3 as work remaining.
- **No deployment or remote push occurred.** No `git push`, no deploy, no
  service purchased, no real secret used. Note: `origin` still points at
  **upstream** `github.com/mutonby/openshorts` — repoint it before any push.
- The API keys currently in the working `.env` are the owner's own
  development-tier keys, untouched by this work and still gitignored.

---

## 10. Decisions required from the owner

1. **Operating entity** — needed for `LICENSE` and all four placeholders.
2. **Product name and domain.**
3. **FFmpeg build** — accept the GPL-subprocess position, or fund an
   LGPL-only build (changes encoder choices).
4. **Scope confirmation** — is the beta upload-only clipping, as implemented?
   Re-enabling faceless/ranking reopens Piper, stock-provider and URL-ingestion
   questions.
5. **LLM provider** — which, on what commercial terms, and what the privacy
   notice will say about transcripts leaving the machine.
6. **Retention** — 24h is implemented as a field and stated as the default;
   confirm the number the UI will promise.
7. **Credit pricing** — currently 1 credit per started minute.
8. **Whether to finish §3 in-house or continue here**, and in what order.
   Suggested order: API wiring → worker → security middleware → branding and
   legal pages → deployment → observability → smoke test.
