"""The OpenAI-compatible moment-picker backend (llm_backend.py).

Self-hosters asked for a pipeline that never calls Google. The transcript
passes go to any /chat/completions server when LLM_BASE_URL is set; these
tests pin the contract main.py relies on: same (parsed, cost) shape as the
Gemini stage, schema validation, and the response_format fallback ladder.
"""
import json

import httpx
import pytest

import gemini_worker
import llm_backend


@pytest.fixture
def local(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "http://llm.test/v1")
    monkeypatch.setenv("LLM_MODEL", "qwen2.5:14b")
    monkeypatch.delenv("LLM_PROVIDER", raising=False)


def _serve(handler, monkeypatch):
    """Route llm_backend's httpx client through an in-process handler."""
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(llm_backend, "_client",
                        lambda **kw: httpx.Client(transport=transport, **kw))


def _completion(payload, usage=None):
    return httpx.Response(200, json={
        "choices": [{"message": {"role": "assistant", "content": json.dumps(payload)}}],
        "usage": usage or {"prompt_tokens": 120, "completion_tokens": 40},
    })


# --- activation -----------------------------------------------------------

def test_inactive_without_a_base_url(monkeypatch):
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    assert llm_backend.active() is False
    assert llm_backend.describe() is None


def test_base_url_alone_activates_and_describes(local):
    assert llm_backend.active() is True
    assert llm_backend.describe() == {
        "provider": "openai", "model": "qwen2.5:14b", "baseUrl": "http://llm.test/v1"}


def test_explicit_gemini_provider_wins_over_base_url(local, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    assert llm_backend.active() is False


# --- generate_json ---------------------------------------------------------

def test_returns_validated_payload_and_zero_cost(local, monkeypatch):
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers.get("authorization")
        return _completion({"windows": [{"id": "w0", "start": 0, "end": 90, "score": 88, "reason": "hook"}]})

    _serve(handler, monkeypatch)
    parsed, cost = llm_backend.generate_json("prompt", gemini_worker.ScoreResponse)

    assert seen["url"] == "http://llm.test/v1/chat/completions"
    assert seen["body"]["model"] == "qwen2.5:14b"
    assert seen["body"]["response_format"]["type"] == "json_schema"
    assert seen["auth"] == "Bearer ollama"  # documented placeholder when no key is set
    assert parsed["windows"][0]["score"] == 88
    assert cost["total_cost"] == 0.0 and cost["local"] is True
    assert cost["input_tokens"] == 120 and cost["output_tokens"] == 40


def test_falls_back_to_json_object_when_schema_mode_is_rejected(local, monkeypatch):
    formats = []

    def handler(request):
        body = json.loads(request.content)
        fmt = (body.get("response_format") or {}).get("type")
        formats.append(fmt)
        if fmt == "json_schema":
            return httpx.Response(400, json={"error": {"message": "response_format json_schema not supported"}})
        return _completion({"windows": []})

    _serve(handler, monkeypatch)
    parsed, _ = llm_backend.generate_json("prompt", gemini_worker.ScoreResponse)
    assert formats == ["json_schema", "json_object"]
    assert parsed == {"windows": []}


def test_code_fenced_json_is_accepted(local, monkeypatch):
    """Small models wrap the object in ```json fences even when told not to."""
    def handler(request):
        text = "```json\n" + json.dumps({"windows": []}) + "\n```"
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}], "usage": {}})

    _serve(handler, monkeypatch)
    parsed, _ = llm_backend.generate_json("prompt", gemini_worker.ScoreResponse)
    assert parsed == {"windows": []}


def test_schema_violation_raises_instead_of_leaking_into_the_pipeline(local, monkeypatch):
    _serve(lambda r: _completion({"windows": [{"id": "w0"}]}), monkeypatch)
    with pytest.raises(Exception) as exc:
        llm_backend.generate_json("prompt", gemini_worker.ScoreResponse)
    assert "validation error" in str(exc.value)


def test_server_errors_surface_with_status_and_url(local, monkeypatch):
    _serve(lambda r: httpx.Response(503, text="loading model"), monkeypatch)
    with pytest.raises(RuntimeError) as exc:
        llm_backend.generate_json("prompt", gemini_worker.ScoreResponse)
    assert "503" in str(exc.value) and "loading model" in str(exc.value)


