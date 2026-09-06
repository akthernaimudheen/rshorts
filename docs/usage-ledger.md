# Credit and provider usage ledger

Implemented for the private beta before enabling premium voice controls.

## Scope and current behavior

The existing `credit_grants`, `credit_reservations`, and `usage_events` remain
the only source of wallet balance. `usage_operations` projects each new base
generation hold and adds separate holds for future paid provider operations.
`usage_operation_events` is an append-only lifecycle journal. The optional
Deepgram adapter uses this ledger. This does not enable payments or add a
separate voice charge to the existing beta generation price.

The current clip, faceless, and ranking jobs now settle their base credit hold
in the same database transaction as terminal job state. Historical holds are
backfilled by migration without rewriting grants, reservations, or usage.
Historical provider spend and actual usage remain unknown. The base generation
row is not an itemized measure of existing LLM or stock-provider calls.

## Accounting rules

- Every operation has an internal user, project/job ID, scoped idempotency key,
  provider, model, type, usage unit, estimated and actual usage, estimated and
  actual provider cost, optional customer monetary charge, currency, credit
  amounts, request ID, status, timestamps, and a safe error code.
- Included provider operations reserve zero additional customer credits and
  have no wallet reservation. They still record dispatch and provider usage,
  and settle with the project. This keeps beta credits separate from the
  operator's Deepgram character and spending budget.
- `project_id` is the existing job ID snapshot, not a new project table. It
  survives deletion of job/media records. Operations remain owned by users.
- Currency amounts are integer millionths (`*_micros`); quantities use fixed
  decimal precision. Never pass floating-point prices. USD is the default,
  and adapters must explicitly select the currency matching their pricing.
- Unknown usage/cost is NULL. Zero means measured zero. Never substitute an
  estimated character count for provider-confirmed actual usage.
- Provider cost is retained even if rendering subsequently fails. A customer's
  credits are consumed only after the full project succeeds. Unused holds and
  failed/cancelled operations are released; retries cannot double-settle.
- The credit quote is the maximum customer charge. If actual provider usage
  exceeds that quote, preserve actual usage/cost but cap credits at the hold.
  The operator absorbs that overrun. Future adapters must price the quote with
  a bounded input size and compute customer prices consistently with this cap.
- Beta credits are grants, not cash revenue. `user_charge_micros` is NULL on
  successful beta work and zero on refunded work. Do not report gross margin
  where customer revenue or provider cost is unknown. Future credit-pack
  revenue recognition requires an explicit policy, not a currency conversion
  inferred from beta grants.
- Mutations serialize on the owning user. PostgreSQL uses a row lock; SQLite
  acquires its write lock before balance/settlement reads. Reservation status is
  refreshed inside that lock before settlement. Replayed grants must match
  account and amount. Service functions do not commit the caller's transaction.
- Available balance is floored at zero when old grants expire or are revoked;
  there is no customer debt feature. The inherited wallet subtracts lifetime
  usage from active grants. Grant-by-grant expiry allocation is not implemented:
  continue using non-expiring beta grants, and add allocation before selling
  expiring credit packs. This change does not rewrite historical balances.

## Future provider integration contract

Use `usage_ledger.OperationQuote`, `ProviderReceipt`, and `execute_operation`.
The pipeline should invoke an adapter through this common boundary; provider
HTTP details belong to the adapter. Only backend code builds quotes and receipts.

1. Create an operation ID for one intended dispatch, for example
   `tts:<beat-id>:<revision>:<attempt>`. Reuse it on delivery retries. Change the
   revision when input/voice changes. Never generate a fresh key just because
   the worker restarted.
2. Estimate bounded input usage and reserve credits with a server-side price.
3. `execute_operation` commits both reservation and dispatch claim before
   calling the provider. No database lock is held during network I/O.
4. The callback returns `(application_result, ProviderReceipt)`. The receipt
   contains actual provider usage when supplied, exact provider cost under the
   adapter's recorded price, optional provider request ID, and bounded credits
   to charge. Store generated audio separately in private project storage.
5. Success enters `awaiting_project`. `jobqueue.succeed` settles it together
   with the base generation charge. Failure/cancellation releases all holds.
6. Duplicate dispatch raises `OperationAlreadyDispatched`. The adapter must
   reuse a verified saved result or reconcile with the provider; it must not
   blindly resend a request. There are no automatic paid retries in this layer.
7. Timeouts have unknown outcomes. A worker lost after dispatch must be
   reconciled. The terminal-project sweep releases its customer hold without
   inventing provider spend. Late receipts can add actual cost without charging
   the customer again. Exactly-once external execution cannot be promised for
   providers without idempotency or request reconciliation.

`reserve_operation`, `start_operation`, `record_result`, and `fail_operation`
are also available to adapters needing explicit transaction boundaries.
Commit the dispatch claim before any network request. Error codes are a closed
vocabulary; do not store prompts, headers, raw exception messages, or keys in
the ledger. A timeout or connection failure may still cost the platform money;
provider reconciliation remains necessary even after a customer refund.

The ledger is accounting infrastructure. `narration_provider.py` now adds the
Deepgram-specific budget lock, character limits, usage-receipt parsing, private
audio reuse and kill switch. See `DEEPGRAM_NARRATION.md` for configuration and
pricing limitations. Tests mock the provider and spend no Deepgram credit.

## Read access and recovery

`GET /api/usage?limit=50&offset=0` uses the current authenticated user. The
server bounds pagination and returns their operation history and wallet summary.
It accepts no financial mutations. Provider cost, raw request IDs, and errors
are omitted from the customer response. Existing suspended-account and session
checks also apply. Operator cost reporting can query `usage_operations`, grouping
by provider and currency; include unknown-cost counts instead of treating NULL
as free. No new customer history page is included in this backend change.

The worker periodically runs `usage_ledger.reconcile` after stale-job recovery.
It settles successful terminal jobs and releases failed, cancelled, or deleted
projects. Active projects retain their holds. Existing credit reset uses the
same reconciliation and does not refund an active provider operation.

## Deployment and validation

Schema revisions: `9d013cc40a62`, then `f204b490128c`, after `4ba8de24e7da`.

On the intended environment: drain API/worker submissions, take a database
backup, load its server environment, and run:

```sh
cd /root/projects/shortsmith
.venv/bin/alembic upgrade head
```

Then start API and worker together. `DATABASE_URL` must identify the intended
database: the default development DB is not the public preview database.
The existing private-preview launcher sets its DB only inside that script, so
for that deployment the migration command needs the same explicit environment:

```sh
DATABASE_URL=sqlite+pysqlite:////root/projects/shortsmith/preview.sqlite3 .venv/bin/alembic upgrade head
```

Do not restart the new code against the old schema. Do not run a destructive
schema downgrade once real provider history is recorded; prefer rolling back
the application while retaining the additive tables. The second migration
refuses downgrade if it would discard zero-credit provider operations.

Relevant checks:

```sh
.venv/bin/pytest tests/test_usage_ledger.py tests/test_usage_ledger_migration.py tests/test_entitlements_credits.py tests/test_jobqueue_durability.py tests/test_api_beta_integration.py tests/test_worker_processing.py -q
.venv/bin/pytest -q
```

Tests cover isolated persistent SQLite databases, concurrent sessions, actual
Alembic upgrades/downgrades, authenticated API access, and a counted mock provider.
They do not call Deepgram or validate live PostgreSQL behavior. Narration tests
combine mocked TTS with real FFmpeg audio processing; live provider quality and
account-specific pricing require operator checks.
