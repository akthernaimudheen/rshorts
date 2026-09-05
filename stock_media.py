"""Licensed stock-media search, download caching, and provenance.

The adapters in this module use provider APIs only.  They deliberately return
metadata before bytes are downloaded so one shared policy can reject an asset
before it enters a render.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import html
import json
import os
import ipaddress
import re
import socket
import tempfile
import urllib.error
import urllib.parse
import urllib.request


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
    verified_standalone_rights: bool = True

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
    return (text in _PUBLIC_DOMAIN or text in _ATTRIBUTION
            or text.startswith("cc by ") or text.startswith("cc-by-"))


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
    if asset.width and asset.width < 720:
        return False
    if asset.height and asset.height < 720:
        return False
    if asset.media_type == "video" and asset.duration:
        return asset.duration >= min(max(required_seconds, 2.0), 12.0)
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


def relevance_score(asset: Asset, query: str, required_seconds: float) -> tuple:
    words = {w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) > 2}
    text = f"{asset.title} {asset.source_url}".lower()
    matches = sum(word in text for word in words)
    portrait = asset.height > asset.width > 0
    enough = asset.media_type == "image" or asset.duration >= required_seconds
    pixels = min(asset.width * asset.height, 8_000_000)
    return (asset.media_type == "video", matches, portrait, enough, pixels)


def _json(url: str, headers: dict | None = None) -> dict:
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    with urllib.request.urlopen(request, timeout=API_TIMEOUT) as response:
        raw = response.read(MAX_JSON_BYTES + 1)
    if len(raw) > MAX_JSON_BYTES:
        raise ValueError("provider response exceeded the JSON size limit")
    return json.loads(raw.decode("utf-8"))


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
        assets.append(Asset(
            provider="pexels", media_type="video",
            download_url=chosen["link"], source_url=page,
            asset_id=str(video.get("id") or ""), author=user.get("name") or "",
            license="Pexels License", attribution_url=page,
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
        assets.append(Asset(
            provider="pixabay", media_type="video",
            download_url=chosen["url"], source_url=page,
            asset_id=str(hit.get("id") or ""), author=hit.get("user") or "",
            license="Pixabay Content License", attribution_url=page,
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
    for hit in data.get("results", []):
        direct = hit.get("url") or ""
        page = hit.get("foreign_landing_url") or hit.get("detail_url") or ""
        assets.append(Asset(
            provider="openverse", media_type="image", download_url=direct,
            source_url=page, asset_id=str(hit.get("id") or ""),
            author=hit.get("creator") or "", license=hit.get("license") or "",
            attribution_url=page, width=int(hit.get("width") or 0),
            height=int(hit.get("height") or 0), title=hit.get("title") or "",
            verified_standalone_rights=bool(direct and page)))
    return assets


def _strip_html(value) -> str:
    if isinstance(value, dict):
        value = value.get("value", "")
    return html.unescape(re.sub(r"<[^>]+>", " ", str(value or ""))).strip()


def _wikimedia(query: str) -> list[Asset]:
    params = {
        "action": "query", "format": "json", "formatversion": "2",
        "generator": "search", "gsrnamespace": "6", "gsrlimit": "20",
        "gsrsearch": query, "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata", "iiurlwidth": "1920",
        "origin": "*",
    }
    data = _json("https://commons.wikimedia.org/w/api.php?"
                 + urllib.parse.urlencode(params))
    assets = []
    for page in (data.get("query") or {}).get("pages", []):
        info = (page.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata") or {}
        mime = info.get("mime") or ""
        media_type = "video" if mime.startswith("video/") else (
            "image" if mime.startswith("image/") else "")
        direct = (
            info.get("thumburl") if media_type == "image" else None
        ) or info.get("url") or ""
        source = info.get("descriptionurl") or info.get("descriptionshorturl") or ""
        assets.append(Asset(
            provider="wikimedia", media_type=media_type,
            download_url=direct, source_url=source,
            asset_id=str(page.get("pageid") or page.get("title") or ""),
            author=_strip_html(meta.get("Artist")),
            license=_strip_html(meta.get("LicenseShortName")),
            attribution_url=source, width=int(info.get("thumbwidth")
                                              or info.get("width") or 0),
            height=int(info.get("thumbheight") or info.get("height") or 0),
            title=page.get("title") or "",
            verified_standalone_rights=bool(direct and source)))
    return assets


ADAPTERS = {
    "pexels": _pexels,
    "pixabay": _pixabay,
    "openverse": _openverse,
    "wikimedia": _wikimedia,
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


def cached_for_query(cache_dir: str, provider: str, query: str):
    pointer = os.path.join(cache_dir, f"query-{_query_key(provider, query)}.json")
    data = _load_json(pointer)
    if not data:
        return None
    filename = data.get("filename", "")
    if not filename or os.path.basename(filename) != filename:
        return None
    path = os.path.join(cache_dir, filename)
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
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


def download_cached(asset: Asset, query: str, cache_dir: str):
    os.makedirs(cache_dir, mode=0o700, exist_ok=True)
    key = _asset_key(asset.provider, query, asset.asset_id)
    filename = f"{key}{_extension(asset)}"
    destination = os.path.join(cache_dir, filename)
    provenance = asset.provenance(query)
    if not os.path.isfile(destination) or os.path.getsize(destination) == 0:
        _validate_download_url(asset.download_url)
        request = urllib.request.Request(
            asset.download_url, headers={"User-Agent": USER_AGENT})
        opener = urllib.request.build_opener(_SafeRedirectHandler)
        fd, temporary = tempfile.mkstemp(prefix=".stock-", dir=cache_dir)
        total = 0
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
                    if total > MAX_ASSET_BYTES:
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
    with open(pointer, "w", encoding="utf-8") as handle:
        json.dump({"filename": filename, "provenance": provenance}, handle,
                  ensure_ascii=False, indent=2)
    return destination, provenance


def fetch(queries: list[str], required_seconds: float, cache_dir: str,
          log=print):
    """Try provider priority first, then each query in its authored order."""
    clean_queries = []
    for query in queries:
        query = " ".join(str(query or "").split())[:100]
        if query and query.lower() not in {q.lower() for q in clean_queries}:
            clean_queries.append(query)
        if len(clean_queries) == 3:
            break

    defaults = {"pexels": True, "pixabay": True,
                "openverse": False, "wikimedia": False}
    for provider, adapter in ADAPTERS.items():
        if not enabled(provider, defaults[provider]):
            continue
        for query in clean_queries:
            hit = cached_for_query(cache_dir, provider, query)
            if hit:
                return (*hit, "cache")
            try:
                candidates = [a for a in adapter(query)
                              if acceptable(a, required_seconds)]
                candidates.sort(
                    key=lambda a: relevance_score(a, query, required_seconds),
                    reverse=True)
                for asset in candidates:
                    try:
                        path, provenance = download_cached(
                            asset, query, cache_dir)
                        return path, provenance, "network"
                    except (OSError, ValueError, urllib.error.URLError) as exc:
                        log(f"   {provider} asset skipped: {type(exc).__name__}")
            except (OSError, ValueError, urllib.error.URLError,
                    urllib.error.HTTPError) as exc:
                # Includes timeout, shape drift, quota and 429 responses.
                log(f"   {provider} unavailable for '{query}': "
                    f"{type(exc).__name__}")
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
            f"   Source: {item.get('source_url') or 'Generated locally'}",
            f"   Attribution: {item.get('attribution_url') or 'Not required'}",
            "",
        ])
    with open(text_path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))
    return json_path, text_path