# --- rate limiting --------------------------------------------------------
#
# Five cold-topic renders failed in a row on a free-tier tokens-per-minute
# rejection: one other job was running, and the previous behaviour raised
# immediately instead of waiting the sixteen seconds the server had just
# asked for.

def _rate_limited(body='{"error":{"message":"Rate limit reached. Please try '
                       'again in 2.5s."}}'):
    return httpx.Response(429, text=body)


def test_a_rate_limited_request_is_retried(local, monkeypatch):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return _completion({"windows": []}) if calls["n"] > 1 else _rate_limited()

    _serve(handler, monkeypatch)
    monkeypatch.setattr(llm_backend.time, "sleep", lambda _s: None)
    parsed, _cost = llm_backend.generate_json("prompt",
                                              gemini_worker.ScoreResponse)
    assert calls["n"] == 2
    assert parsed["windows"] == []


def test_the_wait_comes_from_what_the_server_said(local):
    """The body wins over the header. Groq sends a coarse "60" in the header
    while the body says "try again in 10.18s"; obeying the header turns a
    ten-second wait into a minute, and three of those is most of a render's
    time spent doing nothing."""
    assert llm_backend._retry_after(_rate_limited()) == pytest.approx(3.0)
    precise = httpx.Response(429, headers={"Retry-After": "60"},
                             text="Please try again in 4.0s")
    assert llm_backend._retry_after(precise) == pytest.approx(4.5)
    assert llm_backend._retry_after(
        httpx.Response(429, headers={"Retry-After": "9"})) == 9.0
    assert llm_backend._retry_after(httpx.Response(429, text="no")) == 5.0


def test_an_output_ceiling_is_sent_when_asked_for(local, monkeypatch):
    """A rate limiter charges for what a request RESERVES, not what it uses.
    Unspecified, a 1,700-token prompt was counted as 6,066 against an
    8,000-per-minute allowance and could not run alongside anything else."""
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return _completion({"windows": []})

    _serve(handler, monkeypatch)
    llm_backend.generate_json("p", gemini_worker.ScoreResponse,
                              max_output_tokens=2500)
    assert seen["body"]["max_tokens"] == 2500


def test_a_schema_the_server_will_not_enforce_falls_down_the_ladder(local,
                                                                    monkeypatch):
    """Groq answers a schema it cannot enforce with `json_validate_failed` and
    an EMPTY failed_generation - no mention of "format" anywhere - so the
    ladder never fired and a request that succeeds perfectly well in
    json_object mode surfaced as a hard 400."""
    seen = []

    def handler(request):
        body = json.loads(request.content)
        kind = (body.get("response_format") or {}).get("type", "none")
        seen.append(kind)
        if kind == "json_schema":
            return httpx.Response(400, text=(
                '{"error":{"message":"Failed to validate JSON. Please adjust '
                'your prompt.","code":"json_validate_failed",'
                '"failed_generation":""}}'))
        return _completion({"windows": []})

    _serve(handler, monkeypatch)
    parsed, _cost = llm_backend.generate_json("p", gemini_worker.ScoreResponse)
    assert seen == ["json_schema", "json_object"]
    assert parsed["windows"] == []


def test_a_genuine_bad_request_still_raises(local, monkeypatch):
    _serve(lambda r: httpx.Response(400, text="model does not exist"),
           monkeypatch)
    with pytest.raises(RuntimeError, match="400"):
        llm_backend.generate_json("p", gemini_worker.ScoreResponse)


def test_a_daily_ceiling_is_not_waited_out(local, monkeypatch):
    """A per-minute limit clears in seconds. A per-day one does not: waiting a
    minute three times and failing anyway spends three minutes and hides which
    ceiling was actually hit."""
    calls = {"n": 0}
    daily = ('{"error":{"message":"Rate limit reached ... on tokens per day '
             '(TPD): Limit 200000, Used 197855, Requested 2926. Please try '
             'again in 5m37.392s."}}')

    def handler(request):
        calls["n"] += 1
        return httpx.Response(429, text=daily)

    _serve(handler, monkeypatch)
    monkeypatch.setattr(llm_backend.time, "sleep",
                        lambda _s: pytest.fail("waited on a daily limit"))
    with pytest.raises(RuntimeError) as caught:
        llm_backend.generate_json("p", gemini_worker.ScoreResponse)
    assert calls["n"] == 1
    assert "tokens per day" in str(caught.value)


