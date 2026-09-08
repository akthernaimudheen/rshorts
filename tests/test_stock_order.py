"""Search order and match honesty.

FIRST-PARTY TEST.

Two things this pins, both from the faceless-storytelling audit:

  1. The precise query must be tried against EVERY provider before the first
     fallback is considered. The loops used to be provider-major, so the
     deliberately generic safety-net rung beat an exact match sitting on the
     next provider — the opposite of what a broadening ladder is for.

  2. A returned asset must say which rung it came from. An exact hit and a
     generic safety net are the same shape once they are a file on disk, so
     without this nothing downstream can tell a finished scene from a
     placeholder.
"""

import pytest

import stock_media
from stock_media import Asset


def _asset(provider, asset_id, title=""):
    return Asset(
        provider=provider, media_type="video", asset_id=asset_id,
        title=title or asset_id,
        source_url="https://example.com/a", attribution_url="https://example.com/a",
        download_url="https://example.com/a.mp4",
        author="A", license="Pexels License",
        license_url="https://www.pexels.com/license/",
        width=1080, height=1920, duration=30.0,
        verified_standalone_rights=True)


@pytest.fixture()
def library(tmp_path, monkeypatch):
    """A fake multi-provider library keyed by (provider, query)."""
    shelf = {}
    order = []

    def fake_search(provider, adapter, query, cache_dir):
        order.append((provider, query))
        return shelf.get((provider, query), [])

    monkeypatch.setattr(stock_media, "_search_cached", fake_search)
    monkeypatch.setattr(stock_media, "cached_for_query", lambda *a, **k: None)
    monkeypatch.setattr(stock_media, "download_cached",
                        lambda a, q, c, variant='full': (str(tmp_path / f"{a.asset_id}.mp4"),
                                         {"asset_id": a.asset_id,
                                          "provider": a.provider,
                                          "media_type": a.media_type,
                                          "query": q}))
    monkeypatch.setattr(stock_media, "acceptable", lambda a, s=0.0: True)
    for key in ("PEXELS_API_KEY", "PIXABAY_API_KEY"):
        monkeypatch.setenv(key, "x")
    return {"shelf": shelf, "order": order, "dir": str(tmp_path)}


LADDER = ["diver collecting rubbish", "plastic in the sea", "ocean waves"]


# --------------------------------------------------------------------------- #
# order
# --------------------------------------------------------------------------- #

def test_an_exact_match_on_a_later_provider_beats_a_generic_one_on_the_first(library):
    """The bug this change exists to fix.

    Pexels has only the generic safety net; Pixabay has the precise shot.
    Provider-major order returned the safety net and never asked Pixabay.
    """
    library["shelf"][("pexels", "ocean waves")] = [_asset("pexels", "generic")]
    library["shelf"][("pixabay", "diver collecting rubbish")] = [_asset("pixabay", "precise")]

    result = stock_media.fetch(LADDER, 5.0, library["dir"])
    assert result is not None
    assert result[1]["asset_id"] == "precise"
    assert result[1]["match"] == stock_media.MATCH_EXACT


def test_the_precise_query_is_asked_of_every_provider_first(library):
    """No fallback may be tried until the precise query has been exhausted."""
    stock_media.fetch(LADDER, 5.0, library["dir"])
    queries_in_order = [q for _, q in library["order"]]
    first_fallback = queries_in_order.index(LADDER[1])
    assert set(queries_in_order[:first_fallback]) == {LADDER[0]}, \
        "a fallback was tried before the precise query had been asked of every provider"


def test_the_ladder_is_still_walked_in_authored_order(library):
    """Broadening must remain ordered: rung 2 before rung 3."""
    library["shelf"][("pixabay", "ocean waves")] = [_asset("pixabay", "net")]
    library["shelf"][("pexels", "plastic in the sea")] = [_asset("pexels", "middle")]

    result = stock_media.fetch(LADDER, 5.0, library["dir"])
    assert result[1]["asset_id"] == "middle"
    assert result[1]["match"] == stock_media.MATCH_RELATED


