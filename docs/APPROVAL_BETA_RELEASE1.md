# Approval-only beta — Release 1

## Implemented

The existing FastAPI Studio, clip/faceless/ranking pipelines, cookie sessions,
private downloads and derived credit wallet remain in place. New routes add
Google authorization-code login, application status and a separate admin screen.

- Google uses server-side code exchange, PKCE S256, expiring single-use state,
  browser-bound state cookie, nonce, and Google's ID-token signature/audience/
  issuer/expiry verification. Only verified email identities are accepted.
- Existing email accounts continue to use their existing password. Google does
  not silently link to an existing email account, including an administrator.
- New Google accounts apply with name, intended use and optional HTTPS/HTTP link.
  Account creation itself does not consume an intake slot. Completed applications do.
- `beta_control` serializes application completion and caps intake at 40. Replays
  do not consume slots. Rejection never reopens intake. The counter cannot decrease.
  At 40, this first-intake control cannot reopen; a later intake is a separate release.
- Applications have pending/approved/rejected/suspended states. Pending/rejected/
  suspended applicants can inspect their status, but cannot generate.
- Approval grants 30 credits once using unique `beta-welcome:<user-id>` references
  in existing `credit_grants`. Existing accounts receive no new welcome grant.
- Admin Overview, Applications, Users, Credits, Jobs, Controls and Audit are
  server-authorized. Existing `audit_events` serves as the admin audit log.
  Credits are positive ledger grants with a reason and transaction reference;
  balances are not overwritten. Existing private-test reset routes remain
  admin-only and create additive grants; they do not overwrite a balance.
- API enqueue/reservation, worker entry/stage checks and provider dispatch enforce
  approval and generation controls. Worker jobs require an owned held reservation;
  they do not require extra free credits after those credits have been reserved.
  Emergency pause cancels running jobs at the next worker check and releases holds;
  an already-dispatched external request cannot be recalled.
- Reset/verification API responses never include development tokens. SMTP sends
  links with tokens in the URL fragment. Consumption is atomic; resetting a password
  revokes all sessions. Suspended/deletion-requested accounts cannot resolve sessions.

## Migrations and preservation

`approval_beta_0700` adds beta_control, beta_applications, google_identities and
google_oauth_attempts. `approval_beta_0701` preserves pre-existing non-Google users
as uncounted legacy members, preserving suspension, credits, jobs and assets.
Owner and pre-existing test accounts are thus outside new intake. No email pattern
automatically exempts future sign-ups. No data reset or reseed is required.

0701 also protects credit_grants/usage_events from update/delete and prevents
decreasing/deleting intake history. Financial history must be retained; an erasure
workflow must anonymize rather than delete those records. Downgrade refuses to erase
this history. Disable flags to roll back application behavior.

The public SQLite database was backed up to
`backups/20260907T035005Z/local_dev.sqlite3`, upgraded from 0700 to 0701, and
copied transactionally into the Supabase PostgreSQL database. The transfer
preserved 2 users, 6 jobs, 18 assets, grants, reservations, usage records,
sessions and audit history. Per-user credit summaries match between SQLite and
PostgreSQL. Supabase is at `approval_beta_0701`; registration and generation are
closed. Its unused Data API is disabled because this application connects to
PostgreSQL directly.

## Rollout — WSL Ubuntu

First identify the database already used by both API and worker. The earlier chat's
claim that a Cloudflare tunnel necessarily uses a different database was incorrect:
the tunnel can forward to this same local server. Never enter a placeholder database
URL, and do not run `_seed_preview.py` again against existing accounts.

1. Back up the actual database and private media. Stop new intake and let active
   jobs finish. Stop API and worker before migration. Preserve their existing
   DATABASE_URL and STORAGE_ROOT settings.
2. In Ubuntu: `cd /root/projects/shortsmith`, then run
   `.venv/bin/alembic upgrade head` with that same DATABASE_URL. If the current
   process intentionally uses the default local_dev.sqlite3, leave DATABASE_URL
   unset. Do not switch it to preview.sqlite3 just to enable this release.
