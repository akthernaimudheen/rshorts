# Optional Deepgram narration

Reviewed 2026-09-06. Model: `aura-2-thalia-en`, configurable within Aura-2.
The backend sends batch text to `https://api.deepgram.com/v1/speak`; it requests
mono 24 kHz linear16 WAV with configurable speed (0.7–1.5). It does not download
voice models or switch to the separate Flux endpoint.

## Operator setup

Keep `DEEPGRAM_API_KEY` in the environment's server secret configuration, never
in a browser variable or commit. Configure `VOICE_PROVIDER=auto` to use Deepgram
within the studio budget; `piper` disables paid TTS. `deepgram` also permits a
Piper fallback. The key's presence does not bypass Piper's commercial gate.
Use the existing protected Faceless form; no new paid button is required.

Defaults cap one request at 2,000 characters, one job at 8,000, global daily
use at 10,000, per-user daily use at 5,000 and lifetime use at 25,000. Lifetime
usage does not reset on a worker restart. Estimated spend is capped at $2 using
60 USD millionths per character. This is an operator-selected conservative
estimate, not a guarantee of the account's invoice rate. Input UTF-8 byte
length provides a conservative multibyte budget estimate. Set the actual
credit expiry in `DEEPGRAM_DISABLE_AFTER`; rshorts cannot infer that date or
read the remaining promotional credit from a TTS key.

The global database budget lock serializes preflight across workers/users.
Dispatch commits before network I/O. Failed and uncertain requests continue
to consume estimated provider budget. There are no automatic paid retries.
`dg-char-count` supplies actual usage when present; actual monetary cost stays
unknown unless the operator configures a confirmed account rate through
`DEEPGRAM_COST_MICROS_PER_CHAR`. Provider request IDs stay server-side. Customer
credits are not provider dollars; this beta includes narration in the base
generation price. Failed projects refund customer holds but not provider spend.

Private audio caching keys exact text, model, speed, format and user. Concurrent
duplicates share a cache lock. Files expire after 24 hours by default and user
deletion purges that user's cache. A partial narration failure uses Piper for
the whole video so voices do not change mid-story. Valid paid audio remains
cached for later reuse. If Piper is not permitted, the job fails without
granting voice clearance. Exports include the actual provider in metadata/UI.

## Terms and output assumptions

- [API contract](https://developers.deepgram.com/reference/text-to-speech/speak-request)
  documents Aura-2 REST, WAV output, speed and `mip_opt_out`. Requests set
  `mip_opt_out=true`; this can change pricing. Confirm your account rate.
- [Terms](https://deepgram.com/terms), updated 2026-08-06: input and output are
  customer content, subject to rights held and service restrictions. Underlying
  models remain Deepgram's. Output may not be unique. Obtain input permissions,
  label synthetic narration and review outputs before publishing. Do not train
  a competing replacement voice model on generated Deepgram audio.
- [Pricing](https://deepgram.com/pricing): reconcile estimates with actual
  billing and promotional-credit expiry. Do not automatically spend the full
  credit balance or treat promotional credit as an ongoing free service.

Edited narration in customer videos is the intended use, subject to the
current account terms, input rights and applicable disclosure obligations.
This document records assumptions, not a blanket commercial-readiness claim.
Piper engine/model licensing remains separate; Amy remains unverified for
commercial use under the existing policy.

## Validation and sample

Run offline checks:

```sh
cd /root/projects/shortsmith
.venv/bin/pytest -q tests/test_narration_provider.py tests/test_stock_media.py tests/test_usage_ledger.py tests/test_usage_ledger_migration.py
```

For a standalone private Piper sample (uses your configured script provider
and stock APIs, but no paid Deepgram request):

```sh
cd /root/projects/shortsmith
source local/env.sh
APP_ENV=private_preview PIPER_ENABLED=true VOICE_PROVIDER=piper python faceless_local.py "Why ocean waves break near the shore"
```

Use the authenticated Faceless form to test Deepgram: the worker supplies the
owned job and ledger context. The standalone CLI intentionally stays on Piper
because it has no authenticated account/project for provider accounting.
