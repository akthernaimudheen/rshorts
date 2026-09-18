"""Licensed stock-media search, download caching, and provenance.

The adapters in this module use provider APIs only.  They deliberately return
metadata before bytes are downloaded so one shared policy can reject an asset
before it enters a render.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
import hashlib
import html
import json
import os
import ipaddress
import re
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import scene_vision


API_TIMEOUT = int(os.environ.get("STOCK_API_TIMEOUT_SECONDS", "15"))
DOWNLOAD_TIMEOUT = int(os.environ.get("STOCK_DOWNLOAD_TIMEOUT_SECONDS", "60"))
MAX_JSON_BYTES = int(os.environ.get("STOCK_MAX_JSON_BYTES", str(2 * 1024 * 1024)))
MAX_ASSET_BYTES = int(os.environ.get("STOCK_MAX_ASSET_BYTES", str(120 * 1024 * 1024)))
USER_AGENT = os.environ.get(
    "STOCK_USER_AGENT", "rshorts/1.0 (stock-media integration)")

_PUBLIC_DOMAIN = {"cc0", "pdm", "public domain", "public-domain"}
_ATTRIBUTION = {"by", "cc by", "cc-by"}
_REJECT_LICENSE_MARKERS = (
    "unknown", "nc", "noncommercial", "non-commercial", "nd",
    "no derivatives", "all rights reserved",
)
_WATERMARK_MARKERS = ("watermark", "watermarked", "sample image", "preview only")

# Candidate States
STATE_UNSEEN = "unseen"
STATE_CANDIDATE = "candidate"
STATE_FILTERED = "filtered"
STATE_VISION_PENDING = "vision_pending"
STATE_VISION_REJECTED = "vision_rejected"
STATE_VISION_VERIFIED = "vision_verified"
STATE_SELECTED = "selected"
STATE_FALLBACK_UNVERIFIED = "fallback_unverified"
STATE_NO_MATCH = "no_match"

CANDIDATE_STATES = (
    STATE_UNSEEN, STATE_CANDIDATE, STATE_FILTERED,
    STATE_VISION_PENDING, STATE_VISION_REJECTED,
    STATE_VISION_VERIFIED, STATE_SELECTED, STATE_FALLBACK_UNVERIFIED,
    STATE_NO_MATCH
)

STYLE_REJECT_TERMS = re.compile(
    r'\b(cartoon|animation|animated|illustration|drawing|vector|infographic|motion graphic|3d render|cgi|render|blender|anime|sketch)\b',
    re.I
)


def is_animation_or_cartoon(asset: Asset) -> bool:
    """Check if asset is an animation, cartoon, vector, or 3D render from provider metadata."""
    haystack = f"{asset.title} {asset.source_url} {asset.author}".lower()
    return bool(STYLE_REJECT_TERMS.search(haystack))

_METADATA_TOKEN = re.compile(r"[a-z0-9]+")


def _metadata_fields(asset: Asset) -> list:
    """Title, source URL and each tag as separate token lists.

    Separate so a phrase can only match inside one field: tags "digital" and
    "alarm clock" are two facts about a clip, not the phrase "digital alarm clock".
    """
    fields = [asset.title, asset.source_url]
    fields.extend(str(getattr(asset, "tags", "") or "").split(","))
    return [_METADATA_TOKEN.findall(str(field or "").lower()) for field in fields]


def forbidden_term_present(asset: Asset, term: str) -> bool:
    """Whether a forbidden term appears in an asset's metadata as a whole phrase.

    Case-insensitive, on word boundaries, contiguous, inside a single field.
    "clock" does not match "digital alarm clock"; "sun" does not match "sunrise".
    """
    phrase = _METADATA_TOKEN.findall(str(term or "").lower())
    if not phrase:
        return False
    size = len(phrase)
    return any(field[index:index + size] == phrase
               for field in _metadata_fields(asset)
               for index in range(len(field) - size + 1))


def detect_semantic_contradiction(asset: Asset, query: str, must_show=None, narration: str = "") -> tuple[bool, str]:
    """Detect if an asset's metadata directly contradicts the query, narration, or MustShow requirements.

    Returns:
        (is_contradiction, reason_description)
    """
    haystack = " ".join(filter(None, (asset.title, asset.source_url, getattr(asset, "tags", "") or ""))).lower()
    asset_words = set(re.findall(r"[a-z0-9]+", haystack))

    req_parts = [query.lower(), narration.lower()]
    forbidden = []
    if must_show is not None:
        req_parts.extend([
            getattr(must_show, "subject", "").lower(),
            getattr(must_show, "action", "").lower(),
            getattr(must_show, "setting", "").lower(),
        ])
        forbidden = list(getattr(must_show, "forbidden", []) or [])
    req_text = " ".join(req_parts)
    req_words = set(re.findall(r"[a-z0-9]+", req_text))

    # 1. Check explicit forbidden terms from MustShow, as whole phrases.
    #
    # This used to reject a clip when ANY single word of a forbidden phrase
    # appeared anywhere in its metadata, and matched raw substrings besides.
    # A scene wanting an aurora with "clear sky" forbidden lost every
    # "northern lights, aurora borealis, night sky" clip to the word "sky".
    # Replayed over nine production jobs (2026-09-15) that one rule removed
    # 1,971 of 8,908 candidates before anything looked at them; whole-phrase
    # matching keeps the 71 that genuinely carry the forbidden phrase.
    for f in forbidden:
        f_clean = f.strip().lower()
        if f_clean and forbidden_term_present(asset, f_clean):
            return True, f"contains forbidden term: '{f_clean}'"

    # 2. Canonical Semantic Contradiction Pairs
    # Pair: Solid / Frozen / Ice vs Liquid / Beverage / Drink
    solid_cues = {"solid", "freeze", "freezing", "frozen", "ice", "icy", "nitrogen", "subzero", "glacier", "frost", "blizzard"}
    liquid_cues = {"liquid", "pouring", "drink", "cup", "glass", "cocktail", "beverage", "juice", "coffee", "tea", "beer", "wine", "mug", "waterfall", "splash", "fountain"}
    if (req_words & solid_cues or "liquid air" in req_text) and not (req_words & {"drink", "beverage", "cocktail"}):
        if asset_words & {"drink", "cup", "glass", "cocktail", "beverage", "juice", "coffee", "tea", "beer", "wine", "mug", "cocktails"}:
            return True, "liquid beverage contradicts solid/frozen atmospheric requirement"
        if ("pouring" in asset_words or "liquid" in asset_words) and not (asset_words & {"nitrogen", "ice", "frost", "cold", "frozen"}):
            return True, "liquid pouring contradicts solid/frozen nitrogen requirement"
        if "dripping" in asset_words and "liquid" in asset_words and not (asset_words & {"ice", "icicle", "melt", "freeze"}):
            return True, "liquid dripping contradicts solid requirement"

    # Pair: Space / Cosmic Void / Zero-Gravity vs Terrestrial Architecture / City
    space_cues = {"gravity", "void", "space", "cosmic", "orbit", "celestial", "planet", "universe"}
    is_space_theme = (
        ("without gravity" in req_text or "zero gravity" in req_text or "deep space" in req_text or "cosmic void" in req_text or "rogue planet" in req_text or "planet earth" in req_text)
        and not any(w in req_words for w in ("city", "building", "architecture", "skyline", "urban", "street", "highway"))
    )
    city_cues = {"city", "skyline", "building", "buildings", "architecture", "street", "traffic", "highway", "skyscraper", "downtown", "pedestrian", "cars", "sidewalk", "urban", "monument", "tower"}
    if is_space_theme and (asset_words & city_cues):
        return True, "terrestrial city/architecture contradicts zero-gravity space requirement"

    # Pair: Freezing / Subzero vs Warm / Tropical / Summer
    freezing_cues = {"freezing", "subzero", "polar", "blizzard", "100"}
    warm_cues = {"tropical", "beach", "summer", "sunbathing", "bikini", "palm", "resort", "sunshine", "hot"}
    if (req_words & freezing_cues or "minus 100" in req_text) and (asset_words & warm_cues):
        return True, "warm tropical imagery contradicts subzero freezing requirement"
    if ("frozen ground" in req_text or "freezing" in req_text) and ("green grass" in haystack or "grass" in asset_words):
        return True, "green grass contradicts frozen ground requirement"

    # Pair: Night / Darkness / Void vs Bright Daylight / Sunny
    dark_cues = {"nighttime", "blackout", "pitch"}
    bright_cues = {"sunny", "daylight", "sunlight", "noon"}
    if (req_words & dark_cues or "permanent night" in req_text or "pitch black" in req_text) and (asset_words & bright_cues):
        return True, "bright daylight contradicts permanent night/blackout requirement"

    # Pair: Floating / Weightless vs Grounded / Walking / Road
    if ("float" in req_text or "floating" in req_words or "weightless" in req_words) and ("walking" in asset_words or "pavement" in asset_words or "sidewalk" in asset_words):
        return True, "grounded walking contradicts floating/weightless requirement"

    # Pair: Barren / Empty Void vs Crowded / Traffic / Party
    if ("barren" in req_words or "deserted" in req_words or "empty" in req_words) and (asset_words & {"crowd", "crowded", "party", "festival", "traffic"}):
        return True, "crowded scene contradicts empty/barren requirement"

    # Pair: Office data entry vs abstract computer error
    if ("spreadsheet" in req_words or "data entry" in req_text or "entering data" in req_text) and (asset_words & {"glitch", "error", "abstract", "crash"}):
        return True, "abstract glitch/error contradicts office data entry requirement"

    return False, ""



def build_recovery_ladder(primary_query: str, must_show=None) -> list[str]:
    """Construct a bounded fallback ladder moving from:
    1. specific direct (primary query)
    2. direct action (subject + action)
    3. broader direct (action + setting)
    4. contextual (subject + setting)
    5. setting core
    """
    ladder = []
    seen = set()

    def add(q):
        clean = " ".join((q or "").split())[:100]
        if clean and clean.lower() not in seen:
            seen.add(clean.lower())
            ladder.append(clean)

    add(primary_query)
    if must_show:
        subj = (getattr(must_show, "subject", "") or "").strip()
        act = (getattr(must_show, "action", "") or "").strip()
        sett = (getattr(must_show, "setting", "") or "").strip()
        if subj and act:
            add(f"{subj} {act}")
        if act and sett:
            add(f"{act} {sett}")
        if subj and sett:
            add(f"{subj} {sett}")
        if sett:
            add(sett)
    return ladder[:5]


def _is_timeout(exc: Exception) -> bool:
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return True
    if isinstance(exc, urllib.error.URLError):
        reason = getattr(exc, "reason", None)
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return True
        if "timed out" in str(reason).lower():
            return True
    return False



def enabled(name: str, default: bool = False) -> bool:
    value = os.environ.get(f"STOCK_{name.upper()}_ENABLED")
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Asset:
    provider: str
    media_type: str
    download_url: str
    source_url: str
    asset_id: str
    author: str
    license: str
    attribution_url: str
    width: int = 0
    height: int = 0
    duration: float = 0.0
    title: str = ""
    verified_standalone_rights: bool = False
    license_url: str = ""
    # A smaller rendition of the SAME footage, used to decide relevance before
    # paying for the full-quality download. Downloads were 41-45% of render
    # time, and most of that was spent on clips that were then rejected.
    # Empty when the provider offers only one rendition, in which case the
    # full file is inspected exactly as before.
    preview_url: str = ""
    preview_width: int = 0
    preview_height: int = 0
    tags: str = ""

    def provenance(self, query: str) -> dict:
        data = {
            "provider": self.provider,
            "source_url": self.source_url,
            "asset_id": self.asset_id,
            "author": self.author,
            "license": self.license,
            "attribution_url": self.attribution_url,
            "retrieval_date": datetime.now(timezone.utc).date().isoformat(),
            "media_type": self.media_type,
            "query": query,
            "license_url": self.license_url,
            "changes": "Cropped, resized and incorporated into a narrated video; stills may be animated.",
        }
        return data


def _normalise_license(value: str) -> str:
    value = html.unescape(re.sub(r"<[^>]+>", " ", value or ""))
    return " ".join(value.lower().replace("_", " ").split())


def commercially_usable(asset: Asset) -> bool:
    """Conservative allow-list for assets that will be cropped and animated.

    CC BY-SA is commercially usable in general, but is excluded here until the
    product can fulfil share-alike obligations for each exported derivative.
    """
    if not asset.verified_standalone_rights:
        return False
    text = _normalise_license(asset.license)
    if not text or any(marker in text for marker in _REJECT_LICENSE_MARKERS):
        return False
    if "sa" in text or "share alike" in text or "sharealike" in text:
        return False
    if asset.provider == "pexels":
        return text == "pexels license"
    if asset.provider == "pixabay":
        return text == "pixabay content license"
    if asset.provider not in {"openverse", "wikimedia", "archive"}:
        return False
    link = urllib.parse.urlparse(asset.license_url)
    if link.hostname != "creativecommons.org" or link.scheme != "https":
        return False
    if text in _PUBLIC_DOMAIN:
        return link.path.rstrip("/") in {"/publicdomain/zero/1.0", "/publicdomain/mark/1.0"}
    match = re.fullmatch(r"(?:cc[ -])?by(?:[ -](1\.0|2\.0|2\.5|3\.0|4\.0))?", text)
    return bool(match and re.fullmatch(r"/licenses/by/(?:1\.0|2\.0|2\.5|3\.0|4\.0)/?", link.path)
                and (not match.group(1) or f"/{match.group(1)}" in link.path))


def has_obvious_watermark(asset: Asset) -> bool:
    haystack = f"{asset.title} {asset.source_url} {asset.download_url}".lower()
    return any(marker in haystack for marker in _WATERMARK_MARKERS)


def acceptable(asset: Asset, required_seconds: float = 0.0) -> bool:
    if asset.media_type not in {"video", "image"}:
        return False
    if not asset.asset_id or not asset.source_url or not asset.attribution_url:
        return False
    if not _https_reference(asset.download_url):
        return False
    if asset.source_url and not _https_reference(asset.source_url):
        return False
    if asset.attribution_url and not _https_reference(asset.attribution_url):
        return False
    if not commercially_usable(asset) or has_obvious_watermark(asset):
        return False
    if asset.width < 720:
        return False
    if asset.height < 720:
        return False
    if asset.provider in {"openverse", "wikimedia", "archive"} and not asset.license_url:
        return False
    if "by" in _normalise_license(asset.license) and not asset.author:
        return False
    if asset.media_type == "video":
        return asset.duration >= max(required_seconds, 2.0)
    return True


def _https_reference(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        return False
    valid = (parsed.scheme == "https" and bool(parsed.hostname)
             and parsed.username is None and parsed.password is None
             and parsed.hostname.lower() not in {"localhost", "localhost.localdomain"}
             and not parsed.hostname.lower().endswith((".local", ".internal")))
    if not valid:
        return False
    try:
        return ipaddress.ip_address(parsed.hostname).is_global
    except ValueError:
        return True


def _validate_download_url(url: str) -> None:
    """Reject local/private targets, including every HTTP redirect target."""
    if not _https_reference(url):
        raise ValueError("provider returned a non-public asset URL")
    host = urllib.parse.urlparse(url).hostname
    try:
        literal = ipaddress.ip_address(host)
        addresses = [literal]
    except ValueError:
        try:
            addresses = {
                ipaddress.ip_address(item[4][0])
                for item in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            }
        except (OSError, ValueError) as exc:
            raise ValueError("asset host could not be verified") from exc
    if not addresses or any(not address.is_global for address in addresses):
        raise ValueError("provider returned a private asset address")


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _validate_download_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _NoApiRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # API credentials must not follow a redirect to another host


def _duration_fit(asset: Asset, required_seconds: float) -> int:
    """How well a clip's length suits the beat, coarse buckets, higher better.

    Length was previously a yes/no test on `duration >= required`, which ranks
    a 90-second clip exactly level with a 9-second one for an 8-second beat.
    They are not equivalent: the segment builder trims from the start, so a
    very long clip contributes its opening seconds and nothing else, and those
    are usually the establishing frames rather than the interesting part.
    Something a little longer than the beat is the ideal.
    """
    if asset.media_type == "image":
        return 2                      # stills are looped and always fit
    if required_seconds <= 0:
        return 2
    ratio = asset.duration / required_seconds
    if ratio < 1:
        return 0                      # too short; would need looping
    if ratio <= 3:
        return 3                      # ideal: room to trim, still on-subject
    if ratio <= 8:
        return 2
    return 1                          # usable, but we see only the opening


def classify_failure(diag: dict, rejected_count: int, total_raw: int, total_unique: int, budget_exhausted: bool) -> str:
    """Categorizes unverified / fallback shots into exactly one mutually exclusive failure class:
    - PROVIDER_FAILURE: Provider timed out or returned API errors while no candidates could be retrieved.
    - QUERY_FAILURE: Queries produced 0 raw candidate results across all providers.
    - FILTER_FAILURE: Candidates were retrieved, but 100% were disqualified by cheap pre-vision filters.
    - BUDGET_EXHAUSTION: Gemini Vision reached the per-shot (5) or per-job (60) budget ceiling.
    - VISION_REJECTION: Candidate(s) reached Gemini Vision, but all were rejected as unusable/contradictory.
    - CANDIDATE_POOL_SHORTAGE: Valid candidates existed, but fewer than 8 unique viable candidates were available.
    - TRUE_STOCK_SCARCITY: No suitable footage exists across all queries, providers, and rungs.
    """
    if diag.get("provider_timeouts") and total_raw == 0:
        return "PROVIDER_FAILURE"
    if total_raw == 0:
        return "QUERY_FAILURE"
    if diag.get("cheap_filtered", 0) >= total_raw and total_unique == 0:
        return "FILTER_FAILURE"
    if budget_exhausted:
        return "BUDGET_EXHAUSTION"
    if rejected_count > 0:
        return "VISION_REJECTION"
    if total_unique < 8:
        return "CANDIDATE_POOL_SHORTAGE"
    return "TRUE_STOCK_SCARCITY"


def relevance_score(asset: Asset, query: str, required_seconds: float, evidence_type: str = "DIRECT",
                    must_show=None, narration: str = "") -> tuple:
    """Rank candidates for one beat. Sorted descending, so bigger is better.

    Priority hierarchy:
    1. Contradiction absence (evidence_tier == -100 if contradictory)
    2. Evidence tier (DIRECT: 4, CONTEXTUAL: 3, CONCEPTUAL: 2, METAPHORICAL: 1)
    3. Media type (video beats image)
    4. Semantic relevance (MustShow subject/action overlap + Query token overlap)
    5. Orientation (portrait 9:16)
    6. Duration fit
    7. Resolution (pixels)
    """
    stopwords = {"a", "an", "the", "in", "on", "at", "of", "and", "or", "with", "that", "this", "is", "are", "be", "to", "from", "by"}
    words = {w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) > 2 and w not in stopwords}
    haystack = " ".join(filter(None, (
        asset.title, asset.source_url, getattr(asset, "tags", "") or "")))
    text = haystack.lower()
    matched = sum(word in text for word in words)
    query_coverage = round(matched / len(words), 1) if words else 0.0

    must_show_coverage = 0.0
    if must_show is not None:
        ms_text = f"{getattr(must_show, 'subject', '')} {getattr(must_show, 'action', '')} {getattr(must_show, 'setting', '')}".lower()
        ms_words = {w for w in re.findall(r"[a-z0-9]+", ms_text) if len(w) > 2 and w not in stopwords}
        if ms_words:
            ms_matched = sum(w in text for w in ms_words)
            must_show_coverage = round(ms_matched / len(ms_words), 1)

    semantic_coverage = round(0.6 * must_show_coverage + 0.4 * query_coverage, 1) if must_show is not None else query_coverage

    portrait = asset.height > asset.width > 0
    pixels = min(asset.width * asset.height, 8_000_000)
    evidence_tier = {"DIRECT": 4, "CONTEXTUAL": 3, "CONCEPTUAL": 2, "METAPHORICAL": 1}.get(str(evidence_type).upper(), 0)
    is_contra, _ = detect_semantic_contradiction(asset, query, must_show=must_show, narration=narration)
    if is_contra:
        evidence_tier = -100
    return (evidence_tier, asset.media_type == "video", semantic_coverage, portrait,
            _duration_fit(asset, required_seconds), pixels)


def _json(url: str, headers: dict | None = None, retries: int = 1) -> dict:
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    last_exc = None
    for attempt in range(retries + 1):
        try:
            with urllib.request.build_opener(_NoApiRedirect).open(request, timeout=API_TIMEOUT) as response:
                raw = response.read(MAX_JSON_BYTES + 1)
            if len(raw) > MAX_JSON_BYTES:
                raise ValueError("provider response exceeded the JSON size limit")
            return json.loads(raw.decode("utf-8"))
        except Exception as exc:
            last_exc = exc
            if isinstance(exc, urllib.error.HTTPError) and exc.code == 429:
                raise
            if attempt < retries and (_is_timeout(exc) or (isinstance(exc, urllib.error.HTTPError) and exc.code in {502, 503, 504})):
                time.sleep(0.5)
                continue
            raise last_exc


# The smallest rendition still worth judging on. Below roughly 360 lines the
# model starts guessing at what it is looking at, which defeats the point of
# inspecting at all; above about 720 the file is large enough that fetching it
# speculatively is most of the cost being avoided.
PREVIEW_MIN_HEIGHT = 360
PREVIEW_MAX_HEIGHT = 720


def _smallest_usable(variants, url_key: str):
    """The cheapest rendition big enough to judge, or None.

    Deliberately not simply the smallest: a 240-line thumbnail is cheap and
    useless. Prefers the smallest whose short side clears the floor, and falls
    back to the largest available when nothing does.
    """
    scored = []
    for variant in variants:
        try:
            width = int(variant.get("width") or 0)
            height = int(variant.get("height") or 0)
        except (TypeError, ValueError):
            continue
        if not variant.get(url_key) or width <= 0 or height <= 0:
            continue
        scored.append((min(width, height), width * height, variant))
    if not scored:
        return None
    fits = [item for item in scored
            if PREVIEW_MIN_HEIGHT <= item[0] <= PREVIEW_MAX_HEIGHT]
    pool = fits or scored
    return min(pool, key=lambda item: item[1])[2]


def _pexels(query: str) -> list[Asset]:
    key = os.environ.get("PEXELS_API_KEY", "").strip()
    if not key:
        return []
    url = ("https://api.pexels.com/v1/videos/search?"
           + urllib.parse.urlencode({
               "query": query, "per_page": 12, "orientation": "portrait"}))
    data = _json(url, {"Authorization": key})
    raw_videos = data.get("videos", [])
    if not raw_videos:
        # Fallback to general search without orientation filter if no portrait footage found
        url_all = ("https://api.pexels.com/v1/videos/search?"
                   + urllib.parse.urlencode({"query": query, "per_page": 12}))
        try:
            data_all = _json(url_all, {"Authorization": key})
            raw_videos = data_all.get("videos", [])
        except Exception:
            pass

    assets = []
    for video in raw_videos:
        files = [f for f in video.get("video_files", [])
                 if f.get("link") and f.get("width") and f.get("height")]
        if not files:
            continue
        chosen = max(files, key=lambda f: (
            (f.get("height", 0) > f.get("width", 0)),
            min(f.get("width", 0) * f.get("height", 0), 8_000_000)))
        page = video.get("url") or ""
        user = video.get("user") or {}
        preview = _smallest_usable(files, "link") or chosen
        assets.append(Asset(
            provider="pexels", media_type="video",
            download_url=chosen["link"], source_url=page,
            preview_url=preview["link"],
            preview_width=int(preview.get("width") or 0),
            preview_height=int(preview.get("height") or 0),
            asset_id=str(video.get("id") or ""), author=user.get("name") or "",
            license="Pexels License", attribution_url=page,
            license_url="https://www.pexels.com/license/",
            width=int(chosen.get("width") or 0),
            height=int(chosen.get("height") or 0),
            duration=float(video.get("duration") or 0),
            title=page.rsplit("/", 1)[-1].replace("-", " "),
            verified_standalone_rights=bool(page)))
    return assets


def _pixabay(query: str, video_type: str = "film") -> list[Asset]:
    key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if not key:
        return []
    params = {"key": key, "q": query, "per_page": 12, "safesearch": "true"}
    if video_type:
        params["video_type"] = video_type
    url = "https://pixabay.com/api/videos/?" + urllib.parse.urlencode(params)
    data = _json(url)
    assets = []
    for hit in data.get("hits", []):
        if hit.get("type") == "animation" and video_type == "film":
            continue
        streams = hit.get("videos") or {}
        variants = [v for v in streams.values()
                    if v.get("url") and v.get("width") and v.get("height")]
        if not variants:
            continue
        chosen = max(variants, key=lambda v: (
            (v.get("height", 0) > v.get("width", 0)),
            min(v.get("width", 0) * v.get("height", 0), 8_000_000)))
        page = hit.get("pageURL") or ""
        preview = _smallest_usable(variants, "url") or chosen
        assets.append(Asset(
            provider="pixabay", media_type="video",
            download_url=chosen["url"], source_url=page,
            preview_url=preview["url"],
            preview_width=int(preview.get("width") or 0),
            preview_height=int(preview.get("height") or 0),
            asset_id=str(hit.get("id") or ""), author=hit.get("user") or "",
            license="Pixabay Content License", attribution_url=page,
            license_url="https://pixabay.com/service/license-summary/",
            width=int(chosen.get("width") or 0),
            height=int(chosen.get("height") or 0),
            duration=float(hit.get("duration") or 0),
            title=hit.get("tags") or "",
            verified_standalone_rights=bool(page)))
    return assets


def _openverse(query: str) -> list[Asset]:
    url = "https://api.openverse.org/v1/images/?" + urllib.parse.urlencode({
        "q": query, "page_size": 20, "license": "cc0,pdm,by"})
    data = _json(url)
    assets = []
    for hit in data.get("results", [])[:5]:
        page = hit.get("foreign_landing_url") or hit.get("detail_url") or ""
        parsed = urllib.parse.urlparse(page)
        # Index metadata is not permission evidence. Only the source for which
        # we have an official verification adapter is eligible at present.
        title = urllib.parse.unquote(parsed.path.removeprefix("/wiki/"))
        if parsed.hostname != "commons.wikimedia.org" or not title.startswith("File:"):
            continue
        for verified in _wikimedia(title, exact=True):
            if commercially_usable(verified):
                assets.append(replace(verified, provider="openverse",
                                      asset_id=str(hit.get("id") or verified.asset_id)))
    return assets


def _strip_html(value) -> str:
    if isinstance(value, dict):
        value = value.get("value", "")
    return html.unescape(re.sub(r"<[^>]+>", " ", str(value or ""))).strip()


def _wikimedia(query: str, *, exact=False) -> list[Asset]:
    params = {
        "action": "query", "format": "json", "formatversion": "2",
        "generator": "search", "gsrnamespace": "6", "gsrlimit": "20",
        "gsrsearch": query, "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata|metadata", "iiurlwidth": "1920",
        "origin": "*",
    }
    if exact:
        for key in ("generator", "gsrnamespace", "gsrlimit", "gsrsearch"):
            params.pop(key)
        params["titles"] = query
    data = _json("https://commons.wikimedia.org/w/api.php?"
                 + urllib.parse.urlencode(params))
    assets = []
    for page in (data.get("query") or {}).get("pages", []):
        info = (page.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata") or {}
        mime = info.get("mime") or ""
        media_type = "video" if mime in {"video/ogg", "video/webm", "video/mp4"} else (
            "image" if mime in {"image/jpeg", "image/png", "image/webp"} else "")
        direct = (
            info.get("thumburl") if media_type == "image" else None
        ) or info.get("url") or ""
        source = info.get("descriptionurl") or info.get("descriptionshorturl") or ""
        metadata = {item.get("name"): item.get("value") for item in info.get("metadata", [])}
        license_url = _strip_html(meta.get("LicenseUrl"))
        if license_url.startswith("http://creativecommons.org/"):
            license_url = "https://" + license_url[7:]
        assets.append(Asset(
            provider="wikimedia", media_type=media_type,
            download_url=direct, source_url=source,
            asset_id=str(page.get("pageid") or page.get("title") or ""),
            author=_strip_html(meta.get("Artist")),
            license=_strip_html(meta.get("LicenseShortName")),
            license_url=license_url,
            duration=float(info.get("duration") or metadata.get("length") or 0),
            attribution_url=source, width=int(info.get("thumbwidth")
                                              or info.get("width") or 0),
            height=int(info.get("thumbheight") or info.get("height") or 0),
            title=page.get("title") or "",
            verified_standalone_rights=bool(
                direct and source and _https_reference(license_url)
                and not _strip_html(meta.get("Restrictions")))))
    return assets


# --------------------------------------------------------------------------- #
# Internet Archive
#
# The reason this provider exists: Pexels and Pixabay are stock libraries, so
# every clip looks like stock. Film and animation footage gives a short a
# different register, and a real body of it is public domain or CC-BY - early
# Fleischer and Iwerks animation, the Prelinger collection, NASA, and the
# Blender open movies.
#
# TWO independent conditions, because either alone is worthless here.
#
# 1. The item must be in a collection with INSTITUTIONAL provenance.
# 2. It must additionally carry a CC0, PD-Mark or CC-BY licence URL.
#
# Condition 1 is the important one and was learned the hard way. Unlike Pexels
# and Pixabay, which vet uploads, and Wikimedia Commons, which actively deletes
# copyright violations, the Internet Archive reviews nothing: `licenseurl` is
# whatever the uploader typed. Probing this adapter before it shipped returned
# HD Disney cartoons tagged CC0, uploaded from personal email addresses, in the
# open `opensource_movies` collection. A licence field is not a licence.
#
# The cost of that restriction is severe and worth stating plainly: the
# trustworthy collections are almost entirely digitised standard definition.
# Sampling found 0 of 6 usable in Prelinger, FedFlix, usgovfilms and
# ComputerChronicles, and 2 of 6 in NASA. So in practice this provider
# contributes NASA footage for space, science and engineering topics, and very
# little else. It is not a source of film and cartoon b-roll; the HD film on
# the Archive is mostly mislabelled copyright.
# --------------------------------------------------------------------------- #

# Collections whose contents arrive through an institution rather than an
# anonymous upload form. `opensource_movies` is deliberately absent and must
# stay absent: it is the Archive's open upload bucket and the source of every
# mislabelled item found while testing.
_ARCHIVE_COLLECTIONS = (
    "nasa",                 # US government work
    "prelinger",            # Prelinger Archives, ephemeral film
    "FedFlix",              # US federal agencies via NTIS
    "usgovfilms",           # US government films
    "computerchronicles",   # donated to the Archive with rights
)

_ARCHIVE_SEARCH = "https://archive.org/advancedsearch.php"
_ARCHIVE_META = "https://archive.org/metadata/"
_ARCHIVE_DETAILS = "https://archive.org/details/"
_ARCHIVE_DOWNLOAD = "https://archive.org/download/"

# How many items to open metadata for. Each is a second HTTP round trip, so
# this is the cost knob. It is set higher than feels comfortable because most
# of the Archive's film catalogue is digitised standard definition - 640x360
# is typical - and falls below the 720px floor that keeps a 9:16 crop from
# being a visible upscale. The HD-remastered items are real but sparse, so a
# wider scan is what makes this provider worth calling at all.
_ARCHIVE_ITEM_LIMIT = 8


def _archive_license_name(license_url: str) -> str:
    """The short licence name a creativecommons.org URL stands for, or "".

    commercially_usable() matches short names - "cc0", "pdm", "cc by 4.0" -
    against its allow-list, and compares the URL separately as corroboration.
    Passing it the URL in both fields fails every check, silently: the asset
    looks fetched and licensed and is rejected at the last gate.
    """
    if not _https_reference(license_url):
        return ""
    link = urllib.parse.urlparse(license_url)
    if link.hostname != "creativecommons.org":
        return ""
    path = link.path.rstrip("/")
    if path == "/publicdomain/zero/1.0":
        return "cc0"
    if path == "/publicdomain/mark/1.0":
        return "pdm"
    match = re.fullmatch(r"/licenses/by/(1\.0|2\.0|2\.5|3\.0|4\.0)", path)
    return f"cc by {match.group(1)}" if match else ""


def _archive_pick_file(files: list) -> dict | None:
    """The largest usable video rendition in an item, or None.

    Chosen by pixel count rather than by format preference. An item often
    carries both a low-bitrate derivative and a larger source, and picking by
    format name reliably returned the small one - which then failed the
    resolution floor and lost an item that was perfectly usable.
    """
    best, best_pixels = None, 0
    for entry in files:
        if not isinstance(entry, dict):
            continue
        if not str(entry.get("name") or "").lower().endswith(".mp4"):
            continue
        # Dimensions are required: without them the ranker cannot tell
        # portrait from landscape and acceptable() cannot enforce a floor.
        try:
            width = int(entry.get("width") or 0)
            height = int(entry.get("height") or 0)
        except (TypeError, ValueError):
            continue
        if width <= 0 or height <= 0:
            continue
        if width * height > best_pixels:
            best, best_pixels = entry, width * height
    return best


def _archive_seconds(value) -> float:
    """The Archive writes length either as seconds or as HH:MM:SS."""
    text = str(value or "").strip()
    if not text:
        return 0.0
    if ":" in text:
        total = 0.0
        for part in text.split(":"):
            try:
                total = total * 60 + float(part)
            except ValueError:
                return 0.0
        return total
    try:
        return float(text)
    except ValueError:
        return 0.0


def _archive(query: str) -> list[Asset]:
    collections = " OR ".join(_ARCHIVE_COLLECTIONS)
    params = [
        ("q", f"({query}) AND mediatype:(movies)"
              f" AND collection:({collections})"
              f" AND licenseurl:(*creativecommons*)"),
        ("rows", "40"), ("page", "1"), ("output", "json"),
    ]
    for field in ("identifier", "title", "licenseurl", "creator", "downloads",
                  "collection"):
        params.append(("fl[]", field))
    data = _json(_ARCHIVE_SEARCH + "?" + urllib.parse.urlencode(params))

    docs = ((data.get("response") or {}).get("docs") or [])
    # Popular items are far likelier to be correctly catalogued and to have
    # complete derivatives, and the metadata call is the expensive part.
    docs.sort(key=lambda d: int(d.get("downloads") or 0), reverse=True)

    assets = []
    for doc in docs[:_ARCHIVE_ITEM_LIMIT]:
        identifier = str(doc.get("identifier") or "")
        if not identifier or "/" in identifier:
            continue
        # Re-checked here rather than trusted from the query: a change in the
        # Archive's search syntax must not silently reopen the open upload
        # bucket, and the failure would be invisible - plausible footage with
        # a licence field that means nothing.
        member = doc.get("collection")
        member = [member] if isinstance(member, str) else list(member or [])
        if not any(c in _ARCHIVE_COLLECTIONS for c in member):
            continue
        license_url = str(doc.get("licenseurl") or "")
        if license_url.startswith("http://creativecommons.org/"):
            license_url = "https://" + license_url[7:]
        license_name = _archive_license_name(license_url)
        if not license_name:
            continue
        try:
            meta = _json(_ARCHIVE_META + urllib.parse.quote(identifier))
        except (OSError, ValueError, urllib.error.URLError):
            continue
        chosen = _archive_pick_file(meta.get("files") or [])
        if not chosen:
            continue

        creator = doc.get("creator")
        if isinstance(creator, list):
            creator = ", ".join(str(c) for c in creator if c)
        title = doc.get("title")
        if isinstance(title, list):
            title = " ".join(str(t) for t in title if t)

        details = _ARCHIVE_DETAILS + urllib.parse.quote(identifier)
        assets.append(Asset(
            provider="archive", media_type="video",
            download_url=(_ARCHIVE_DOWNLOAD + urllib.parse.quote(identifier)
                          + "/" + urllib.parse.quote(str(chosen.get("name")))),
            source_url=details, attribution_url=details,
            asset_id=identifier,
            author=str(creator or "Internet Archive"),
            license=license_name, license_url=license_url,
            width=int(chosen.get("width") or 0),
            height=int(chosen.get("height") or 0),
            duration=_archive_seconds(chosen.get("length")),
            title=str(title or identifier),
            verified_standalone_rights=bool(
                _https_reference(license_url) and details)))
    return assets


ADAPTERS = {
    "pexels": _pexels,
    "pixabay": _pixabay,
    "openverse": _openverse,
    "wikimedia": _wikimedia,
    "archive": _archive,
}


def _query_key(provider: str, query: str) -> str:
    return hashlib.sha256(
        f"{provider}\0{query.strip().lower()}".encode()).hexdigest()[:24]


def _asset_key(provider: str, query: str, asset_id: str) -> str:
    return hashlib.sha256(
        f"{provider}\0{query.strip().lower()}\0{asset_id}".encode()).hexdigest()[:32]


def _load_json(path: str) -> dict | None:
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def cached_for_query(cache_dir: str, provider: str, query: str, required_seconds=0):
    pointer = os.path.join(cache_dir, f"query-{_query_key(provider, query)}.json")
    data = _load_json(pointer)
    if not data or data.get("version") != 2 or time.time() - data.get("saved_at", 0) > 86400:
        return None
    try:
        asset = Asset(**data["asset"])
        if asset.provider != provider or not acceptable(asset, required_seconds):
            return None
    except (KeyError, TypeError, ValueError):
        return None
    filename = data.get("filename", "")
    if not filename or os.path.basename(filename) != filename:
        return None
    path = os.path.join(cache_dir, filename)
    if os.path.islink(path) or not os.path.isfile(path) or not 0 < os.path.getsize(path) <= MAX_ASSET_BYTES:
        return None
    return path, data.get("provenance") or {}


def _extension(asset: Asset) -> str:
    path = urllib.parse.urlparse(asset.download_url).path.lower()
    ext = os.path.splitext(path)[1]
    if asset.media_type == "image" and ext in {".jpg", ".jpeg", ".png", ".webp"}:
        return ext
    if asset.media_type == "video" and ext in {".mp4", ".webm", ".mov", ".m4v"}:
        return ext
    return ".jpg" if asset.media_type == "image" else ".mp4"


def download_cached(asset: Asset, query: str, cache_dir: str,
                    variant: str = "full"):
    """Fetch one rendition of an asset into the cache.

    `variant` is "full" or "preview". The preview is the same footage at a
    smaller size, used to judge relevance before paying for the real file, and
    it is cached under its own name so the two never overwrite each other.
    """
    os.makedirs(cache_dir, mode=0o700, exist_ok=True)
    source_url = (asset.preview_url or asset.download_url) \
        if variant == "preview" else asset.download_url
    key = _asset_key(asset.provider, query, asset.asset_id)
    suffix = "-preview" if variant == "preview" else ""
    filename = f"{key}{suffix}{_extension(asset)}"
    destination = os.path.join(cache_dir, filename)
    if os.path.islink(destination):
        raise ValueError("invalid stock cache file")
    provenance = asset.provenance(query)
    provenance["variant"] = variant
    if not os.path.isfile(destination) or os.path.getsize(destination) == 0:
        _validate_download_url(source_url)
        request = urllib.request.Request(
            source_url, headers={"User-Agent": USER_AGENT})
        opener = urllib.request.build_opener(_SafeRedirectHandler)
        fd, temporary = tempfile.mkstemp(prefix=".stock-", dir=cache_dir)
        total = 0
        started = time.monotonic()
        try:
            with os.fdopen(fd, "wb") as handle, opener.open(
                    request, timeout=DOWNLOAD_TIMEOUT) as response:
                content_length = int(response.headers.get("Content-Length") or 0)
                if content_length > MAX_ASSET_BYTES:
                    raise ValueError("asset exceeds the download size limit")
                while True:
                    chunk = response.read(64 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_ASSET_BYTES or time.monotonic() - started > DOWNLOAD_TIMEOUT * 2:
                        raise ValueError("asset exceeds the download size limit")
                    handle.write(chunk)
            if total == 0:
                raise ValueError("provider returned an empty asset")
            os.replace(temporary, destination)
        finally:
            if os.path.exists(temporary):
                os.remove(temporary)
    pointer = os.path.join(
        cache_dir, f"query-{_query_key(asset.provider, query)}.json")
    _save_json(pointer, {"version": 2, "saved_at": time.time(), "asset": asdict(asset),
                         "filename": filename, "provenance": provenance})
    return destination, provenance


def _save_json(path, data):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".metadata-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _search_cached(provider, adapter, query, cache_dir):
    path = os.path.join(cache_dir, f"search-v2-{_query_key(provider, query)}.json")
    data = _load_json(path)
    if data and time.time() - data.get("saved_at", 0) < 86400:
        try:
            return [Asset(**item) for item in data["assets"]]
        except (KeyError, TypeError, ValueError):
            pass
    assets = adapter(query)
    # Cache empty searches too. Pixabay requires at least 24-hour API caching.
    _save_json(path, {"saved_at": time.time(), "assets": [asdict(a) for a in assets]})
    return assets


# What a returned asset actually is, relative to what the beat asked for.
# Recorded on the provenance so nothing downstream has to guess: the tiers
# read identically today, and a gradient card is indistinguishable from an
# exact match once it is a file on disk.
MATCH_EXACT = "exact"        # the precise shot the script asked for
MATCH_RELATED = "related"    # the second rung: same idea, different subject
MATCH_GENERIC = "generic"    # the safety net, deliberately broad
MATCH_TIERS = (MATCH_EXACT, MATCH_RELATED, MATCH_GENERIC)


def match_tier(query_index: int) -> str:
    """Map a position in the broadening ladder to a match tier."""
    if query_index <= 0:
        return MATCH_EXACT
    return MATCH_RELATED if query_index == 1 else MATCH_GENERIC


# How different two corresponding frames may look and still be called the same
# footage. Compared as 16x16 greyscale, so this tolerates compression, scaling
# and colour handling between renditions while a genuinely different shot -
# different subject, different framing, a different cut of the same reel -
# lands far above it. Measured on real Pexels pairs: matching renditions
# scored under 6, unrelated clips over 40.
FRAME_MATCH_TOLERANCE = 12.0
FRAME_PROBE_POINTS = (0.25, 0.5, 0.75)


def _thumbprints(path: str, times: list[float]) -> list[bytes]:
    """Frames reduced to 16x16 greyscale bytes."""
    import subprocess
    if not times:
        return []
    frame_indices = [int(t * 10) for t in times]
    select_expr = "+".join(f"eq(n\\,{n})" for n in frame_indices)
    try:
        out = subprocess.check_output(
            ["ffmpeg", "-nostdin", "-v", "error", "-i", path,
             "-vf", f"fps=10,select={select_expr},scale=16:16,format=gray",
             "-fps_mode", "passthrough", "-f", "rawvideo", "-"],
            timeout=15)
    except (OSError, subprocess.SubprocessError):
        return []
    return [out[i:i+256] for i in range(0, len(out), 256)]


def _frames_match(preview_path: str, full_path: str, duration: float) -> bool:
    """Do corresponding frames actually look like the same footage?

    Metadata is not evidence of content. Two renditions can share a duration
    and an aspect ratio and still be different cuts of the same reel, and a
    verdict earned on one would then be attached to the other - silently,
    because nothing downstream can tell.

    Sampled at three points rather than one, because a shot can open on a
    matching establishing frame and diverge afterwards. All three must agree.
    """
    if duration <= 0:
        return False
        
    times = [duration * fraction for fraction in FRAME_PROBE_POINTS]
    left_batch = _thumbprints(preview_path, times)
    right_batch = _thumbprints(full_path, times)
    
    if len(left_batch) != len(times) or len(right_batch) != len(times):
        return False
        
    for left, right in zip(left_batch, right_batch):
        difference = sum(abs(a - b) for a, b in zip(left, right)) / len(left)
        if difference > FRAME_MATCH_TOLERANCE:
            return False
            
    return True


def _renditions_agree(preview_path: str, full_path: str,
                      tolerance: float = 0.75) -> tuple:
    """Do two renditions carry the same footage on the same clock?

    Returns (durations_match, aspects_match). A verdict earned on the preview
    only transfers if both hold:

    * The source interval is expressed in SECONDS, so it maps across
      renditions only while the two have the same duration. A provider that
      serves a trimmed preview would hand back an offset that points somewhere
      else in the real file.
    * Crop safety was judged on the preview's framing. If the full rendition
      has a different aspect ratio then "the subject survives a 9:16 crop" was
      answered about a different picture.

    Both are then confirmed against actual PIXELS. Matching metadata is not
    proof of matching content: same length and same shape is exactly what a
    different cut of the same reel looks like from ffprobe.
    """
    import subprocess

    def probe(path):
        try:
            out = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=width,height:format=duration",
                 "-of", "default=nw=1:nk=1", path],
                capture_output=True, text=True, timeout=30).stdout.split()
            return (int(out[0]), int(out[1]), float(out[2]))
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            return None

    a, b = probe(preview_path), probe(full_path)
    if not a or not b:
        return (False, False)
    durations_match = abs(a[2] - b[2]) <= tolerance
    aspects_match = abs((a[0] / max(a[1], 1)) - (b[0] / max(b[1], 1))) <= 0.02
    if not (durations_match and aspects_match):
        return (durations_match, aspects_match)

    # Metadata agrees; now check the footage itself. A failure here is
    # reported as a content disagreement, which sends the clip back for
    # re-verification on the full rendition rather than trusting the preview.
    if not _frames_match(preview_path, full_path, min(a[2], b[2])):
        return (False, False)
    return (True, True)


def _ship_full(asset, path, provenance, query, cache_dir, log):
    """Make sure what ships is the export-quality rendition.

    Preview renditions exist to decide relevance cheaply; they are chosen to
    be as small as still-judgeable, which is well under the 1080x1920 export.
    Every path that returns a clip has to come through here, because the
    salvage paths - budget spent, everything rejected - hold whatever file was
    downloaded for inspection, and that is the small one.

    When the upgrade fails the clip is still used, because it is the right
    footage and a blank scene is worse. It is marked draftQuality so the
    creator is told the scene needs replacing rather than discovering it in
    the export.
    """
    if provenance.get("variant") != "preview" or asset is None:
        return path, provenance
    try:
        full_path, full_prov = download_cached(asset, query, cache_dir,
                                               variant="full")
        return full_path, full_prov
    except (OSError, ValueError, urllib.error.URLError) as exc:
        log(f"   could not upgrade '{query}' to export quality "
            f"({type(exc).__name__}); shipping the preview as a draft")
        return path, {**provenance, "draftQuality": True,
                      "needsReview": True,
                      "reviewReason": (provenance.get("reviewReason") or "")
                      + " | shipped at preview quality; replace before export"}


def _with_verdict(provenance: dict, verdict) -> dict:
    """Attach one explicit verification state to a clip's provenance.

    Every selected clip carries exactly one of verified / rejected /
    uninspected, the check that failed, and a sentence naming it. Without this
    an unverified clip is indistinguishable from a verified one the moment it
    becomes a file on disk, which is how footage nobody looked at shipped as
    though it had been checked.
    """
    explanation = scene_vision.explain(verdict)
    # A draft-quality note is set by _ship_full and must survive the stamp:
    # the two say different things, and losing the quality warning behind the
    # verification reason is how a small rendition would reach an export
    # silently.
    if provenance.get("draftQuality"):
        explanation += " | shipped at preview quality; replace before export"
    return {**provenance,
            "verification": verdict.as_evidence(),
            "verificationState": verdict.state,
            "verificationReason": verdict.reason,
            # One token, so a consumer cannot accidentally treat a forced
            # fallback as an approved pick by checking only that a clip
            # exists. state+reason are kept; this is the flat form.
            "verificationStatus": scene_vision.status(verdict),
            "needsReview": verdict.needs_review() or bool(
                provenance.get("draftQuality")),
            "reviewReason": explanation}


def _unlooked(inspect, inspected_count: int):
    """The verdict for a clip that is being returned without being looked at.

    There are two honest reasons and they are not the same: inspection was
    never switched on, or it was and this shot's allowance ran out first.
    Both are `uninspected`; the reason says which, so an operator can tell a
    configuration from a budget.
    """
    if inspect is None:
        return scene_vision.NOT_INSPECTED
    return scene_vision.uninspected(
        scene_vision.BUDGET_EXHAUSTED,
        f"{inspected_count} candidates were inspected before this one")


# One lock for every render's `used` set. A claim is a test and an add, and
# concurrent shots of one render (FACELESS_FETCH_CONCURRENCY) share a set:
# without the lock two shots both see a clip as free and both ship it.
_CLAIM_LOCK = threading.Lock()


def clip_key(provenance: dict) -> str | None:
    """`provider:asset_id` for a selected clip, or None when it has no identity."""
    asset_id = (provenance or {}).get("asset_id")
    if not asset_id:
        return None
    return f"{provenance.get('provider')}:{asset_id}"


def claim_clip(used: set[str], provenance: dict) -> bool:
    """Reserve a clip for one shot. False when another shot already holds it.

    Reserving at selection, not after the shot finishes, is the point: shots
    running in parallel rank the same pool, and a reservation made later lets
    all of them pick the top clip - the repeat is then found by the render's
    post-pass and replaced with a gradient card.
    """
    key = clip_key(provenance)
    if key is None:
        return True
    with _CLAIM_LOCK:
        if key in used:
            return False
        used.add(key)
        return True


def release_clip(used: set[str], provenance: dict) -> None:
    """Give back a claim whose clip the shot decided not to use."""
    key = clip_key(provenance)
    if key is not None:
        with _CLAIM_LOCK:
            used.discard(key)


def claims_snapshot(used: set[str]) -> list[str]:
    """A stable copy of a render's claims, safe while other shots are adding."""
    with _CLAIM_LOCK:
        return list(used)


