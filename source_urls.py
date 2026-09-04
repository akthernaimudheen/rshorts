"""Validation and canonicalisation for remote video sources.

The commercial beta accepts YouTube video pages only. Keeping this parser
small and explicit prevents the remote-source feature from becoming an
arbitrary URL fetcher or an SSRF primitive.
"""

import os
import re
from urllib.parse import parse_qs, urlsplit


class SourceUrlError(ValueError):
    """The submitted source is not a supported YouTube video URL."""


_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}


def youtube_video_id(value: str) -> str:
    """Return the 11-character video id or raise ``SourceUrlError``.

    Exact host matching matters. A suffix check would accept an attacker host
    such as ``youtube.com.example.org``. User info and custom ports are also
    rejected before the URL reaches yt-dlp.
    """
    if not isinstance(value, str) or not value.strip():
        raise SourceUrlError("Paste a YouTube video link.")
    if len(value) > 2048:
        raise SourceUrlError("That YouTube link is too long.")

    try:
        parsed = urlsplit(value.strip())
        host = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port
    except ValueError as exc:
        raise SourceUrlError("That is not a valid YouTube link.") from exc

    if parsed.scheme != "https" or host not in _YOUTUBE_HOSTS:
        raise SourceUrlError("Use a full https:// YouTube video link.")
    if parsed.username or parsed.password or port not in (None, 443):
        raise SourceUrlError("That is not a valid YouTube link.")

    parts = [part for part in parsed.path.split("/") if part]
    video_id = None
    if host == "youtu.be":
        video_id = parts[0] if len(parts) == 1 else None
    elif parsed.path == "/watch":
        values = parse_qs(parsed.query).get("v", [])
        video_id = values[0] if len(values) == 1 else None
    elif len(parts) == 2 and parts[0] in {"shorts", "live", "embed"}:
        video_id = parts[1]

    if not video_id or not _VIDEO_ID.fullmatch(video_id):
        raise SourceUrlError("Use a link to one YouTube video, not a channel or playlist.")
    return video_id


def canonical_youtube_url(value: str) -> str:
    """Return one stable URL shape for storage, idempotency and yt-dlp."""
    return f"https://www.youtube.com/watch?v={youtube_video_id(value)}"


# --------------------------------------------------------------------------- #
# yt-dlp player clients
# --------------------------------------------------------------------------- #
#
# YouTube rotates which of its internal player clients will serve video bytes
# to a given IP. A refused client returns HTTP 403 on the *data* request while
# still answering the metadata request, so a stale list looks healthy in a
# metadata probe and then fails every real download. That split is exactly why
# the list is centralised instead of repeated at each call site.
#
# Verified against live YouTube on 2026-09-04: `android` served bytes;
# `android_vr`, `web_safari`, `tv`, `ios`, `mweb`, `tv_embedded` and `web`
# were all refused with 403. Ordered best-known-first, with the rest kept as
# fallbacks because the working set changes without notice.
#
# Override with YOUTUBE_PLAYER_CLIENTS (comma separated) so recovering from
# the next rotation is a config change rather than a deploy.

_DEFAULT_PLAYER_CLIENTS = ("android", "tv", "web_safari", "android_vr")


def youtube_player_clients() -> list:
    """Ordered yt-dlp player clients to try.

    Single source of truth for the worker access preflight and the download
    stage in main.py. If those two disagree a source can pass the probe and
    then fail to download, which is the worst shape of this bug: it only
    appears after the customer credits are already reserved.
    """
    raw = os.environ.get("YOUTUBE_PLAYER_CLIENTS", "").strip()
    if raw:
        chosen = [part.strip() for part in raw.split(",") if part.strip()]
        if chosen:
            return chosen
    return list(_DEFAULT_PLAYER_CLIENTS)


def youtube_player_client_arg() -> str:
    """Value for `--extractor-args youtube:player_client=...`."""
    return "youtube:player_client=" + ",".join(youtube_player_clients())