3. Install updated requirements in the existing environment (google-auth 2.57.1
   is now explicit). Build with `source local/env.sh`, then
   `cd dashboard && npm run build`. Run both API and worker with matching flags.
4. Keep APPROVAL_BETA_ENABLED=false and GOOGLE_OAUTH_ENABLED=false until migration
   review and staging verification are complete. They default false in code.
5. Configure a Google Web OAuth client, public privacy/terms pages and consent
   screen. Restrict redirect URLs to the actual deployment. Configure:

   - GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET (server only)
   - GOOGLE_REDIRECT_URI=https://rshorts.akthernaimudheen.in/api/auth/google/callback
   - AUTH_PUBLIC_ORIGIN=https://rshorts.akthernaimudheen.in
   - SMTP_HOST, SMTP_PORT=465, SMTP_FROM, SMTP_USERNAME, SMTP_PASSWORD

   The example domain is the existing tunnel domain shown in this task; confirm it
   remains the intended origin. For localhost OAuth testing use an explicitly
   registered http://localhost:<port>/api/auth/google/callback URI. HTTP callbacks
   are refused in production. Use the same origin for UI and API.
6. Configure existing production cookie/origin settings, including APP_ENV=production,
   ALLOWED_ORIGINS and the documented signing/hash keys. Do not expose the known
   preview administrator password as public production access; replace preview
   credentials through a verified recovery/owner workflow before inviting users.
7. Enable APPROVAL_BETA_ENABLED=true and GOOGLE_OAUTH_ENABLED=true in both API and
   worker, restart them together, sign in as an existing administrator, and open
   Administration. Verify migrated accounts and balances. Registration/generation
   remain closed in the database until explicitly opened in Controls with a reason.
8. Verify a real Google sign-in, application, approval, exactly one 30-credit grant,
   generation, emergency pause and email recovery in staging. Then open intake.

Google reference: https://developers.google.com/identity/openid-connect/openid-connect

## Verification and limits

### Active job count follow-up (2026-09-06)

- The entitlement summary and concurrency limit now use the same owner-scoped
  active job query. Queued, claimed and running jobs occupy slots regardless of
  whether a credit reservation exists; terminal jobs free the slot.
- Studio applies successful count updates even when another data request fails,
  polls every five seconds, refreshes on focus, and refreshes after submission
  errors. It shows the active job stage alongside occupied slots.
- 161 targeted tests passed across credits, API, queue, ranking and approval.
  Changed frontend files passed lint; the frontend production build passed.
- Browser verification on port 8016: an isolated queued faceless test job showed
  Active jobs 1 and 1/1 slots with no credit hold. Cancelling it through the UI
  changed the count to 0 and removed the occupied-slot message. The test record
  remains cancelled in the isolated QA database; no customer jobs were changed.
- Aikido scanning still requires connector sign-in; no scan result is claimed.

- 1,068 tests passed and 3 skipped across auth, approvals, concurrent intake,
  migration, API isolation, wallet, provider ledger, faceless/ranking, quality
  review and worker tests.
- Production frontend build passed. Shipped beta frontend files passed targeted lint.
  Full frontend lint reports pre-existing unused-variable errors in Legal.jsx,
  FacelessTab.jsx and PricingPage.jsx.
- Admin Overview, sign-in, privacy and terms rendered against Supabase in the
  isolated browser preview on port 8017. The dashboard showed 2 users, 6 jobs,
  zero counted registrations, registration closed and generation paused.
- A production-mode rehearsal passed readiness, secure headers, disabled API
  docs, Google callback/scopes/state/nonce/PKCE cookie setup, and the two legal
  deep links. Google secrets were not printed, and its test OAuth state was removed.
- Aikido scan attempted; unavailable because the connector requires sign-in.
- Real Google consent and real SMTP delivery still require rollout verification.
- Cloudflare currently returns 200 from the existing port-8000 SQLite process.
  Nothing has been pushed or cut over, and production feature flags remain disabled.
