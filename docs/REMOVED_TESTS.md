# Removed upstream tests — and where their behaviour went

The suite must pass with nothing excluded. These upstream test files could not,
because they exercise HTTP routes or a package that the commercial beta
deliberately removed. Each row records the decision and, where the underlying
behaviour still matters, the first-party test that now covers it.

Policy applied: **replace when the intended behaviour is still relevant;
delete only when the feature was intentionally removed.**

## Phase 1/2 — deleted `cloud/` package (4 files, collection errors)

| File | Decision | Why | Replacement |
|---|---|---|---|
| `test_billing_states.py` | **Deleted** | Subscription/checkout state gates. Payments are intentionally not part of the beta; the code under test is gone with `cloud/`. | none — `entitlements.summary()` reports `billingActive: False`, asserted in `test_entitlements_credits.py` |
| `test_mcp_oauth.py` | **Deleted** | OAuth for the MCP agent endpoint. The MCP router is not mounted in the beta and the endpoint is closed by the scope gate. | none — closure asserted in `test_beta_scope_gate.py` |
| `test_metering_free_plan.py` | **Deleted** | Free-plan eligibility from `cloud.config` / `cloud.metering`. | `test_entitlements_credits.py` (24 tests) covers the replacement entitlement model |
| `test_job_error_text.py` | **Replaced** → `test_job_errors.py` | Half of it exercised `cloud.alerts._classify_failure` (gone); the other half exercised `app._job_error_text`, which survives and the worker uses. | `test_job_errors.py` keeps the `_job_error_text` cases and rewrites classification against `job_errors.py` |

## Phase 3 — routes removed or now authenticated (7 files, 53 failures)

These failed with 404 (route intentionally unregistered or closed by the scope
gate) or 401 (the endpoint now requires authentication, which is the change).

| File | Tests | Decision | Why | Replacement |
|---|---|---|---|---|
| `test_rerender_endpoint.py` | 15 | **Deleted** | `/api/clip/rerender` — the clip editing suite is out of beta scope and closed by the gate. | none — closure asserted in `test_beta_scope_gate.py` |
| `test_reframe_endpoint.py` | 7 | **Deleted** | `/api/clip/reframe` — same editing suite. | none — same |
| `test_process_handover.py` | 7 | **Deleted** | Thumbnail-session → process handover. The thumbnail studio is out of beta scope. | none — same |
| `test_agent_uploads.py` | 8 | **Deleted** | The legacy two-step presign + `PUT /api/uploads/{id}` agent flow. The beta uploads in one authenticated POST, and the PUT route was unregistered in Phase 3. | `test_api_beta_integration.py` upload cases; `test_route_table.py::test_legacy_upload_put_is_unregistered` |
| `test_short_source_gate.py` | 7 | **Deleted, behaviour replaced** | It targeted the unregistered legacy process route. The newer YouTube path validates an exact supported host in `source_urls.py`, then the durable worker checks metadata and source duration before downloading. | `test_source_urls.py`, `test_api_beta_integration.py`, and `test_worker_processing.py` |
| `test_source_access.py` | 6 | **Deleted** | `/api/source-url` handed back a source path, plus the `cloud` URL-signature helper. Both are replaced by a different design: no public path, owner-scoped endpoints only. | `test_storage_private.py` signature cases (bound to asset **and** user, expiry, tampering) and `test_api_beta_integration.py` cross-user cases |
| `test_deploy_drain.py` | 3 | **Deleted, behaviour replaced** | Tested an HTTP drain endpoint on the API. In the beta the API does not process video, so draining the API is not the operation that matters — draining the **worker** is. | `test_worker_processing.py` graceful-shutdown cases |

## What was explicitly NOT deleted

`app.py` retains `process_endpoint`, `get_status`, `create_upload`,
`_job_error_text` and the whole pipeline (`main.py`, `reframe_v2.py`,
`subtitles.py`, …). Only the HTTP registrations were removed; the worker calls
this code. `test_route_table.py::test_reusable_pipeline_functions_survived_route_removal`
fails if any of it disappears.
