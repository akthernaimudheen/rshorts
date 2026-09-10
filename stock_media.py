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
import tempfile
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


def relevance_score(asset: Asset, query: str, required_seconds: float) -> tuple:
    """Rank candidates for one beat. Sorted descending, so bigger is better.

    Word matches are scored as a FRACTION of the query rather than a count.
    Counting rewarded long queries for incidental overlap: "aerial view of a
    mountain lake" matching two words scored the same as "ocean waves"
    matching both of its own, even though the second is an exact hit.
    """
    words = {w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) > 2}
    haystack = " ".join(filter(None, (
        asset.title, asset.source_url, getattr(asset, "tags", "") or "")))
    text = haystack.lower()
    matched = sum(word in text for word in words)
    # Bucketed so near-identical relevance does not outweigh orientation.
    coverage = round(matched / len(words), 1) if words else 0.0
    portrait = asset.height > asset.width > 0
    pixels = min(asset.width * asset.height, 8_000_000)
    return (asset.media_type == "video", coverage, portrait,
            _duration_fit(asset, required_seconds), pixels)


def _json(url: str, headers: dict | None = None) -> dict:
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    with urllib.request.build_opener(_NoApiRedirect).open(request, timeout=API_TIMEOUT) as response:
        raw = response.read(MAX_JSON_BYTES + 1)
    if len(raw) > MAX_JSON_BYTES:
        raise ValueError("provider response exceeded the JSON size limit")
    return json.loads(raw.decode("utf-8"))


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
    assets = []
    for video in data.get("videos", []):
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


def _pixabay(query: str) -> list[Asset]:
    key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if not key:
        return []
    url = "https://pixabay.com/api/videos/?" + urllib.parse.urlencode({
        "key": key, "q": query, "per_page": 12, "safesearch": "true"})
    data = _json(url)
    assets = []
    for hit in data.get("hits", []):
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


def _thumbprint(path: str, at_seconds: float):
    """One frame reduced to 16x16 greyscale bytes, or None."""
    import subprocess
    try:
        out = subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", f"{at_seconds:.3f}", "-i", path,
             "-frames:v", "1", "-vf", "scale=16:16", "-f", "rawvideo",
             "-pix_fmt", "gray", "-"],
            capture_output=True, timeout=60).stdout
        return out if len(out) == 256 else None
    except (OSError, subprocess.SubprocessError):
        return None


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
    for fraction in FRAME_PROBE_POINTS:
        at = duration * fraction
        left, right = _thumbprint(preview_path, at), _thumbprint(full_path, at)
        if left is None or right is None:
            return False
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