# A frame whose 90th-percentile luma is this dark reads as a black screen on a
# phone. Calibrated on production clips (2026-09-15): a clip that shipped as a
# black shot measured 26 throughout; a starfield measured 44 and a planet limb
# 43, and both read as footage. Black itself is 16 in limited-range video.
BLANK_HIGH_LUMA = 30
BLANK_AVG_LUMA = 30
BLANK_SCAN_SECONDS = 10.0


def _frames_luma(path: str, times: list[float]) -> dict[float, tuple[float, float] | None]:
    """(mean luma, 90th-percentile luma) for each frame at the requested seconds."""
    if not times:
        return {}
        
    frame_indices = [int(t * 10) for t in times]
    select_expr = "+".join(f"eq(n\\,{n})" for n in frame_indices)
    
    try:
        out = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-i", path,
             "-vf", f"fps=10,select={select_expr},signalstats,metadata=print:file=-",
             "-fps_mode", "passthrough", "-f", "null", "-"],
            capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return {t: None for t in times}
        
    values = re.findall(r"lavfi\.signalstats\.(YAVG|YHIGH)=([0-9.]+)", out)
    
    results = {}
    v_idx = 0
    for t in times:
        if v_idx + 1 < len(values):
            yavg = float(values[v_idx][1])
            yhigh = float(values[v_idx+1][1])
            results[t] = (yavg, yhigh)
            v_idx += 2
        else:
            results[t] = None
    return results


