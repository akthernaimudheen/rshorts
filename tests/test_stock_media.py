import io
import json
import os
import subprocess
import time
import urllib.error
from dataclasses import asdict, replace
from types import SimpleNamespace

import pytest

import faceless_local
import stock_media


def test_pexels_adapter_prefers_portrait(monkeypatch):
    monkeypatch.setenv("PEXELS_API_KEY", "test-only")
    monkeypatch.setattr(stock_media, "_json", lambda *_args, **_kwargs: {
        "videos": [{
            "id": 41, "url": "https://pexels.example/video/41",
            "duration": 8, "user": {"name": "A Creator"},
            "video_files": [
                {"link": "https://cdn.example/land.mp4", "width": 1920, "height": 1080},
                {"link": "https://cdn.example/portrait.mp4", "width": 1080, "height": 1920},
            ],
        }],
    })
    asset = stock_media._pexels("night traffic")[0]
    assert asset.download_url.endswith("portrait.mp4")
    assert asset.provider == "pexels" and asset.author == "A Creator"
    assert asset.license == "Pexels License"


def test_pixabay_adapter_records_provenance(monkeypatch):
    monkeypatch.setenv("PIXABAY_API_KEY", "test-only")
    monkeypatch.setattr(stock_media, "_json", lambda *_args, **_kwargs: {
        "hits": [{
            "id": 9, "pageURL": "https://pixabay.example/videos/9",
            "duration": 11, "user": "Contributor", "tags": "cloud, sky",
            "videos": {
                "large": {"url": "https://cdn.example/9.mp4",
                          "width": 1080, "height": 1920},
            },
        }],
    })
    asset = stock_media._pixabay("moving clouds")[0]
    assert asset.asset_id == "9" and asset.author == "Contributor"
    assert asset.source_url == asset.attribution_url


def test_openverse_rejects_unverified_index_metadata(monkeypatch):
    monkeypatch.setattr(stock_media, "_json", lambda *_args, **_kwargs: {
        "results": [{
            "id": "ov-1", "url": "https://cdn.example/photo.jpg",
            "foreign_landing_url": "https://museum.example/work/1",
            "creator": "Photographer", "license": "by",
            "width": 1600, "height": 2400, "title": "Forest path",
        }],
    })
    assert stock_media._openverse("forest path") == []


def test_wikimedia_adapter_reads_extmetadata(monkeypatch):
    monkeypatch.setattr(stock_media, "_json", lambda *_args, **_kwargs: {
        "query": {"pages": [{
            "pageid": 17, "title": "File:Mountain.jpg",
            "imageinfo": [{
                "mime": "image/jpeg", "thumburl": "https://upload.example/thumb.jpg",
                "thumbwidth": 1280, "thumbheight": 1920,
                "descriptionurl": "https://commons.example/File:Mountain.jpg",
                "extmetadata": {
                    "Artist": {"value": "<b>Example Author</b>"},
                    "LicenseShortName": {"value": "CC BY 4.0"},
                    "LicenseUrl": {"value": "https://creativecommons.org/licenses/by/4.0/"},
                },
            }],
        }]},
    })
    asset = stock_media._wikimedia("mountain sunrise")[0]
    assert asset.author == "Example Author" and asset.license == "CC BY 4.0"
    assert stock_media.acceptable(asset)


@pytest.mark.parametrize("licence", [
    "", "Unknown", "CC BY-NC 4.0", "CC BY-ND 4.0", "CC BY-SA 4.0",
    "All Rights Reserved",
])
def test_license_filter_rejects_unsafe_or_unfulfilled_terms(licence):
    asset = stock_media.Asset(
        provider="openverse", media_type="image",
        download_url="https://cdn.example/image.jpg",
        source_url="https://source.example/item", asset_id="1",
        author="A", license=licence,
        attribution_url="https://source.example/item",
        width=1080, height=1920)
    assert not stock_media.acceptable(asset)


def test_license_filter_rejects_unverified_standalone_rights():
    asset = stock_media.Asset(
        provider="wikimedia", media_type="image",
        download_url="https://cdn.example/image.jpg",
        source_url="", asset_id="1", author="A", license="CC0",
        attribution_url="", width=1080, height=1920,
        verified_standalone_rights=False)
    assert not stock_media.acceptable(asset)


def test_obvious_watermark_is_rejected():
    asset = stock_media.Asset(
        provider="openverse", media_type="image",
        download_url="https://cdn.example/watermarked-preview.jpg",
        source_url="https://source.example/item", asset_id="1",
        author="A", license="CC0", attribution_url="https://source.example/item",
        width=1080, height=1920)
    assert not stock_media.acceptable(asset)