def fetch(queries: list[str], required_seconds: float, cache_dir: str,
          log=print, *, exclude: set[str] | None = None, inspect=None,
          inspect_budget: int = 0, shot_index: int = 0):
    """Find one asset for a beat, most precise query first.

    ORDER MATTERS, and it used to be wrong. The loops were provider-major:
    every query was tried against Pexels before Pixabay was consulted at all.
    Combined with the broadening ladder in the script prompt, that meant the
    deliberately generic safety-net query beat an exact match sitting on the
    next provider - the pipeline would rather have "ocean waves" from the
    first provider than "diver collecting rubbish" from the second, which is
    the opposite of what the ladder is for.

    Now query-major: the precise query is tried against every provider before
    the first fallback is considered at all.

    Returns (path, provenance, source). The provenance carries `match`, one of
    MATCH_TIERS, so a caller can tell an exact hit from the safety net.

    `exclude` holds "provider:asset_id" markers already used elsewhere in the
    same video, so one clip cannot appear in two beats. It matters more since
    the ladder asks for a broad query per beat: those are similar by design
    and tend to return the same asset.

    `inspect` is an optional callback run on a DOWNLOADED candidate:
    inspect(path, provenance) -> object with .usable() and .inspected. It can
    reject a clip that matched the words but does not show the action, and the
    search moves to the next candidate. `inspect_budget` caps how many clips
    may be inspected for this beat, because inspection costs a model call
    each; past the budget candidates are accepted on ranking alone, which is
    the behaviour that existed before.

    A rejected clip is still a downloaded clip. Rejections are remembered so
    that if nothing passes, the best rejected candidate is returned rather
    than a gradient card - an imperfect clip beats a blank screen, provided
    the provenance says which it is.
    """
    used = exclude or set()
    clean_queries = []
    _unhelpful_terms = re.compile(r'\b(animation|diagram|cross-section|field lines|re-birth|rebirth|infographic|rendering|illustration)\b', re.I)
    for query in queries:
        query = _unhelpful_terms.sub('', str(query or ''))
        query = " ".join(query.split())[:100]
        if query and query.lower() not in {q.lower() for q in clean_queries}:
            clean_queries.append(query)
        if len(clean_queries) == 3:
            break

    # Openverse and Wikimedia are keyless and go through the same
    # commercially_usable() verification as the paid providers - Openverse
    # results are additionally re-verified against Commons. Archive is
    # restricted to institutional collections. They mostly contribute stills,
    # which become Ken Burns segments, and that beats a flat gradient card.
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

    # Providers rate-limited during THIS call. Held separately from the
    # on-disk cooldown so a 429 stops the later queries in this job too,
    # rather than only the next one.
    limited: set[str] = set()
    images = []
    inspected_count = 0
    # Downloaded, looked at, and found wanting. Kept because the alternative
    # to a mediocre clip is a coloured gradient, which is worse.
    rejected = []
    # The first clip ranking would have chosen - which is exactly what this
    # function returned before verification existed. Held so that a failed
    # search for a verified match can fall back to it.
    best_ranked = None

    def _finish(path, provenance, source, index):
        return path, {**provenance, "match": match_tier(index)}, source

    ordered_live = list(live)
    p_names = [p[0] for p in ordered_live]
    if "pexels" in p_names and "pixabay" in p_names and shot_index % 2 == 1:
        pix = [p for p in ordered_live if p[0] == "pixabay"]
        pex = [p for p in ordered_live if p[0] == "pexels"]
        others = [p for p in ordered_live if p[0] not in ("pexels", "pixabay")]
        ordered_live = pix + pex + others

    for index, query in enumerate(clean_queries):
        # 1. First check cache for all providers in ordered_live
        for provider, adapter in ordered_live:
            if provider in limited:
                continue
            hit = cached_for_query(cache_dir, provider, query, required_seconds)
            # Keyed on the asset's own provider rather than the loop variable:
            # Openverse relabels assets it re-verifies through Commons, so the
            # two differ and the loop variable would mis-key the marker.
            if hit and f"{hit[1].get('provider')}:{hit[1].get('asset_id')}" in used:
                hit = None            # already used in an earlier beat
            if hit:
                if hit[1].get("media_type") == "video":
                    # A cache hit is a clip nobody has looked at yet. Returning
                    # it unexamined meant verification quietly stopped
                    # happening as the stock cache filled: the first render of
                    # a topic was checked and every later one was not. Found by
                    # a sample run reporting 3 of 4 scenes verified with no
                    # obvious reason for the fourth.
                    #
                    # Re-inspecting costs nothing on the second pass because
                    # the verdict cache is content-addressed on the same file.
                    if inspect is not None and inspected_count < inspect_budget:
                        inspected_count += 1
                        verdict = inspect(hit[0], hit[1])
                        if verdict is not None and verdict.inspected:
                            if verdict.usable():
                                return _finish(hit[0],
                                               _with_verdict(hit[1], verdict),
                                               "cache", index)
                            log(f"   rejected cached '{query}': "
                                f"{scene_vision.explain(verdict)}")
                            rejected.append((hit[0], hit[1], index, verdict, None))
                            continue
                    # Reached when the budget is spent, when inspection is
                    # switched off, or when the verifier itself could not
                    # reach a verdict. In every one of those cases nobody
                    # looked at this clip, and it used to be returned with no
                    # verification field at all - which reads downstream as a
                    # finished scene, because "no reason to review" and "never
                    # checked" were the same absence.
                    return _finish(hit[0],
                                   _with_verdict(hit[1],
                                                 _unlooked(inspect, inspected_count)),
                                   "cache", index)
                images.append((None, query, hit, index))

        # 2. Gather candidates across all live providers for this query
        query_candidates = []
        for provider, adapter in ordered_live:
            if provider in limited:
                continue
            try:
                candidates = [a for a in _search_cached(provider, adapter, query, cache_dir)
                              if acceptable(a, required_seconds)
                              and f"{a.provider}:{a.asset_id}" not in used]
                for a in candidates:
                    if a.media_type == "image":
                        images.append((a, query, None, index))
                    else:
                        query_candidates.append(a)
            except (OSError, ValueError, TypeError, KeyError, urllib.error.URLError,
                    urllib.error.HTTPError) as exc:
                # Includes timeout, shape drift, quota and 429 responses.
                log(f"   {provider} unavailable for '{query}': "
                    f"{type(exc).__name__}")
                if isinstance(exc, urllib.error.HTTPError) and exc.code == 429:
                    retry = (exc.headers or {}).get("Retry-After", "300")
                    seconds = min(max(int(retry), 60), 86400) if str(retry).isdigit() else 300
                    _save_json(os.path.join(cache_dir, f"cooldown-{provider}.json"),
                               {"until": time.time() + seconds})
                    limited.add(provider)

        # 3. Sort pooled candidates by relevance_score
        query_candidates.sort(
            key=lambda a: relevance_score(a, query, required_seconds),
            reverse=True)

        # 4. Evaluate candidates for this query
        for asset in query_candidates:
            provider = asset.provider
            # Fetch the preview when inspection is going to happen
            # and the provider offers one: most candidates are
            # rejected, and paying full price for a clip before
            # looking at it is where the time went.
            want_preview = bool(
                inspect is not None and asset.preview_url
                and asset.preview_url != asset.download_url
                and inspected_count < inspect_budget)
            try:
                path, provenance = download_cached(
                    asset, query, cache_dir,
                    variant="preview" if want_preview else "full")
            except (OSError, ValueError, urllib.error.URLError) as exc:
                log(f"   {provider} asset skipped: {type(exc).__name__}")
                continue

            if best_ranked is None:
                best_ranked = (path, provenance, index, asset)

            if inspect is None:
                # Inspection switched off entirely. The clip is not
                # worse for it, but it is unconfirmed, and an install
                # running without a vision key should be able to see
                # that rather than infer it.
                return _finish(path,
                               _with_verdict(provenance,
                                             scene_vision.NOT_INSPECTED),
                               "network", index)
            if inspected_count >= inspect_budget:
                # Budget spent and nothing has passed. Taking whatever
                # candidate happens to be next is how verification made
                # videos WORSE: it rejected the well-ranked clips, ran
                # out of budget, and accepted a lower-ranked unverified
                # one - losing the production quality without gaining
                # the relevance. Fall back to what ranking chose.
                #
                # Recorded as uninspected, never as verified. Nobody
                # looked at this clip, and a scene shipped on a spent
                # budget has exactly as little evidence behind it as
                # one that was never checked at all.
                path, provenance, index, chosen = best_ranked
                path, provenance = _ship_full(
                    chosen, path, provenance, query, cache_dir, log)
                log(f"   inspection budget spent after "
                    f"{len(rejected)} rejection(s); keeping the best "
                    f"ranked clip for '{query}' unchecked")
                return _finish(
                    path,
                    # How many the verifier explicitly turned away
                    # rides along. "Nobody looked" and "six were
                    # looked at and all were wrong, so we shipped an
                    # unlooked-at seventh" are both unverified, but
                    # only one of them says the query itself is bad.
                    {**_with_verdict(provenance, scene_vision.uninspected(
                        scene_vision.BUDGET_EXHAUSTED,
                        f"{inspect_budget} candidates were inspected "
                        f"before this one")),
                     "forcedFallback": True,
                     "rejectedBefore": len(rejected)},
                    "network", index)

            inspected_count += 1
            verdict = inspect(path, provenance)
            if verdict is None:
                verdict = scene_vision.uninspected(
                    scene_vision.PROVIDER_FAILURE)
            if verdict.usable() and provenance.get("variant") == "preview":
                # Judged on the small rendition. Fetch the real one and
                # confirm the verdict still applies to it before
                # accepting: the interval is in seconds and crop safety
                # was decided on the preview's framing, so a rendition
                # with a different length or shape invalidates both.
                try:
                    full_path, full_prov = download_cached(
                        asset, query, cache_dir, variant="full")
                except (OSError, ValueError, urllib.error.URLError) as exc:
                    log(f"   {provider}: preview passed but the full "
                        f"file failed ({type(exc).__name__}); keeping "
                        f"the preview")
                    return _finish(path, _with_verdict(provenance, verdict),
                                   "network", index)
                same_length, same_shape = _renditions_agree(path, full_path)
                if not same_length or not same_shape:
                    mismatch = ("length" if not same_length else "shape")
                    log(f"   {provider}: preview and full rendition "
                        f"disagree on {mismatch}; re-checking the full file")
                    verdict = inspect(full_path, full_prov) or                         scene_vision.uninspected(
                            scene_vision.PROVIDER_FAILURE)
                    inspected_count += 1
                path, provenance = full_path, full_prov
                if not verdict.usable():
                    log(f"   rejected on the full rendition: "
                        f"{scene_vision.explain(verdict)}")
                    rejected.append((path, provenance, index, verdict, asset))
                    continue
            if not verdict.inspected:
                # No key, unreadable frames, a provider error. Fall
                # back to ranking rather than discarding a clip nobody
                # actually looked at - but say that is what happened.
                return _finish(path, _with_verdict(provenance, verdict),
                               "network", index)
            if verdict.usable():
                return _finish(path, _with_verdict(provenance, verdict),
                               "network", index)
            log(f"   rejected '{query}': {scene_vision.explain(verdict)}")
            rejected.append((path, provenance, index, verdict, asset))

    # Stills only once no provider had video for any rung. Ordered by the rung
    # they came from, so the most precise still wins.
    #
    # Stills are never inspected - the verifier judges motion over an interval
    # and there is none - so they are stamped uninspected rather than left
    # unstamped. A Ken Burns push over a photograph nobody checked is exactly
    # as unconfirmed as a clip nobody checked.
    unlooked = _unlooked(inspect, inspected_count)
    for asset, query, hit, index in sorted(images, key=lambda item: item[3]):
        if hit:
            return _finish(hit[0], _with_verdict(hit[1], unlooked),
                           "cache", index)
        try:
            path, provenance = download_cached(asset, query, cache_dir)
            return _finish(path, _with_verdict(provenance, unlooked),
                           "network", index)
        except (OSError, ValueError, urllib.error.URLError):
            log("   Still-image download unavailable; trying next licensed asset")

    # Nothing passed inspection. The best rejected candidate still beats a
    # gradient card, and the evidence rides along so a review screen can show
    # the scene as unverified rather than finished.
    if best_ranked is not None:
        # Nothing was verified. Return what ranking would have picked, so a
        # verified run is never visually worse than an unverified one. The
        # rejection evidence rides along when there is any, so a review screen
        # can still say the scene is unconfirmed.
        path, provenance, index, chosen = best_ranked
        note = next((item[3] for item in rejected if item[0] == path), None)
        path, provenance = _ship_full(chosen, path, provenance,
                                      clean_queries[0], cache_dir, log)
        log("   no candidate showed the required action; keeping the best "
            "ranked and marking the scene for review")
        # Marked, not silently kept. The clip is still the best available and
        # still beats a gradient card, but a scene nothing verified must be
        # distinguishable downstream from one that passed - otherwise an
        # unresolved scene is indistinguishable from a finished one.
        verdict = note or scene_vision.uninspected(
            scene_vision.BUDGET_EXHAUSTED,
            "no candidate was verified to show the required action")
        return _finish(path, _with_verdict(provenance, verdict),
                       "network", index)
    if rejected:
        rejected.sort(key=lambda item: (item[2], -item[3].confidence))
        path, provenance, index, verdict, chosen = rejected[0]
        if chosen is not None:
            path, provenance = _ship_full(chosen, path, provenance,
                                          clean_queries[0], cache_dir, log)
        log("   no candidate showed the required action; using the closest "
            "and marking the scene for review")
        return _finish(path, _with_verdict(provenance, verdict),
                       "network", index)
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