def test_the_safety_net_is_used_when_nothing_better_exists(library):
    library["shelf"][("pixabay", "ocean waves")] = [_asset("pixabay", "net")]
    result = stock_media.fetch(LADDER, 5.0, library["dir"])
    assert result[1]["asset_id"] == "net"
    assert result[1]["match"] == stock_media.MATCH_GENERIC


def test_nothing_anywhere_returns_none(library):
    assert stock_media.fetch(LADDER, 5.0, library["dir"]) is None


# --------------------------------------------------------------------------- #
# match tiers
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("index,expected", [
    (0, stock_media.MATCH_EXACT),
    (1, stock_media.MATCH_RELATED),
    (2, stock_media.MATCH_GENERIC),
    (5, stock_media.MATCH_GENERIC),
])
def test_ladder_position_maps_to_a_tier(index, expected):
    assert stock_media.match_tier(index) == expected


def test_every_returned_asset_carries_a_tier(library):
    """A caller must never have to infer it from the query string."""
    library["shelf"][("pexels", LADDER[0])] = [_asset("pexels", "a")]
    result = stock_media.fetch(LADDER, 5.0, library["dir"])
    assert result[1]["match"] in stock_media.MATCH_TIERS


def test_a_gradient_card_is_recorded_as_no_match():
    """A coloured gradient is not footage, and a review screen has to be able
    to say so rather than presenting it as a finished scene."""
    import inspect

    import faceless_local
    source = inspect.getsource(faceless_local.fetch_broll)
    assert '"match": "none"' in source


# --------------------------------------------------------------------------- #
# rate limiting still works under the new order
# --------------------------------------------------------------------------- #

def test_a_rate_limited_provider_is_skipped_for_the_remaining_rungs(library, monkeypatch):
    """Provider-major order got this for free by breaking out of its query
    loop. Query-major has to carry the fact forward explicitly, or a 429 is
    re-provoked once per remaining rung."""
    import urllib.error

    calls = []

    def fake_search(provider, adapter, query, cache_dir):
        calls.append((provider, query))
        if provider == "pexels":
            raise urllib.error.HTTPError(
                "https://api.pexels.com", 429, "Too Many Requests", {}, None)
        return []

    monkeypatch.setattr(stock_media, "_search_cached", fake_search)
    stock_media.fetch(LADDER, 5.0, library["dir"])

    pexels_calls = [c for c in calls if c[0] == "pexels"]
    assert len(pexels_calls) == 1, \
        f"a rate-limited provider was retried {len(pexels_calls)} times"


def test_a_cooldown_on_disk_skips_the_provider_entirely(library, monkeypatch):
    import os
    import time
    stock_media._save_json(
        os.path.join(library["dir"], "cooldown-pexels.json"),
        {"until": time.time() + 600})
    library["shelf"][("pixabay", LADDER[0])] = [_asset("pixabay", "ok")]

    result = stock_media.fetch(LADDER, 5.0, library["dir"])
    assert result[1]["asset_id"] == "ok"
    assert not [c for c in library["order"] if c[0] == "pexels"]


# --------------------------------------------------------------------------- #
# stills
# --------------------------------------------------------------------------- #

def test_video_still_beats_an_image_from_a_more_precise_rung(library):
    """Deliberately unchanged in this slice. Whether an exact still beats a
    generic clip is a real creative question, but it is a separate decision
    from fixing the ordering bug, and changing both at once would make a
    regression impossible to attribute."""
    image = _asset("pexels", "still")
    object.__setattr__(image, "media_type", "image")
    library["shelf"][("pexels", LADDER[0])] = [image]
    library["shelf"][("pixabay", LADDER[2])] = [_asset("pixabay", "clip")]

    result = stock_media.fetch(LADDER, 5.0, library["dir"])
    assert result[1]["asset_id"] == "clip"


def test_the_most_precise_still_wins_when_there_is_no_video_at_all(library):
    early, late = _asset("pexels", "early"), _asset("pixabay", "late")
    for asset in (early, late):
        object.__setattr__(asset, "media_type", "image")
    library["shelf"][("pexels", LADDER[0])] = [early]
    library["shelf"][("pixabay", LADDER[2])] = [late]

    result = stock_media.fetch(LADDER, 5.0, library["dir"])
    assert result[1]["asset_id"] == "early"
    assert result[1]["match"] == stock_media.MATCH_EXACT
