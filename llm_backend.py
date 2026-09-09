"""Text-only LLM backend for the moment picker: any OpenAI-compatible server.

Ollama, LM Studio, vLLM, llama.cpp's server, LocalAI and OpenRouter all speak
``POST {base}/chat/completions``. When ``LLM_BASE_URL`` is set (or
``LLM_PROVIDER=openai``), the transcript scoring and detail passes in
``main.get_viral_clips`` go here instead of Gemini, so a self-hosted install
can run the whole pipeline without a Google key.

What stays on Gemini, because it needs a model that can look at frames or a
video file: the layout picker (``layout_picker.py``), the on-screen content
detector (``screencast_layout.py``) and the silent-video path
(``main.get_visual_clips``). Without a Gemini key those degrade the way they
already did: the first two return "none", the third fails the job with a clear
message. Nothing in this module is imported by them.

Structured output: the prompts already spell out the exact JSON shape, so a
plain ``json_object`` mode is enough for most models. The request first asks
for ``json_schema`` (Ollama, vLLM, llama.cpp and LM Studio enforce it); a
server that rejects that field gets the same request again with
``json_object``, then with no ``response_format`` at all. Whatever comes back
is validated with the same pydantic model Gemini's ``response_schema`` uses,
so ``main.py`` sees one shape regardless of provider.
"""
from __future__ import annotations

import logging
import re
import time
import json
import os
from typing import Optional, Tuple, Type

import httpx
from pydantic import BaseModel

log = logging.getLogger("llm_backend")

DEFAULT_MODEL = "llama3.1:8b"
DEFAULT_TIMEOUT = 600.0  # local models on CPU are slow; a scoring batch can take minutes


def provider() -> str:
    """``"openai"`` when a compatible endpoint is configured, else ``"gemini"``."""
    explicit = (os.environ.get("LLM_PROVIDER") or "").strip().lower()
    if explicit in ("openai", "ollama", "local", "openai-compatible"):
        return "openai"
    if explicit == "gemini":
        return "gemini"
    return "openai" if base_url() else "gemini"


def base_url() -> str:
    return (os.environ.get("LLM_BASE_URL") or "").strip().rstrip("/")


def model_name() -> str:
    return (os.environ.get("LLM_MODEL") or "").strip() or DEFAULT_MODEL


def active() -> bool:
    """True when the moment picker should call the OpenAI-compatible server."""
    return provider() == "openai" and bool(base_url())


def describe() -> Optional[dict]:
    """What ``/api/config`` tells the dashboard, or ``None`` when inactive."""
    if not active():
        return None
    return {"provider": "openai", "model": model_name(), "baseUrl": base_url()}


def _timeout() -> float:
    try:
        return float(os.environ.get("LLM_TIMEOUT") or DEFAULT_TIMEOUT)
    except ValueError:
        return DEFAULT_TIMEOUT


def _headers() -> dict:
    # Ollama ignores the key but the OpenAI client convention (and vLLM with
    # --api-key) wants the header present; "ollama" is the documented placeholder.
    key = (os.environ.get("LLM_API_KEY") or "ollama").strip()
    return {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}


def _client(**kwargs) -> httpx.Client:
    """Factory so tests can swap in ``httpx.MockTransport``."""
    return httpx.Client(timeout=_timeout(), **kwargs)


def _response_formats(schema: Type[BaseModel]):
    name = getattr(schema, "__name__", "response").lower()
    yield {"type": "json_schema",
           "json_schema": {"name": name, "schema": schema.model_json_schema()}}
    yield {"type": "json_object"}
    yield None


def _is_format_rejection(resp: httpx.Response) -> bool:
    """Whether this 400 means "I cannot do that response_format".

    The ladder exists to degrade from json_schema to json_object to nothing,
    and it can only do that if it recognises the refusal. Groq answers a
    schema it will not enforce with `json_validate_failed` and an EMPTY
    `failed_generation` - no mention of "format" anywhere - so the ladder
    never fired and a schema the server simply could not handle surfaced as a
    hard error. The same request in json_object mode succeeds.
    """
    if resp.status_code not in (400, 422):
        return False
    body = resp.text.lower()
    return ("response_format" in body or "json_schema" in body
            or "json_object" in body or "format" in body
            or "json_validate_failed" in body
            or "failed to validate json" in body)


def _retry_after(resp) -> float:
    """How long the server asked us to wait, in seconds.

    Groq puts the answer in the error body ("try again in 16.34s") as well as
    in the header, and the body is the one that is actually present on a
    free-tier tokens-per-minute rejection.
    """
    # The BODY first, because it is the precise one. Groq's header is a coarse
    # "60" on a tokens-per-minute rejection while the body says "try again in
    # 10.18s" - obeying the header turns a ten-second wait into a minute, and
    # three of those is most of a render's budget spent doing nothing.
    asked = _requested_wait(resp)
    if asked is not None:
        return min(60.0, max(1.0, asked + 0.5))
    header = (resp.headers or {}).get("Retry-After", "")
    try:
        if header:
            return min(60.0, max(1.0, float(header)))
    except (TypeError, ValueError):
        pass
    return 5.0


def _requested_wait(resp) -> Optional[float]:
    """The exact delay the body asks for, in seconds, or None.

    Handles both shapes Groq uses: "try again in 10.18s" for a per-minute
    limit and "try again in 5m37.39s" for a per-day one.
    """
    text = resp.text or ""
    match = re.search(r"try again in (?:([\d.]+)m)?([\d.]+)s", text, re.I)
    if not match:
        return None
    try:
        minutes = float(match.group(1) or 0)
        return minutes * 60 + float(match.group(2))
    except (TypeError, ValueError):
        return None


