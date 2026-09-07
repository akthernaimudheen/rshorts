"""ranking_service.py — several sources become one countdown, inside the beta.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

Tool 2 of 3. The legacy `ranking.py` had two blockers recorded against it:
arbitrary URL ingestion, and Piper narration. They resolve differently, and
that difference is the reason this tool ships where Faceless Video does not.

**URL ingestion — resolved.** Sources now go through
`source_urls.canonical_youtube_url`, the same YouTube-only validator the clip
generator uses. Exact host matching, one video per link, no channels or
playlists, no arbitrary fetch. It is not "third-party URLs" any more; it is
the ingestion path the beta already permits.

**Narration — optional private testing.** Off by default, with Amy behind the
shared voice gate. Without narration the countdown keeps source audio, rank
badges and labels. Narrated output also gains voice-timed captions. Amy's
commercial status remains unverified.

That split is deliberate. A tool blocked on one component should lose that
component, not be withheld entirely — provided what remains is honest about
what it is.
"""

import logging

import entitlements
import product_config
import provider_config
import voice_config
import job_errors
import source_urls
import storage
from db import JobKind

log = logging.getLogger("ranking")

MIN_SOURCES, MAX_SOURCES = 2, 6
MAX_CRITERION_CHARS = 120

# Each source is downloaded, transcribed and cut, so cost scales with sources
# rather than with output length.
CREDITS_PER_SOURCE = 2


class RankingError(Exception):
    """A problem with the request that the user can act on."""


# --------------------------------------------------------------------------- #
# capability
# --------------------------------------------------------------------------- #

def narration_blocker() -> dict | None:
    """Why narration cannot be SOLD. Separate from whether it can RUN."""
    return product_config.licence_blocked("faceless_video")


def narration_refusal(voice: str) -> str | None:
    """Why this narrator cannot run right now, or None."""
    return voice_config.voice_refusal(voice)


def describe_capability() -> dict:
    return {
        "available": provider_config.feature_available("moment_selection"),
        "minSources": MIN_SOURCES,
        "maxSources": MAX_SOURCES,
        "creditsPerSource": CREDITS_PER_SOURCE,
        "acceptedSources": "YouTube video links",
        # Stated plainly so the UI does not have to guess, and so a customer
        # is not surprised by a silent countdown.
        # Narration is OPTIONAL here, and off by default. A countdown reads
        # without it, using rank badges, labels and each source's own audio.
        # A requested narrator must run or fail explicitly; never silently drop it.
        "narration": {
            "optional": False,
            "defaultOn": False,
            "voices": [{"id": voice_config.default_voice(), "available": False,
                        "reason": "Narration has been switched off for Ranking Video."}],
            "defaultVoice": voice_config.default_voice(),
            "available": False,
            "commercialBlocker": (narration_blocker() or {}).get("blocker"),
        },
    }


# --------------------------------------------------------------------------- #
# input handling
# --------------------------------------------------------------------------- #

def clean_criterion(raw: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise RankingError("Say what to rank by, for example 'most surprising'.")
    criterion = " ".join(raw.split())
    if len(criterion) > MAX_CRITERION_CHARS:
        raise RankingError(
            f"Keep the criterion under {MAX_CRITERION_CHARS} characters.")
    return criterion


def clean_sources(raw_urls) -> list:
    """Validate and canonicalise every source before anything is charged.

    Canonicalising here rather than at download time means the stored job
    params hold one stable URL shape, so a duplicate submitted as youtu.be and
    as /watch?v= is recognised as the same source."""
    if not isinstance(raw_urls, (list, tuple)):
        raise RankingError("Provide a list of YouTube links.")

    cleaned, seen = [], set()
    for raw in raw_urls:
        if not str(raw or "").strip():
            continue
        try:
            canonical = source_urls.canonical_youtube_url(str(raw))
        except source_urls.SourceUrlError as exc:
            raise RankingError(str(exc)) from exc
        if canonical in seen:
            raise RankingError("That list contains the same video twice.")
        seen.add(canonical)
        cleaned.append(canonical)

    if not MIN_SOURCES <= len(cleaned) <= MAX_SOURCES:
        raise RankingError(
            f"Provide between {MIN_SOURCES} and {MAX_SOURCES} YouTube links.")
    return cleaned


def credits_for(source_count: int) -> int:
    return max(1, source_count * CREDITS_PER_SOURCE)


def validate_request(*, urls, criterion: str, narrate: bool = False,
                     voice: str | None = None) -> dict:
    """Everything rejectable before a credit is reserved.

    Narration is opt-in. Asking for a narrator that cannot run is an error
    rather than a silent downgrade: a user who ticked the box should be told
    why it did not happen, not handed a silent video."""
    if not provider_config.feature_available("moment_selection"):
        raise RankingError(
            "Ranking is unavailable right now. Please try later.")

    chosen = voice or voice_config.default_voice()
    if narrate:
        raise RankingError("Ranking videos use the original source audio. Narration is disabled.")

    return {"urls": clean_sources(urls),
            "criterion": clean_criterion(criterion),
            "narration": False,
            "voice": chosen}


# --------------------------------------------------------------------------- #
# execution — worker only
# --------------------------------------------------------------------------- #

def run(db, job, workdir: str, *, on_stage=None, check_cancelled=None) -> list:
    """Build the countdown. Returns [{path, name, duration, meta}]."""
    stage = on_stage or (lambda s: None)
    params = job.params if isinstance(job.params, dict) else {}
    urls = params.get("urls") or []
    criterion = params.get("criterion") or "most interesting"

    # Re-check stored requests against current policy. A selected narrator
    # that became unavailable must fail safely, never become a silent output.
    chosen_voice = params.get("voice") or voice_config.default_voice()
    narrate = False
    if params.get("narration"):
        raise RankingError("Narration unavailable: Ranking videos use the original source audio.")

    stage("validating")
    urls = clean_sources(urls)

    import ranking as legacy

    stage("probing")
    result = legacy.generate_ranking_short(
        urls, criterion, workdir,
        voice=chosen_voice,
        music=False,
        narrate=narrate,
        review_only=bool(params.get('review_before_render')) and not bool(params.get('review_approved')),
        reviewed=params.get('review_result') if params.get('review_approved') else None,
        log=_relay(),
        on_stage=stage,
        check_cancelled=check_cancelled)

    if result.get('review'):
        return result
    path = result.get("video_path")
    if not path:
        raise RankingError("The countdown could not be rendered.")

    return [{
        "path": path,
        "name": storage.safe_display_name(f"{result.get('title')}.mp4"),
        "duration": result.get("duration") or 0,
        "meta": {"title": result.get("title"), "criterion": criterion,
                 "ranking": result.get("ranking"), "sources": len(urls),
                 "narrated": narrate,
                 "voice": chosen_voice if narrate else None,
                 "voiceCommercialStatus": (voice_config.VOICES[chosen_voice]["commercial_status"]
                                            if narrate else None)},
    }]


def _relay():
    def _log(message):
        log.info("ranking: %s", job_errors.redact(str(message))[:200])
    return _log


KIND = JobKind.ranking