@pytest.mark.parametrize("url", [
    "http://cdn.example/image.jpg",
    "https://localhost/image.jpg",
    "https://127.0.0.1/image.jpg",
    "file:///etc/passwd",
])
def test_non_public_asset_urls_are_rejected(url):
    asset = stock_media.Asset(
        provider="openverse", media_type="image", download_url=url,
        source_url="https://source.example/item", asset_id="1",
        author="A", license="CC0", attribution_url="https://source.example/item",
        width=1080, height=1920)
    assert not stock_media.acceptable(asset)


def test_cache_pointer_cannot_escape_cache_directory(tmp_path):
    query = "city traffic"
    pointer = tmp_path / f"query-{stock_media._query_key('pexels', query)}.json"
    pointer.write_text(json.dumps({
        "filename": "../outside.mp4", "provenance": {}}), encoding="utf-8")
    assert stock_media.cached_for_query(
        str(tmp_path), "pexels", query) is None


def _asset(provider="pexels", asset_id="1", media_type="video"):
    licence = {
        "pexels": "Pexels License",
        "pixabay": "Pixabay Content License",
    }.get(provider, "CC0")
    return stock_media.Asset(
        provider=provider, media_type=media_type,
        download_url="https://cdn.example/asset.mp4",
        source_url="https://source.example/asset", asset_id=asset_id,
        author="A", license=licence,
        attribution_url="https://source.example/asset",
        width=1080, height=1920, duration=9, verified_standalone_rights=True,
        license_url="https://creativecommons.org/publicdomain/zero/1.0/")


def test_cache_hit_skips_provider_call(tmp_path, monkeypatch):
    query = "city traffic"
    provenance = _asset().provenance(query)
    media = tmp_path / "cached.mp4"
    media.write_bytes(b"cached")
    pointer = tmp_path / f"query-{stock_media._query_key('pexels', query)}.json"
    pointer.write_text(json.dumps({
        "version": 2, "saved_at": time.time(), "asset": asdict(_asset()),
        "filename": media.name, "provenance": provenance}), encoding="utf-8")
    monkeypatch.setenv("STOCK_PEXELS_ENABLED", "true")
    monkeypatch.setenv("STOCK_PIXABAY_ENABLED", "false")
    monkeypatch.setattr(stock_media, "_pexels",
                        lambda _q: pytest.fail("adapter should not run"))
    monkeypatch.setitem(stock_media.ADAPTERS, "pexels", stock_media._pexels)
    result = stock_media.fetch([query], 5, str(tmp_path), log=lambda _: None)
    assert result[0] == str(media) and result[2] == "cache"


def test_failed_provider_falls_through(tmp_path, monkeypatch):
    monkeypatch.setattr(stock_media, "enabled",
                        lambda name, default=False: name in {"pexels", "pixabay"})
    calls = []
    monkeypatch.setattr(stock_media, "ADAPTERS", {
        "pexels": lambda q: (_ for _ in ()).throw(OSError("down")),
        "pixabay": lambda q: calls.append(q) or [_asset("pixabay", "2")],
    })
    monkeypatch.setattr(stock_media, "download_cached",
                        lambda asset, query, cache, variant='full': ("ok.mp4", asset.provenance(query)))
    result = stock_media.fetch(["wild ocean"], 5, str(tmp_path), log=lambda _: None)
    assert result[1]["provider"] == "pixabay" and calls == ["wild ocean"]


def test_queries_retry_in_authored_order(tmp_path, monkeypatch):
    monkeypatch.setattr(stock_media, "enabled",
                        lambda name, default=False: name == "pexels")
    calls = []
    def adapter(query):
        calls.append(query)
        return [_asset()] if query == "third query" else []
    monkeypatch.setattr(stock_media, "ADAPTERS", {"pexels": adapter})
    monkeypatch.setattr(stock_media, "download_cached",
                        lambda asset, query, cache, variant='full': ("ok.mp4", asset.provenance(query)))
    result = stock_media.fetch(
        ["first query", "second query", "third query"], 5, str(tmp_path),
        log=lambda _: None)
    assert calls == ["first query", "second query", "third query"]
    assert result[1]["query"] == "third query"