def _blank(sample) -> bool:
    return sample is not None and sample[0] <= BLANK_AVG_LUMA and sample[1] <= BLANK_HIGH_LUMA


def visible_start(path: str, required_seconds: float) -> float | None:
    """Where a clip has something to see, for a shot of `required_seconds`.

    0.0 when its opening is visible - or cannot be measured, which keeps the
    old behaviour. A later offset when it opens on black. None when it stays
    black for the whole scanned window: shipping it is shipping a black shot.
    Only used for clips nobody inspected; the vision check sees this itself.
    """
    try:
        duration = float(subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
            capture_output=True, text=True, timeout=20).stdout.strip() or 0)
    except (OSError, subprocess.SubprocessError, ValueError):
        return 0.0
    if duration <= 0:
        return 0.0
    span = max(0.5, min(float(required_seconds or 0), duration))
    
    opening_times = [0.3, span / 2, max(0.3, span - 0.3)]
    opening_lumas = _frames_luma(path, opening_times)
    opening = [opening_lumas.get(t) for t in opening_times]
    
    if all(sample is None for sample in opening):
        return 0.0
    if sum(1 for sample in opening if _blank(sample)) < 2:
        return 0.0
        
    latest = min(duration - span, BLANK_SCAN_SECONDS)
    scan_times = []
    at = 1.0
    while at <= latest:
        scan_times.append(at)
        scan_times.append(at + span / 2)
        at += 1.0
        
    if scan_times:
        scan_lumas = _frames_luma(path, scan_times)
        at = 1.0
        while at <= latest:
            if not _blank(scan_lumas.get(at)) and not _blank(scan_lumas.get(at + span / 2)):
                return round(at, 2)
            at += 1.0
            
    return None


