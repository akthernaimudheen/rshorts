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

**Narration — still blocked.** Piper is GPL-3.0-or-later with separately
licensed voice models. So narration is *optional* here rather than load-bearing:
the countdown carries rank badges, per-item labels and captions burned from the
sources' own audio, which is a complete video without a synthetic voice. The
narration switch stays off behind the same licence gate, and the tool ships
without it.

That split is deliberate. A tool blocked on one component should lose that
component, not be withheld entirely — provided what remains is honest about
what it is.
"""

import logging

import entitlements
import product_config
import provider_config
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
    """Narration is the only licence-blocked part of this tool."""
    return product_config.licence_blocked("faceless_video")


def describe_capability() -> dict:
    return {
        "available": provider_config.feature_available("moment_selection"),
        "minSources": MIN_SOURCES,
        "maxSources": MAX_SOURCES,
        "creditsPerSource": CREDITS_PER_SOURCE,
        "acceptedSources": "YouTube video links",
        # Stated plainly so the UI does not have to guess, and so a customer
        # is not surprised by a silent countdown.
        "narration": {
            "available": narration_blocker() is None,
            "reason": "licence" if narration_blocker() else None,
            "detail": ("Synthetic narration is unavailable pending a voice "
                       "licence review. Countdowns use on-screen labels and "
                       "captions from each source instead."
                       if narration_blocker() else None),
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


def validate_request(*, urls, criterion: str) -> dict:
    """Everything rejectable before a credit is reserved."""
    if not provider_config.feature_available("moment_selection"):
        raise RankingError(
            "Ranking is unavailable right now. Please try later.")
    return {"urls": clean_sources(urls),
            "criterion": clean_criterion(criterion),
            # Recorded on the job so the worker cannot be talked into
            # narrating by a crafted params payload.
            "narration": narration_blocker() is None}


# --------------------------------------------------------------------------- #
# execution — worker only
# --------------------------------------------------------------------------- #

def run(db, job, workdir: str, *, on_stage=None, check_cancelled=None) -> list:
    """Build the countdown. Returns [{path, name, duration, meta}]."""
    stage = on_stage or (lambda s: None)
    params = job.params if isinstance(job.params, dict) else {}
    urls = params.get("urls") or []
    criterion = params.get("criterion") or "most interesting"

    # Re-validate rather than trust stored params: a job row can outlive the
    # policy that created it, and narration must not switch itself back on.
    narrate = bool(params.get("narration")) and narration_blocker() is None

    stage("validating")
    urls = clean_sources(urls)

    import ranking as legacy

    stage("probing")
    result = legacy.generate_ranking_short(
        urls, criterion, workdir,
        voice=params.get("voice") or "amy",
        music=False,
        narrate=narrate,
        log=_relay(),
        on_stage=stage,
        check_cancelled=check_cancelled)

    path = result.get("video_path")
    if not path:
        raise RankingError("The countdown could not be rendered.")

    return [{
        "path": path,
        "name": storage.safe_display_name(f"{result.get('title')}.mp4"),
        "duration": result.get("duration") or 0,
        "meta": {"title": result.get("title"), "criterion": criterion,
                 "ranking": result.get("ranking"), "sources": len(urls),
                 "narrated": narrate},
    }]


def _relay():
    def _log(message):
        log.info("ranking: %s", str(message)[:200])
    return _log


KIND = JobKind.ranking