def test_image_fallback_becomes_ken_burns_video(tmp_path, monkeypatch):
    monkeypatch.setattr(faceless_local, "W", 180)
    monkeypatch.setattr(faceless_local, "H", 320)
    monkeypatch.setattr(
        faceless_local, "video_encode_args",
        lambda _: ["-c:v", "libx264", "-preset", "ultrafast"])
    image = tmp_path / "still.png"
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
        "-i", "color=c=blue:s=360x640", "-frames:v", "1", str(image),
    ], check=True)
    output = tmp_path / "ken-burns.mp4"
    faceless_local._segment(str(image), 1.2, str(output), push_in=True)
    assert output.stat().st_size > 1000
    assert faceless_local._probe_duration(str(output)) >= 1


def test_gradient_only_after_all_searches_fail(tmp_path, monkeypatch):
    beat = faceless_local._Beat(
        narration="Test", visual_query="first",
        visual_alternatives=["second", "third"])
    monkeypatch.setattr(stock_media, "fetch", lambda *args, **kwargs: None)
    monkeypatch.setattr(faceless_local, "_gradient_card",
                        lambda query, dest, seconds, idx: open(dest, "wb").write(b"card"))
    paths, credits = faceless_local.fetch_broll(
        [beat], [2], str(tmp_path), log=lambda _: None,
        return_provenance=True)
    assert os.path.basename(paths[0]) == "card_00.mp4"
    assert credits[0]["provider"] == "rshorts-generated"


def test_openverse_verifies_commons_source(monkeypatch):
    monkeypatch.setattr(stock_media, "_json", lambda *_a: {"results": [{
        "id": "ov1", "foreign_landing_url": "https://commons.wikimedia.org/wiki/File:Ocean.jpg"}]})
    calls = []
    monkeypatch.setattr(stock_media, "_wikimedia", lambda title, exact=False:
        calls.append((title, exact)) or [_asset("wikimedia", media_type="image")])
    asset = stock_media._openverse("ocean")[0]
    assert calls == [("File:Ocean.jpg", True)]
    assert asset.provider == "openverse" and asset.asset_id == "ov1"
    assert stock_media.acceptable(asset)


def test_empty_search_is_cached_for_24_hours(tmp_path):
    calls = []
    adapter = lambda query: calls.append(query) or []
    for _ in range(2):
        assert stock_media._search_cached("pixabay", adapter, "ocean", str(tmp_path)) == []
    assert calls == ["ocean"]


def test_video_is_preferred_over_earlier_image(tmp_path, monkeypatch):
    monkeypatch.setattr(stock_media, "enabled", lambda *_a: True)
    monkeypatch.setattr(stock_media, "ADAPTERS", {
        "openverse": lambda q: [_asset("openverse", media_type="image")],
        "wikimedia": lambda q: [_asset("wikimedia")],
    })
    monkeypatch.setattr(stock_media, "download_cached", lambda a, q, c, variant='full': ("ok", a.provenance(q)))
    result = stock_media.fetch(["ocean"], 5, str(tmp_path))
    assert result[1]["provider"] == "wikimedia"


@pytest.mark.parametrize("overrides", [{"width": 0}, {"height": 0}, {"duration": 0},
                                     {"duration": 3}, {"verified_standalone_rights": False}])
def test_unknown_or_inadequate_media_is_rejected(overrides):
    assert not stock_media.acceptable(replace(_asset(), **overrides), 5)


def test_cache_revalidates_duration(tmp_path):
    query = "ocean"
    (tmp_path / "cached.mp4").write_bytes(b"cached")
    pointer = tmp_path / f"query-{stock_media._query_key('pexels', query)}.json"
    pointer.write_text(json.dumps({"version": 2, "saved_at": time.time(),
        "asset": asdict(_asset()), "filename": "cached.mp4", "provenance": _asset().provenance(query)}))
    assert stock_media.cached_for_query(str(tmp_path), "pexels", query, 5)
    assert not stock_media.cached_for_query(str(tmp_path), "pexels", query, 12)


def test_rate_limit_cooldown_stops_queries_and_later_beats(tmp_path, monkeypatch):
    monkeypatch.setattr(stock_media, "enabled", lambda *_a: True)
    calls = []
    def limited(query):
        calls.append(query)
        raise urllib.error.HTTPError("https://api.example", 429, "quota", {"Retry-After": "600"}, None)
    monkeypatch.setattr(stock_media, "ADAPTERS", {"pexels": limited})
    for _ in range(2):
        assert stock_media.fetch(["one", "two", "three"], 5, str(tmp_path), log=lambda _: None) is None
    assert calls == ["one"]