def fetch(queries: list[str], required_seconds: float, cache_dir: str,
          log=print, *, exclude: set[str] | None = None, inspect=None,
          inspect_budget: int = 0, shot_index: int = 0,
          evidence_types: dict | None = None, must_show=None,
          safe_fallback: bool | None = None,
          narration: str = "",
          diagnostics_out: dict | None = None):
    """Find one asset for a beat, using Phase 5.3 multi-query candidate ensemble.

    Architecture:
    1. Multi-Query Ensemble: Gathers candidates across up to 3 constrained retrieval angles
       (Query A: Direct, Query B: Subject/Context, Query C: Action/Environment).
    2. Ensembling & Deduplication: Pools candidates across queries & providers without duplication.
    3. Cheap Filtering: Filters cartoons/animations and semantic contradictions.
    4. 10-Tier Metadata Ranking: Ranks by contradiction absence, evidence tier, and MustShow semantic overlap.
    5. Two-Tier Gemini Budget: Inspects Batch 1 (top 3 finalists). If all fail, inspects Batch 2 (up to 2 candidates).
       Absolute hard cap: 5 inspections per shot.
    6. Immutable Safe Fallback: Unverified or rejected candidates NEVER ship; routes to neutral fallback card.
    """
    if safe_fallback is None:
        safe_fallback = (os.environ.get("RENDER_VISUAL_INTELLIGENCE", "false").strip().lower() in {"1", "true", "yes", "on"} or scene_vision.enabled())

    # `exclude or set()` swapped an EMPTY shared set - every render's first
    # shots - for a private one, so those shots neither saw nor made claims.
    used = exclude if exclude is not None else set()
    clean_queries = []
    seen_q = set()
    _unhelpful_terms = re.compile(
        r'\b(sudden|catastrophic|terrifying|extreme|complete|massive|timelapse|hyperlapse|slow motion|slowmo|cinematic|dramatic|realistic|breathtaking|unbelievable|shocking|animation|diagram|cross-section|field lines|re-birth|rebirth|infographic|rendering|illustration)\b',
        re.I)

    # Build ensemble queries preserving Query A (primary direct) as authoritative
    for raw_q in queries:
        q = _unhelpful_terms.sub('', str(raw_q or ''))
        q = " ".join(q.split())[:100]
        if q and q.lower() not in seen_q:
            clean_queries.append(q)
            seen_q.add(q.lower())
        if len(clean_queries) >= 3:
            break

    # If fewer than 3 queries and must_show is provided, expand Query B & C deterministically
    if len(clean_queries) < 3 and must_show is not None:
        try:
            import visual_intelligence
            expanded = visual_intelligence.generate_query_ensemble(clean_queries[0] if clean_queries else "", must_show)
            for eq in expanded:
                if eq.lower() not in seen_q and len(clean_queries) < 3:
                    clean_queries.append(eq)
                    seen_q.add(eq.lower())
        except Exception:
            pass

    diagnostics = {
        "query": clean_queries[0] if clean_queries else "",
        "queries": clean_queries,
        "recovery_queries": clean_queries[1:],
        "providers_attempted": [],
        "providers": [],
        "candidates_by_query": {q: 0 for q in clean_queries},
        "candidates_retrieved": 0,
        "unique_candidates": 0,
        "candidates_filtered": 0,
        "cheap_filtered": 0,
        "vision_inspected": 0,
        "vision_rejected": 0,
        "vision_verified": 0,
        "verified_candidates": 0,
        "provider_errors": {},
        "provider_timeouts": {},
        "timeout_count": 0,
        "candidate_pool_shortage": False,
        "failure_category": None,
        "selected": False,
        "fallback": False,
        "fallback_reason": None,
    }

    defaults = {"pexels": True, "pixabay": True,
                "openverse": True, "wikimedia": True, "archive": True}

    live = []
    for provider, adapter in ADAPTERS.items():
        if not enabled(provider, defaults[provider]):
            continue
        cooldown = _load_json(os.path.join(cache_dir, f"cooldown-{provider}.json")) or {}
        if cooldown.get("until", 0) > time.time():
            continue
        live.append((provider, adapter))

    limited: set[str] = set()
    inspected_count = 0
    images = []
    rejected = []
    best_ranked = None
    rejected_assets: set[str] = set()

    def _taken(provenance) -> bool:
        # A cheap look before downloading; the claim in _finish decides.
        key = clip_key(provenance)
        return key is not None and key in used

    def _finish(path, provenance, source, index):
        """The one exit for a selected clip. Returns None when a concurrent
        shot claimed the clip first; the caller moves on to its next candidate."""
        if not claim_clip(used, provenance):
            log(f"   {clip_key(provenance)} was just taken by another shot; trying the next candidate")
            return None
        match_level = match_tier(index)
        final_prov = {**provenance, "match": match_level}
        if "retrievalDiagnostics" not in final_prov:
            final_prov["retrievalDiagnostics"] = diagnostics
        if diagnostics_out is not None:
            diagnostics_out.clear()
            diagnostics_out.update(diagnostics)
        return path, final_prov, source

    ordered_live = list(live)
    p_names = [p[0] for p in ordered_live]
    if "pexels" in p_names and "pixabay" in p_names and shot_index % 2 == 1:
        pix = [p for p in ordered_live if p[0] == "pixabay"]
        pex = [p for p in ordered_live if p[0] == "pexels"]
        others = [p for p in ordered_live if p[0] not in ("pexels", "pixabay")]
        ordered_live = pix + pex + others

    # 1. Check cache for queries sequentially
    for index, query in enumerate(clean_queries):
        for provider, adapter in ordered_live:
            if provider in limited:
                continue
            hit = cached_for_query(cache_dir, provider, query, required_seconds)
            if hit and f"{hit[1].get('provider')}:{hit[1].get('asset_id')}" in used:
                hit = None
            if hit:
                h_prov = hit[1].get("provider")
                h_id = hit[1].get("asset_id")
                asset_key = f"{h_prov}:{h_id}"
                if asset_key in rejected_assets:
                    continue
                if hit[1].get("media_type") == "video":
                    if is_animation_or_cartoon(Asset(
                        provider=h_prov or "", media_type="video", download_url="", source_url="",
                        asset_id=h_id or "", author=hit[1].get("author") or "",
                        license=hit[1].get("license") or "", attribution_url="",
                        title=hit[1].get("query") or ""
                    )):
                        diagnostics["candidates_filtered"] += 1
                        diagnostics["cheap_filtered"] += 1
                        continue
                    if safe_fallback:
                        is_contra, _ = detect_semantic_contradiction(
                            Asset(provider=h_prov or "", media_type="video", download_url="", source_url="",
                                  asset_id=h_id or "", author=hit[1].get("author") or "",
                                  license=hit[1].get("license") or "", attribution_url="",
                                  title=hit[1].get("query") or ""),
                            query, must_show=must_show, narration=narration
                        )
                        if is_contra:
                            diagnostics["candidates_filtered"] += 1
                            diagnostics["cheap_filtered"] += 1
                            continue
                    can_inspect_cache = (
                        inspect is not None and
                        (inspect_budget is None or not isinstance(inspect_budget, int) or inspected_count < inspect_budget) and
                        (not hasattr(inspect_budget, "can_spend_vision") or inspect_budget.can_spend_vision()) and
                        inspected_count < 5
                    )
                    if can_inspect_cache:
                        inspected_count += 1
                        diagnostics["vision_inspected"] += 1
                        verdict = inspect(hit[0], hit[1])
                        if verdict is not None and verdict.inspected:
                            if verdict.usable():
                                hit[1]["candidateState"] = STATE_VISION_VERIFIED
                                hit[1]["verified"] = True
                                hit[1]["fallback"] = False
                                diagnostics["verified_candidates"] += 1
                                diagnostics["vision_verified"] += 1
                                diagnostics["selected"] = True
                                hit[1]["retrievalDiagnostics"] = diagnostics
                                selected = _finish(hit[0], _with_verdict(hit[1], verdict), "cache", index)
                                if selected:
                                    return selected
                                continue
                            log(f"   rejected cached '{query}': {scene_vision.explain(verdict)}")
                            rejected_assets.add(asset_key)
                            diagnostics["vision_rejected"] += 1
                            rejected.append((hit[0], hit[1], index, verdict, None))
                            continue
                    if not safe_fallback:
                        # Nobody looked at this clip, so at least make sure
                        # there is something to look at.
                        start = visible_start(hit[0], required_seconds)
                        if start is None:
                            log(f"   cached '{query}' clip is black throughout; trying the next candidate")
                            rejected_assets.add(asset_key)
                            continue
                        unseen = _with_verdict(hit[1], _unlooked(inspect, inspected_count))
                        if start:
                            unseen["sourceStart"] = start
                        selected = _finish(hit[0], unseen, "cache", index)
                        if selected:
                            return selected
                        continue
                images.append((None, query, hit, index))

    # 2. Gather candidates across all live providers for all ensemble queries
    global_candidates = []
    seen_asset_keys: set[str] = set()
    raw_retrieved_count = 0

    for index, query in enumerate(clean_queries):
        for provider, adapter in ordered_live:
            if provider in limited:
                continue
            if provider not in diagnostics["providers"]:
                diagnostics["providers"].append(provider)
            if provider not in diagnostics["providers_attempted"]:
                diagnostics["providers_attempted"].append(provider)
            try:
                candidates = [a for a in _search_cached(provider, adapter, query, cache_dir)
                              if acceptable(a, required_seconds)
                              and f"{a.provider}:{a.asset_id}" not in used]
                for a in candidates:
                    raw_retrieved_count += 1
                    diagnostics["candidates_by_query"][query] = diagnostics["candidates_by_query"].get(query, 0) + 1
                    asset_key = f"{a.provider}:{a.asset_id}"
                    if asset_key in seen_asset_keys:
                        continue
                    seen_asset_keys.add(asset_key)

                    if is_animation_or_cartoon(a):
                        diagnostics["candidates_filtered"] += 1
                        diagnostics["cheap_filtered"] += 1
                        log(f"   filtered style contamination '{a.title}' from {provider}")
                        continue
                    if safe_fallback:
                        is_contra, contra_reason = detect_semantic_contradiction(a, query, must_show=must_show, narration=narration)
                        if is_contra:
                            diagnostics["candidates_filtered"] += 1
                            diagnostics["cheap_filtered"] += 1
                            log(f"   filtered semantic contradiction '{a.title}' ({contra_reason}) from {provider}")
                            continue
                    if a.media_type == "image":
                        images.append((a, query, None, index))
                    else:
                        global_candidates.append((a, query, index))
                        diagnostics["candidates_retrieved"] += 1
            except (OSError, ValueError, TypeError, KeyError, urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as exc:
                if _is_timeout(exc):
                    diagnostics["timeout_count"] += 1
                    diagnostics["provider_timeouts"][provider] = "timeout"
                    diagnostics["provider_errors"][provider] = "timeout"
                    log(f"   {provider} timed out for '{query}' (API_TIMEOUT={API_TIMEOUT}s); continuing with next provider")
                else:
                    diagnostics["provider_errors"][provider] = type(exc).__name__
                    log(f"   {provider} unavailable for '{query}': {type(exc).__name__}")
                if isinstance(exc, urllib.error.HTTPError) and exc.code == 429:
                    retry = (exc.headers or {}).get("Retry-After", "300")
                    seconds = min(max(int(retry), 60), 86400) if str(retry).isdigit() else 300
                    _save_json(os.path.join(cache_dir, f"cooldown-{provider}.json"), {"until": time.time() + seconds})
                    limited.add(provider)

    diagnostics["unique_candidates"] = len(global_candidates)
    if len(global_candidates) < 8:
        diagnostics["candidate_pool_shortage"] = True

    # 3. Sort pooled candidates by explicit 10-tier relevance_score
    ev_map = evidence_types or {}
    global_candidates.sort(
        key=lambda item: relevance_score(item[0], item[1], required_seconds,
                                        evidence_type=ev_map.get(item[1], "DIRECT"),
                                        must_show=must_show,
                                        narration=narration),
        reverse=True)

    # 4. Directive 3: Two-tier Gemini inspection budget:
    # Batch 1: top 3 finalists.
    # Batch 2: up to 2 secondary finalists if all in Batch 1 fail.
    # Absolute per-shot ceiling: 5 inspections.
    batch_1 = global_candidates[:3]
    batch_2 = global_candidates[3:5]
    inspection_plan = [("Batch 1 (finalists)", batch_1)]
    if batch_2:
        inspection_plan.append(("Batch 2 (secondary finalists)", batch_2))

    shot_inspected_count = 0
    budget_exhausted = False
    
    import concurrent.futures
    concurrency = int(os.environ.get("FACELESS_CANDIDATE_VERIFY_CONCURRENCY", "3"))

    def _verify_candidate(args):
        asset, query, index, want_preview = args
        res = {"asset": asset, "query": query, "index": index}
        try:
            path, provenance = download_cached(asset, query, cache_dir, variant="preview" if want_preview else "full")
            res["path"] = path
            res["provenance"] = provenance
        except Exception as exc:
            res["error"] = exc
            return res
            
        if inspect is None:
            res["start"] = visible_start(path, required_seconds) if asset.media_type == "video" else 0.0
            return res
            
        verdict = inspect(path, provenance)
        if verdict is None:
            verdict = scene_vision.uninspected(scene_vision.PROVIDER_FAILURE)
        res["verdict"] = verdict
        
        if verdict.usable() and provenance.get("variant") == "preview":
            try:
                full_path, full_prov = download_cached(asset, query, cache_dir, variant="full")
                same_length, same_shape = _renditions_agree(path, full_path)
                res["full_path"] = full_path
                res["full_prov"] = full_prov
                if not same_length or not same_shape:
                    res["mismatch"] = ("length" if not same_length else "shape")
                    res["full_verdict"] = inspect(full_path, full_prov) or scene_vision.uninspected(scene_vision.PROVIDER_FAILURE)
            except Exception as exc:
                res["full_error"] = exc
                
        return res

    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as executor:
        for batch_name, candidate_batch in inspection_plan:
            if shot_inspected_count >= 5:
                break
            if batch_name.startswith("Batch 2") and not rejected:
                break
            if batch_name.startswith("Batch 2"):
                log(f"   {batch_name}: inspecting up to {len(candidate_batch)} additional candidates...")

            valid_jobs = []
            for asset, query, index in candidate_batch:
                if shot_inspected_count >= 5:
                    break
                asset_key = f"{asset.provider}:{asset.asset_id}"
                if asset_key in rejected_assets or asset_key in used:
                    continue
                want_preview = bool(inspect is not None and asset.preview_url and asset.preview_url != asset.download_url and shot_inspected_count < 5)
                valid_jobs.append((asset, query, index, want_preview))

            for res in executor.map(_verify_candidate, valid_jobs):
                if shot_inspected_count >= 5:
                    break
                    
                asset = res["asset"]
                query = res["query"]
                index = res["index"]
                provider = asset.provider
                asset_key = f"{asset.provider}:{asset.asset_id}"
                
                if "error" in res:
                    exc = res["error"]
                    if _is_timeout(exc):
                        diagnostics["timeout_count"] += 1
                        diagnostics["provider_timeouts"][asset.provider] = "download_timeout"
                        diagnostics["provider_errors"][asset.provider] = "download_timeout"
                    log(f"   {provider} asset skipped: {type(exc).__name__}")
                    continue

                path = res["path"]
                provenance = res["provenance"]

                if best_ranked is None and asset_key not in rejected_assets:
                    best_ranked = (path, provenance, index, asset)

                if inspect is not None and inspect_budget is not None and isinstance(inspect_budget, int) and inspected_count >= inspect_budget:
                    budget_exhausted = True
                    if not safe_fallback and best_ranked is not None:
                        path, provenance, best_index, chosen = best_ranked
                        path, provenance = _ship_full(chosen, path, provenance, clean_queries[best_index], cache_dir, log)
                        verdict = scene_vision.uninspected(scene_vision.BUDGET_EXHAUSTED)
                        log(f"   budget exhausted ({inspected_count}/{inspect_budget} checks); keeping best ranked clip unseen")
                        selected = _finish(path, _with_verdict(provenance, verdict), "network", best_index)
                        if selected:
                            return selected
                        best_ranked = None
                        continue
                    break

                if inspect is None:
                    start = res["start"]
                    if not safe_fallback:
                        if start is None:
                            log(f"   {provider} clip for '{query}' is black throughout; trying the next candidate")
                            rejected_assets.add(asset_key)
                            if best_ranked is not None and best_ranked[3] is asset:
                                best_ranked = None
                            continue
                        if start:
                            provenance["sourceStart"] = start
                        provenance["candidateState"] = STATE_UNSEEN
                        diagnostics["selected"] = True
                        provenance["retrievalDiagnostics"] = diagnostics
                        selected = _finish(path, _with_verdict(provenance, scene_vision.NOT_INSPECTED), "network", index)
                        if selected:
                            return selected
                        continue
                    log("   safe_fallback mode active but inspection is None; skipping selection of unverified candidate")
                    break

                shot_inspected_count += 1
                inspected_count += 1
                diagnostics["vision_inspected"] += 1
                verdict = res["verdict"]

                if verdict.reason == scene_vision.BUDGET_EXHAUSTED:
                    budget_exhausted = True

                if verdict.usable() and provenance.get("variant") == "preview":
                    if "full_error" in res:
                        exc = res["full_error"]
                        log(f"   {provider}: preview passed but full file failed ({type(exc).__name__}); keeping preview")
                        provenance["candidateState"] = STATE_VISION_VERIFIED
                        provenance["verified"] = True
                        provenance["fallback"] = False
                        diagnostics["verified_candidates"] += 1
                        diagnostics["vision_verified"] += 1
                        diagnostics["selected"] = True
                        provenance["retrievalDiagnostics"] = diagnostics
                        selected = _finish(path, _with_verdict(provenance, verdict), "network", index)
                        if selected:
                            return selected
                        continue

                    full_path = res["full_path"]
                    full_prov = res["full_prov"]
                    
                    if "mismatch" in res:
                        mismatch = res["mismatch"]
                        log(f"   {provider}: preview and full rendition disagree on {mismatch}; re-checking full file")
                        verdict = res["full_verdict"]
                        shot_inspected_count += 1
                        inspected_count += 1
                        diagnostics["vision_inspected"] += 1

                    path, provenance = full_path, full_prov
                    if not verdict.usable():
                        log(f"   rejected on full rendition: {scene_vision.explain(verdict)}")
                        rejected_assets.add(asset_key)
                        diagnostics["vision_rejected"] += 1
                        rejected.append((path, provenance, index, verdict, asset))
                        continue

                if not verdict.inspected:
                    if not safe_fallback:
                        path, provenance, best_index, chosen = best_ranked
                        path, provenance = _ship_full(chosen, path, provenance, clean_queries[best_index], cache_dir, log)
                        log(f"   inspection failed ({scene_vision.explain(verdict)}); keeping best ranked clip unchecked")
                        selected = _finish(path, _with_verdict(provenance, verdict), "network", best_index)
                        if selected:
                            return selected
                        best_ranked = None
                        continue
                    log(f"   inspection failed ({scene_vision.explain(verdict)}); skipping unverified candidate")
                    continue

                if verdict.usable():
                    provenance["candidateState"] = STATE_VISION_VERIFIED
                    provenance["verified"] = True
                    provenance["fallback"] = False
                    diagnostics["verified_candidates"] += 1
                    diagnostics["vision_verified"] += 1
                    diagnostics["selected"] = True
                    provenance["retrievalDiagnostics"] = diagnostics
                    selected = _finish(path, _with_verdict(provenance, verdict), "network", index)
                    if selected:
                        return selected
                    continue

                log(f"   rejected '{query}': {scene_vision.explain(verdict)}")
                rejected_assets.add(asset_key)
                diagnostics["vision_rejected"] += 1
                rejected.append((path, provenance, index, verdict, asset))

    # Stills only once no provider had video for any rung (legacy mode only)
    if not safe_fallback:
        unlooked = _unlooked(inspect, inspected_count)
        for asset, query, hit, index in sorted(images, key=lambda item: item[3]):
            asset_key = f"{asset.provider}:{asset.asset_id}" if asset else ""
            if asset_key and asset_key in rejected_assets:
                continue
            if hit:
                hit[1]["candidateState"] = STATE_FALLBACK_UNVERIFIED
                hit[1]["verified"] = False
                hit[1]["fallback"] = True
                hit[1]["fallback_reason"] = "still_image_fallback"
                diagnostics["fallback"] = True
                diagnostics["fallback_reason"] = "still_image_fallback"
                diagnostics["selected"] = True
                hit[1]["retrievalDiagnostics"] = diagnostics
                selected = _finish(hit[0], _with_verdict(hit[1], unlooked), "cache", index)
                if selected:
                    return selected
                continue
            try:
                path, provenance = download_cached(asset, query, cache_dir)
                provenance["candidateState"] = STATE_FALLBACK_UNVERIFIED
                provenance["verified"] = False
                provenance["fallback"] = True
                provenance["fallback_reason"] = "still_image_fallback"
                diagnostics["fallback"] = True
                diagnostics["fallback_reason"] = "still_image_fallback"
                diagnostics["selected"] = True
                provenance["retrievalDiagnostics"] = diagnostics
                selected = _finish(path, _with_verdict(provenance, unlooked), "network", index)
                if selected:
                    return selected
            except (OSError, ValueError, urllib.error.URLError):
                log("   Still-image download unavailable; trying next licensed asset")

    if not safe_fallback:
        if best_ranked is not None and not _taken(best_ranked[1]):
            path, provenance, index, chosen = best_ranked
            note = next((item[3] for item in rejected if item[0] == path), None)
            path, provenance = _ship_full(chosen, path, provenance, clean_queries[index], cache_dir, log)
            log("   no candidate showed the required action; keeping best ranked and marking for review")
            verdict = note or scene_vision.uninspected(
                scene_vision.BUDGET_EXHAUSTED,
                "no candidate was verified to show the required action")
            selected = _finish(path, _with_verdict(provenance, verdict), "network", index)
            if selected:
                return selected

        if rejected:
            rejected.sort(key=lambda item: (item[2], -item[3].confidence))
            for path, provenance, index, verdict, chosen in rejected:
                if _taken(provenance):
                    continue
                if chosen is not None:
                    path, provenance = _ship_full(chosen, path, provenance, clean_queries[index], cache_dir, log)
                log("   no candidate showed the required action; using closest and marking for review")
                selected = _finish(path, _with_verdict(provenance, verdict), "network", index)
                if selected:
                    return selected

    # In safe_fallback mode: classify failure category and return explicit None
    failure_cat = classify_failure(diagnostics, len(rejected), raw_retrieved_count, len(global_candidates), budget_exhausted)
    diagnostics["failure_category"] = failure_cat
    diagnostics["selected"] = False
    diagnostics["fallback"] = True
    diagnostics["fallback_reason"] = failure_cat.lower()
    if diagnostics_out is not None:
        diagnostics_out.clear()
        diagnostics_out.update(diagnostics)
    log(f"   no candidate passed verification; entering safe fallback state (failure_category: {failure_cat})")
    return None



def write_attributions(out_dir: str, entries: list[dict]) -> tuple[str, str]:
    json_path = os.path.join(out_dir, "attributions.json")
    text_path = os.path.join(out_dir, "ATTRIBUTIONS.txt")
    with open(json_path, "w", encoding="utf-8") as handle:
        json.dump(entries, handle, ensure_ascii=False, indent=2)
    lines = ["rshorts visual media credits", ""]
    for index, item in enumerate(entries, 1):
        lines.extend([
            f"{index}. Beat {item.get('beat', index)} — {item.get('provider', '')}",
            f"   Author: {item.get('author') or 'Not supplied'}",
            f"   License: {item.get('license') or 'Not supplied'}",
            f"   License URL: {item.get('license_url') or 'See source terms'}",
            f"   Changes: {item.get('changes') or 'Generated locally'}",
            f"   Source: {item.get('source_url') or 'Generated locally'}",
            f"   Attribution: {item.get('attribution_url') or 'Not required'}",
            "",
        ])
    with open(text_path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))
    return json_path, text_path
