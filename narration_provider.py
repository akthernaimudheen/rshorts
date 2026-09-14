"""Server-only optional narration with durable usage, quotas and private cache.

Deepgram is a REST adapter. No SDK, network retries, browser keys or model
weights. Provider usage is included in the existing beta generation price.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import struct
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import wave

from sqlalchemy import case, func, select, update

from db import ProviderBudget, UsageOperation, as_aware, utcnow
import deepgram_voices
import usage_ledger as ledger


class NarrationUnavailable(Exception):
    """Only static codes, never provider response bodies or request headers."""


@dataclass(frozen=True)
class Context:
    user_id: str
    project_id: str
    session_factory: object


def _integer(name, default, maximum):
    try:
        value = int(os.environ.get(name, str(default)))
        return max(0, min(value, maximum))
    except ValueError:
        return 0  # invalid budget fails closed


def model(voice=None):
    """The provider model for this job.

    A voice arrives as a job parameter, so it arrives from a request. It is
    resolved through the server-side catalogue rather than trusted: the id is
    interpolated into a provider URL and billed per character, and an
    unrecognised one is refused instead of passed through.

    With no voice given this falls back to the operator's configured model,
    which is what every job created before voice selection existed relies on.
    """
    if voice is not None:
        resolved = deepgram_voices.model_for(voice)
        if not resolved:
            raise NarrationUnavailable("voice_not_supported")
        return resolved
    value = os.environ.get("DEEPGRAM_TTS_MODEL", "").strip() \
        or deepgram_voices.model_for(deepgram_voices.default_voice())
    if not re.fullmatch(r"aura-2-[a-z0-9-]{1,80}", value):
        raise NarrationUnavailable("model_not_supported")
    return value


def provider_required() -> bool:
    """True when VOICE_PROVIDER pins this provider.

    Then a Deepgram failure is a job failure. Quietly narrating in a local
    voice instead would mean a public beta shipping a different narrator from
    the one the creator chose, without saying so.
    """
    return os.environ.get("VOICE_PROVIDER", "auto").strip().lower() == "deepgram"


# Pace per narration delivery. Piper honoured the delivery preset and this
# provider did not, so paid narration came out at a flat 1.0 whatever the tool
# asked for - which is most of why it read as level.
#
# The range is deliberately narrow. Deepgram allows 0.7 to 1.5, but past about
# 1.15 the phrasing stops sounding urgent and starts sounding hurried, and the
# ends of sentences - where the emphasis lives - get clipped.
DELIVERY_SPEED = {
    "standard": 1.0,
    "calm": 0.95,
    "energetic": 1.08,
    # Measured, not chosen: Aries reads a fixed passage at 247 words a minute
    # on "energetic" and 208 on "calm", against the 148 of the documentary
    # reference this pace is aiming at. 0.86 lands near 193, which is as close
    # as this voice gets without the consonants starting to drag - the
    # provider floor of 0.7 only reaches 179 and sounds laboured well before
    # it. A style whose character is unhurried needs its own rate rather than
    # a per-beat multiplier on a fast one.
    "documentary": 0.86,
}


def speed(delivery: str | None = None):
    """Speaking rate, from the delivery unless an operator has pinned one.

    An explicit DEEPGRAM_TTS_SPEED still wins, because it exists to let an
    operator correct a voice that runs fast or slow without touching code.
    """
    raw = os.environ.get("DEEPGRAM_TTS_SPEED", "").strip()
    if raw:
        try:
            value = float(raw)
        except ValueError:
            raise NarrationUnavailable("invalid_speed") from None
        if not math.isfinite(value) or not 0.7 <= value <= 1.5:
            raise NarrationUnavailable("invalid_speed")
        return value
    return DELIVERY_SPEED.get(str(delivery or "standard"), 1.0)


def configured():
    if os.environ.get("VOICE_PROVIDER", "auto").lower() not in {"auto", "deepgram"}:
        return False
    if os.environ.get("DEEPGRAM_ENABLED", "true").lower() not in {"true", "1", "yes"}:
        return False
    if not os.environ.get("DEEPGRAM_API_KEY", "").strip():
        return False
    try:
        model()          # the operator default must at least resolve
        speed()
        expiry = os.environ.get("DEEPGRAM_DISABLE_AFTER", "").strip()
        if expiry and utcnow() >= as_aware(datetime.fromisoformat(expiry.replace("Z", "+00:00"))):
            return False
    except (ValueError, NarrationUnavailable):
        return False
    return _integer("DEEPGRAM_MAX_CHARS_TOTAL", 25000, 10**9) > 0


def narration_refusal(voice):
    import voice_config
    # A selected Piper fallback must still be a known catalogue voice.
    if voice not in voice_config.VOICES:
        return "Unknown fallback voice."
    return None if configured() else voice_config.voice_refusal(voice)


def _rate():
    # Optional confirmed account price. Otherwise actual monetary cost remains
    # unknown while a conservative configured bound limits dispatch spending.
    value = os.environ.get("DEEPGRAM_COST_MICROS_PER_CHAR")
    return _integer("DEEPGRAM_COST_MICROS_PER_CHAR", 0, 10000) if value else None


def _budget_rate():
    return max(1, _rate() or 0, _integer("DEEPGRAM_BUDGET_MICROS_PER_CHAR", 60, 10000))


def _lock_budget(session):
    if session.bind.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    session.execute(insert(ProviderBudget).values(provider="deepgram")
                    .on_conflict_do_nothing(index_elements=["provider"]))
    session.execute(update(ProviderBudget).where(ProviderBudget.provider == "deepgram")
                    .values(provider="deepgram"))
    return session.execute(select(ProviderBudget).where(
        ProviderBudget.provider == "deepgram").execution_options(populate_existing=True)).scalar_one()


def budget_usage(session, *, user_id=None, since=None):
    # Keep failed/uncertain requests in budget at their estimate, since the
    # provider may have spent resources even if we never received its receipt.
    quantity = case((UsageOperation.actual_usage > UsageOperation.estimated_usage,
                     UsageOperation.actual_usage), else_=UsageOperation.estimated_usage)
    cost = case((UsageOperation.provider_cost_micros > UsageOperation.estimated_cost_micros,
                 UsageOperation.provider_cost_micros), else_=UsageOperation.estimated_cost_micros)
    conditions = [UsageOperation.provider == "deepgram"]
    if user_id:
        conditions.append(UsageOperation.user_id == user_id)
    if since:
        conditions.append(UsageOperation.created_at >= since)
    row = session.execute(select(func.coalesce(func.sum(quantity), 0),
                                 func.coalesce(func.sum(cost), 0)).where(*conditions)).one()
    return int(row[0]), int(row[1])


def _reserve(context, text, cache_key, voice_model):
    characters = len(text)
    # Use a byte ceiling for conservative preflight of multibyte input too.
    estimated = max(characters, len(text.encode("utf-8")))
    quote = ledger.OperationQuote(context.user_id, context.project_id,
        f"deepgram:{context.project_id}:{cache_key}", "deepgram", voice_model,
        "tts", "characters", estimated, 0,
        estimated_cost_micros=estimated * _budget_rate())
    with context.session_factory() as session:
        state = _lock_budget(session)
        if state.blocked_until and as_aware(state.blocked_until) > utcnow():
            raise NarrationUnavailable("provider_cooldown")
        today = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        total, cost = budget_usage(session)
        daily, _ = budget_usage(session, since=today)
        personal, _ = budget_usage(session, user_id=context.user_id, since=today)
        if (total + estimated > _integer("DEEPGRAM_MAX_CHARS_TOTAL", 25000, 10**9)
                or daily + estimated > _integer("DEEPGRAM_MAX_CHARS_DAILY", 10000, 10**9)
                or personal + estimated > _integer("DEEPGRAM_MAX_CHARS_USER_DAILY", 5000, 10**9)
                or cost + quote.estimated_cost_micros > _integer("DEEPGRAM_MAX_COST_MICROS", 2000000, 10**12)):
            raise NarrationUnavailable("budget_exhausted")
        ledger.reserve_operation(session, quote)
        allowed = ledger.start_operation(session, user_id=context.user_id,
                                          operation_id=quote.operation_id)
        session.commit()
        if not allowed:
            raise NarrationUnavailable("already_dispatched")
    return quote


def cache_root():
    # Private, environment-specific storage; no cross-user text/audio sharing.
    return Path(os.environ.get("STORAGE_ROOT", "private_storage")).resolve() / "tts_cache"


def _user_cache(user_id):
    return cache_root() / hashlib.sha256(user_id.encode()).hexdigest()


def _key(text, voice_model, speaking_speed):
    payload = [text, voice_model, speaking_speed, "linear16", "wav", 24000, "mip_opt_out=true"]
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()


def _valid_wav(path):
    try:
        if not 44 < path.stat().st_size <= _integer("DEEPGRAM_MAX_AUDIO_BYTES", 12000000, 50000000):
            return False
        with wave.open(str(path), "rb") as audio:
            return (audio.getnchannels() == 1 and audio.getsampwidth() == 2
                    and audio.getframerate() == 24000 and bool(audio.readframes(1)))
    except (OSError, EOFError, wave.Error):
        return False


@contextmanager
def _cache_lock(path):
    import fcntl  # deployment/worker runs on Linux/WSL
    with path.open("a+b") as handle:
        deadline = time.monotonic() + 70
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise NarrationUnavailable("cache_busy") from None
                time.sleep(0.1)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward the Authorization header to a redirect target.
        return None



def finalize_wav_header(destination: Path | str) -> None:
    """Repair Deepgram streaming WAV headers where chunk sizes are 0x7fff0000.

    When Deepgram streams linear16/wav, it sets RIFF and data chunk sizes to
    0x7fff0024 and 0x7fff0000 because stream length is unknown at the start.
    Browsers and strict decoders reject this as a corrupt or truncated file.
    This rewrites the header in place with the true file and data sizes.
    """
    p = str(destination)
    try:
        size = os.path.getsize(p)
        if size < 44:
            return
        with open(p, "r+b") as f:
            if f.read(4) != b"RIFF":
                return
            f.seek(4)
            f.write(struct.pack("<I", size - 8))
            f.seek(12)
            while f.tell() + 8 <= min(size, 4096):
                chunk_id = f.read(4)
                if len(chunk_id) < 4:
                    break
                if chunk_id == b"data":
                    data_size = size - f.tell() - 4
                    f.write(struct.pack("<I", max(0, data_size)))
                    break
                chunk_len_bytes = f.read(4)
                if len(chunk_len_bytes) < 4:
                    break
                chunk_len = struct.unpack("<I", chunk_len_bytes)[0]
                f.seek(chunk_len, 1)
    except OSError:
        pass


def _request(text, voice_model, speaking_speed, destination):
    params = {"model": voice_model, "speed": speaking_speed, "encoding": "linear16",
              "container": "wav", "sample_rate": 24000, "mip_opt_out": "true"}
    request = urllib.request.Request(
        "https://api.deepgram.com/v1/speak?" + urllib.parse.urlencode(params),
        data=json.dumps({"text": text}).encode(), method="POST",
        headers={"Authorization": "Token " + os.environ["DEEPGRAM_API_KEY"].strip(),
                 "Content-Type": "application/json", "User-Agent": "rshorts/1.0"})
    opener = urllib.request.build_opener(_NoRedirect)
    max_bytes = _integer("DEEPGRAM_MAX_AUDIO_BYTES", 12000000, 50000000)
    timeout = max(1, _integer("DEEPGRAM_TIMEOUT_SECONDS", 30, 60))
    started = time.monotonic()
    with opener.open(request, timeout=timeout) as response, destination.open("wb") as handle:
        raw_usage = response.headers.get("dg-char-count", "")
        actual = int(raw_usage) if raw_usage.isdecimal() and len(raw_usage) <= 9 else None
        request_id = response.headers.get("dg-request-id")
        if request_id and not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,200}", request_id):
            request_id = None
        total = 0
        while True:
            data = response.read(64 * 1024)
            if not data:
                break
            total += len(data)
            if total > max_bytes or time.monotonic() - started > 60:
                raise NarrationUnavailable("audio_response_limit")
            handle.write(data)
    finalize_wav_header(destination)
    return ledger.ProviderReceipt(actual, actual * _rate() if actual is not None and _rate() is not None else None,
                                   0, provider_request_id=request_id)


def generate(text, destination, context, delivery=None, voice=None,
             pace=None):
    """One bounded paid request or a private cache hit. Static errors only.

    `delivery` selects the speaking rate and `voice` the narrator. Both reach
    the cache key through the resolved model and speed, so switching either
    cannot serve back audio recorded in the other.

    `pace` is a per-line multiplier on that rate, used by a story style to
    slow a reveal and let an opening run. It is applied here rather than by
    the caller for two reasons: it passes through the same clamp as every
    other speed, so a style asking for something the provider will not accept
    gets the nearest legal value instead of a failed render; and it reaches
    the cache key, so the same sentence at two paces is two recordings rather
    than one served at the wrong speed.
    """
    if not configured() or context is None:
        raise NarrationUnavailable("not_configured")
    if not text.strip() or len(text) > _integer("DEEPGRAM_MAX_CHARS_REQUEST", 2000, 2000):
        raise NarrationUnavailable("character_limit")
    voice_model, speaking_speed = model(voice), speed(delivery)
    if pace is not None:
        try:
            speaking_speed = float(speaking_speed) * float(pace)
        except (TypeError, ValueError):
            raise NarrationUnavailable("invalid_speed") from None
        speaking_speed = round(min(1.5, max(0.7, speaking_speed)), 3)
    key = _key(text, voice_model, speaking_speed)
    root = _user_cache(context.user_id)
    root.mkdir(parents=True, mode=0o700, exist_ok=True)
    os.chmod(root, 0o700)
    cached = root / f"{key}.wav"
    with _cache_lock(root / f"{key}.lock"):
        ttl = _integer("TTS_CACHE_TTL_HOURS", 24, 168) * 3600
        if cached.exists() and time.time() - cached.stat().st_mtime < ttl and _valid_wav(cached):
            shutil.copyfile(cached, destination)
            return {"provider": "deepgram", "model": voice_model, "cached": True}
        quote = _reserve(context, text, key, voice_model)
        fd, name = tempfile.mkstemp(prefix=".tts-", suffix=".wav", dir=root)
        os.close(fd)
        temporary = Path(name)
        try:
            receipt = _request(text, voice_model, speaking_speed, temporary)
            valid = _valid_wav(temporary)
            with context.session_factory() as session:
                ledger.record_result(session, user_id=context.user_id,
                                     operation_id=quote.operation_id, receipt=receipt)
                if not valid:
                    ledger.fail_operation(session, user_id=context.user_id,
                        operation_id=quote.operation_id, error_code="invalid_result")
                session.commit()
            if not valid:
                raise NarrationUnavailable("invalid_audio")
            os.replace(temporary, cached)
            shutil.copyfile(cached, destination)
            return {"provider": "deepgram", "model": voice_model, "cached": False}
        except Exception as exc:
            # A provider may have charged even when its response is lost.
            # Retain estimated budget usage. Never log/return the raw exception.
            with context.session_factory() as session:
                if isinstance(exc, urllib.error.HTTPError) and exc.code in {402, 403, 429}:
                    budget = _lock_budget(session)
                    retry = (exc.headers or {}).get("Retry-After", "300")
                    seconds = min(max(int(retry), 60), 86400) if str(retry).isdigit() else 300
                    budget.blocked_until = utcnow() + timedelta(seconds=seconds)
                ledger.fail_operation(session, user_id=context.user_id,
                    operation_id=quote.operation_id,
                    error_code="provider_error" if isinstance(exc, urllib.error.HTTPError) else "provider_timeout")
                session.commit()
            raise NarrationUnavailable("provider_unavailable") from None
        finally:
            temporary.unlink(missing_ok=True)


def cleanup_cache(*, user_id=None):
    """Bounded retention sweep; user deletion purges only their private cache."""
    root = _user_cache(user_id) if user_id else cache_root()
    if not root.is_dir():
        return 0
    ttl = _integer("TTS_CACHE_TTL_HOURS", 24, 168) * 3600
    removed = 0
    for count, path in enumerate(root.glob("*" if user_id else "*/*")):
        if count >= 10000:
            break
        if path.is_symlink() or path.parent.is_symlink() or not path.is_file() or path.suffix not in {".wav", ".lock"}:
            continue
        if user_id or time.time() - path.stat().st_mtime >= ttl:
            # Do not unlink lock inodes: waiting processes may still hold them.
            if path.suffix == ".wav":
                path.unlink(missing_ok=True)
                removed += 1
    return removed
