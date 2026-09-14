"""Footage selection quality: ranking, no repeats, and the provider default.

FIRST-PARTY TEST.

The licence and safety rules live in test_stock_media.py. This file is about
whether the footage that comes back is any *good* — which is a separate
question, and the one a viewer notices.
"""

import pytest

import stock_media
from stock_media import Asset, relevance_score


def _asset(**kw):
    base = dict(
        provider="pexels", media_type="video", asset_id="1",
        title="", source_url="https://example.com/a",
        attribution_url="https://example.com/a",
        download_url="https://example.com/a.mp4",
        author="A", license="Pexels License",
        license_url="https://www.pexels.com/license/",
        width=1080, height=1920, duration=30.0,
        verified_standalone_rights=True,
    )
    base.update(kw)
    return Asset(**base)


# --------------------------------------------------------------------------- #
# duration fit
# --------------------------------------------------------------------------- #

def test_a_clip_slightly_longer_than_the_beat_beats_a_very_long_one():
    """Both satisfy `duration >= required`, so the old yes/no test ranked them
    level. They are not equivalent: the segment builder trims from the start,
    so a 90s clip contributes only its opening seconds."""
    beat = 8.0
    snug = _asset(asset_id="snug", duration=18.0)
    sprawling = _asset(asset_id="sprawling", duration=300.0)
    assert relevance_score(snug, "ocean waves", beat) > \
        relevance_score(sprawling, "ocean waves", beat)


def test_a_clip_shorter_than_the_beat_ranks_worst():
    short = _asset(asset_id="short", duration=3.0)
    fine = _asset(asset_id="fine", duration=20.0)
    assert relevance_score(fine, "ocean waves", 8.0) > \
        relevance_score(short, "ocean waves", 8.0)


def test_images_are_never_penalised_for_length():
    """Stills are looped into a Ken Burns segment, so length does not apply."""
    still = _asset(media_type="image", duration=0.0)
    assert stock_media._duration_fit(still, 30.0) > 0


# --------------------------------------------------------------------------- #
# relevance
# --------------------------------------------------------------------------- #

def test_relevance_is_a_fraction_of_the_query_not_a_raw_count():
    """Counting rewarded long queries for incidental overlap: a five-word
    query matching two words scored the same as a two-word query matching
    both, even though the second is an exact hit."""
    exact = _asset(asset_id="exact", title="ocean waves")
    partial = _asset(asset_id="partial", title="ocean liner at dusk")

    exact_score = relevance_score(exact, "ocean waves", 5.0)
    partial_score = relevance_score(partial, "ocean waves crashing rocks shore", 5.0)
    assert exact_score[2] > partial_score[2]


def test_video_always_outranks_an_image():
    video = _asset(media_type="video", title="unrelated")
    image = _asset(media_type="image", title="ocean waves", duration=0.0)
    assert relevance_score(video, "ocean waves", 5.0) > \
        relevance_score(image, "ocean waves", 5.0)


def test_portrait_outranks_landscape_at_equal_relevance():
    """Landscape gets centre-cropped to 9:16 and loses the subject."""
    portrait = _asset(asset_id="p", width=1080, height=1920, title="ocean waves")
    landscape = _asset(asset_id="l", width=1920, height=1080, title="ocean waves")
    assert relevance_score(portrait, "ocean waves", 5.0) > \
        relevance_score(landscape, "ocean waves", 5.0)


def test_ranking_survives_an_asset_without_tags():
    """Not every adapter populates tags; the scorer must not require them."""
    assert relevance_score(_asset(title="ocean waves"), "ocean", 5.0)[2] > 0


def test_an_empty_query_does_not_divide_by_zero():
    assert relevance_score(_asset(title="anything"), "", 5.0)[2] == 0.0


# --------------------------------------------------------------------------- #
# no repeated footage
# --------------------------------------------------------------------------- #

def test_an_excluded_asset_is_not_returned_again(tmp_path, monkeypatch):
    """One clip appearing in two beats of the same short reads as a bug.

    It became likely rather than theoretical when the script prompt started
    asking for a broad safety-net query per beat: those are similar by design
    and return the same asset.
    """
    calls = []

    def fake_search(provider, adapter, query, cache_dir):
        calls.append(query)
        return [_asset(asset_id="repeat", title=query)]

    monkeypatch.setattr(stock_media, "_search_cached", fake_search)
    monkeypatch.setattr(stock_media, "download_cached",
                        lambda a, q, c, variant='full': (str(tmp_path / "f.mp4"),
                                         {"asset_id": a.asset_id,
                                          "provider": a.provider,
                                          "media_type": "video", "query": q}))
    monkeypatch.setenv("PEXELS_API_KEY", "x")

    first = stock_media.fetch(["ocean waves"], 5.0, str(tmp_path))
    assert first is not None
    assert first[1]["asset_id"] == "repeat"

    second = stock_media.fetch(["ocean waves"], 5.0, str(tmp_path),
                               exclude={"pexels:repeat"})
    assert second is None, "the same asset must not be reused in another beat"


def test_exclude_defaults_to_empty(tmp_path, monkeypatch):
    """Callers that do not care must keep working unchanged."""
    monkeypatch.setattr(stock_media, "_search_cached",
                        lambda *a, **k: [_asset(asset_id="only")])
    monkeypatch.setattr(stock_media, "download_cached",
                        lambda a, q, c, variant='full': (str(tmp_path / "f.mp4"),
                                         {"asset_id": a.asset_id,
                                          "provider": a.provider,
                                          "media_type": "video", "query": q}))
    monkeypatch.setenv("PEXELS_API_KEY", "x")
    assert stock_media.fetch(["x"], 1.0, str(tmp_path)) is not None


# --------------------------------------------------------------------------- #
# providers
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("provider", ["pexels", "pixabay", "openverse", "wikimedia"])
def test_every_adapter_is_on_by_default(provider, monkeypatch):
    """Openverse and Wikimedia were written, tested, and left switched off.
    Both are keyless and go through the same licence verification, so the
    alternative to enabling them is a flat gradient card."""
    monkeypatch.delenv(f"STOCK_{provider.upper()}_ENABLED", raising=False)
    assert provider in stock_media.ADAPTERS
    assert stock_media.enabled(provider, True) is True


def test_a_provider_can_still_be_turned_off(monkeypatch):
    monkeypatch.setenv("STOCK_OPENVERSE_ENABLED", "false")
    assert stock_media.enabled("openverse", True) is False