def test_a_long_wait_is_refused_even_without_the_daily_wording(local,
                                                               monkeypatch):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(429, text="Please try again in 12m0.0s")

    _serve(handler, monkeypatch)
    monkeypatch.setattr(llm_backend.time, "sleep",
                        lambda _s: pytest.fail("waited twelve minutes"))
    with pytest.raises(RuntimeError):
        llm_backend.generate_json("p", gemini_worker.ScoreResponse)
    assert calls["n"] == 1


def test_minutes_and_seconds_are_both_parsed():
    assert llm_backend._requested_wait(
        httpx.Response(429, text="try again in 10.18s")) == pytest.approx(10.18)
    assert llm_backend._requested_wait(
        httpx.Response(429, text="try again in 5m37.39s")) == pytest.approx(337.39)
    assert llm_backend._requested_wait(httpx.Response(429, text="soon")) is None


def test_no_ceiling_is_sent_by_default(local, monkeypatch):
    """Every existing caller must send exactly the request it always did."""
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return _completion({"windows": []})

    _serve(handler, monkeypatch)
    llm_backend.generate_json("p", gemini_worker.ScoreResponse)
    assert "max_tokens" not in seen["body"]


def test_the_wait_is_bounded(local):
    assert llm_backend._retry_after(
        httpx.Response(429, headers={"Retry-After": "9999"})) == 60.0


def test_retries_give_up_rather_than_looping(local, monkeypatch):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return _rate_limited()

    _serve(handler, monkeypatch)
    monkeypatch.setattr(llm_backend.time, "sleep", lambda _s: None)
    monkeypatch.setenv("LLM_RATE_LIMIT_RETRIES", "2")
    with pytest.raises(RuntimeError):
        llm_backend.generate_json("prompt", gemini_worker.ScoreResponse)
    # Two waits plus the original, and then it raises rather than walking the
    # response_format ladder: a rate limit is not the server rejecting a
    # format, so asking again in a different shape would just spend three more
    # requests against the limit that is already exhausted.
    assert calls["n"] == 3


def test_only_rate_limits_are_retried(local, monkeypatch):
    """401 is a configuration problem; waiting only makes it slower. And a
    5xx has its own handling in the caller, which this must not pre-empt."""
    for status in (401, 503):
        calls = {"n": 0}

        def handler(request, _s=status):
            calls["n"] += 1
            return httpx.Response(_s, text="nope")

        _serve(handler, monkeypatch)
        monkeypatch.setattr(llm_backend.time, "sleep", lambda _s: None)
        with pytest.raises(RuntimeError):
            llm_backend.generate_json("prompt", gemini_worker.ScoreResponse)
        assert calls["n"] == 1, status


# --- main.py routing (needs the heavy deps; skipped on minimal CI) ------------

def test_stage_routes_to_local_backend_and_retries_transient(local, monkeypatch):
    main = pytest.importorskip("main")
    monkeypatch.setattr(main.time, "sleep", lambda *_: None)
    calls = {"n": 0}

    def fake_generate(prompt, schema, model=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ConnectError("ConnectError: connection refused")
        return {"windows": [{"id": "w0", "start": 0, "end": 1, "score": 50, "reason": ""}]}, {"total_cost": 0.0}

    monkeypatch.setattr(llm_backend, "generate_json", fake_generate)
    parsed, cost = main._run_gemini_stage(None, "qwen2.5:14b", "prompt", gemini_worker.ScoreResponse)
    assert calls["n"] == 2
    assert parsed["windows"][0]["score"] == 50
    assert cost["total_cost"] == 0.0


def test_score_batch_shrinks_for_local_models(local, monkeypatch):
    main = pytest.importorskip("main")
    monkeypatch.delenv("LLM_SCORE_BATCH", raising=False)
    assert main.score_batch_size() == 3
    monkeypatch.setenv("LLM_SCORE_BATCH", "5")
    assert main.score_batch_size() == 5
    monkeypatch.delenv("LLM_BASE_URL")
    monkeypatch.delenv("LLM_SCORE_BATCH")
    assert main.score_batch_size() == 8