def _worth_waiting(resp) -> bool:
    """Whether retrying can plausibly succeed before the caller gives up.

    A per-MINUTE limit clears in seconds and is worth waiting out. A per-DAY
    limit does not: the free tier allows two hundred thousand tokens a day,
    and once that is spent the answer is minutes or hours away. Retrying three
    times at a minute each then failing anyway wastes three minutes and tells
    the operator nothing - the error should arrive immediately and say which
    ceiling was hit.
    """
    asked = _requested_wait(resp)
    if asked is not None and asked > _MAX_TOTAL_WAIT:
        return False
    return "per day" not in (resp.text or "").lower() and \
        "(TPD)" not in (resp.text or "")


# The most a render is willing to spend waiting for a rate limit, in total.
_MAX_TOTAL_WAIT = 180.0


def _post_with_backoff(client, url: str, body: dict):
    """One request, retried while the provider says it is rate limited.

    Free-tier Groq allows eight thousand tokens a minute across the whole
    organisation, so a second job running at the same time is enough to be
    refused - and the previous behaviour raised immediately, which failed the
    render rather than waiting the sixteen seconds the server had just asked
    for. Five cold-topic renders failed this way in a row.

    Bounded, and deliberately narrow: 429 only, three waits, never more than a
    minute each. 5xx is left alone - a server error surfaces exactly as it did
    before, because "loading model" from a local Ollama and a rate limit from
    a hosted provider are different problems with different right answers, and
    the caller already handles the first.
    """
    attempts = max(1, _int_env("LLM_RATE_LIMIT_RETRIES", 3, 6))
    for attempt in range(attempts + 1):
        resp = client.post(url, json=body, headers=_headers())
        if resp.status_code != 429 or attempt >= attempts:
            return resp
        if not _worth_waiting(resp):
            # A daily ceiling. Waiting a minute three times and failing anyway
            # spends three minutes and hides which limit was actually hit.
            log.warning("llm rate limit is not per-minute; not retrying")
            return resp
        delay = _retry_after(resp)
        log.info("llm rate limited; waiting %.1fs then retrying (%d/%d)",
                 delay, attempt + 1, attempts)
        time.sleep(delay)
    return resp


def _int_env(name: str, default: int, maximum: int) -> int:
    try:
        value = int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default
    return max(0, min(value, maximum))


def generate_json(prompt: str, schema: Type[BaseModel], model: Optional[str] = None,
                  max_output_tokens: Optional[int] = None,
                  ) -> Tuple[dict, Optional[dict]]:
    """One chat completion that must come back as JSON matching ``schema``.

    Returns ``(parsed_dict, cost_analysis)`` in the exact shape
    ``main._run_gemini_stage`` returns, so the caller does not branch on the
    provider. Raises on HTTP errors, empty bodies and schema violations.

    Rate limiting is handled HERE rather than by the caller, because it is a
    property of the provider rather than of any particular request: free-tier
    Groq allows eight thousand tokens a minute for the whole organisation, so
    one other job running is enough to be refused. Every other retry decision
    still belongs to the caller, same as for Gemini.
    """
    import gemini_worker  # local import: keeps this module free of the google SDK

    url = f"{base_url()}/chat/completions"
    model = model or model_name()
    messages = [
        {"role": "system", "content": "You answer with a single JSON object and nothing else."},
        {"role": "user", "content": prompt},
    ]
    last_rejection: Optional[str] = None
    with _client() as client:
        for fmt in _response_formats(schema):
            body = {"model": model, "messages": messages, "temperature": 0.2, "stream": False}
            if max_output_tokens:
                # A rate limiter charges for what a request RESERVES, not what
                # it uses. Without a cap Groq assumes the model's maximum, so
                # a 1,700-token prompt was counted as 6,066 against an 8,000
                # per minute allowance and could not fit alongside anything
                # else. Naming a realistic ceiling is the difference between
                # one request a minute and four.
                body["max_tokens"] = int(max_output_tokens)
            if fmt is not None:
                body["response_format"] = fmt
            resp = _post_with_backoff(client, url, body)
            if fmt is not None and _is_format_rejection(resp):
                # The server does not know this response_format flavour; the
                # next loop iteration asks for a looser one.
                last_rejection = resp.text[:200]
                continue
            if resp.status_code >= 400:
                raise RuntimeError(
                    f"LLM server {resp.status_code} from {url}: {resp.text[:300]}")
            data = resp.json()
            break
        else:
            raise RuntimeError(
                f"LLM server rejected every response_format variant: {last_rejection}")

    choices = data.get("choices") or []
    text = ""
    if choices:
        msg = choices[0].get("message") or {}
        text = msg.get("content") or ""
        if isinstance(text, list):  # some servers return content parts
            text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
    parsed = gemini_worker._parse_json_response_text(text)
    # Validate against the same schema Gemini enforces server-side, so a
    # local model that drops a field fails here with a readable error
    # (retried by the caller) instead of deep inside the clip pipeline.
    validated = schema.model_validate(parsed).model_dump()

    usage = data.get("usage") or {}
    cost = {
        "input_tokens": int(usage.get("prompt_tokens") or 0),
        "output_tokens": int(usage.get("completion_tokens") or 0),
        "thinking_tokens": 0,
        "input_cost": 0.0,
        "output_cost": 0.0,
        "total_cost": 0.0,
        "model": model,
        "price_estimated": False,
        "local": True,
    }
    return validated, cost
