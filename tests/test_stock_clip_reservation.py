"""Concurrent shots of one render must never ship the same stock clip.

FIRST-PARTY TEST.

Shots inside a beat are fetched in parallel (FACELESS_FETCH_CONCURRENCY) and
rank the same candidate pool. The shared `used` set used to be written only
after a shot finished, so all of them picked the top clip; the render's
post-pass then found the repeats and replaced them with gradient cards
(production job 31249ace: 7 of 16 shots). A clip is now claimed atomically at
the moment it is selected, and a shot that loses the claim takes its next
candidate.

The concurrency tests force the race rather than hoping for it: every shot
waits at a barrier after downloading its top candidate, so all of them have
chosen the same clip before any of them tries to claim it.
"""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

import stock_media
from stock_media import Asset

SHOTS = 3


def _asset(asset_id, title="ocean waves crashing"):
    return Asset(
        provider="pexels", media_type="video", asset_id=asset_id,
        title=title, source_url=f"https://example.com/{asset_id}",
        attribution_url=f"https://example.com/{asset_id}",
        download_url=f"https://example.com/{asset_id}.mp4",
        author="A", license="Pexels License",
        license_url="https://www.pexels.com/license/",
        width=1080, height=1920, duration=30.0,
        verified_standalone_rights=True)


POOL = [_asset("top"), _asset("second"), _asset("third"), _asset("fourth")]


@pytest.fixture()
def offline_pool(tmp_path, monkeypatch):
    """Every provider returns the same ranked pool; downloads are local."""
    monkeypatch.setenv("PEXELS_API_KEY", "x")
    monkeypatch.setenv("SCENE_VISION_ENABLED", "false")
    monkeypatch.setenv("RENDER_VISUAL_INTELLIGENCE", "false")
    monkeypatch.delenv("VISUAL_FALLBACK_ENGINE", raising=False)
    monkeypatch.setattr(stock_media, "_search_cached", lambda *a, **k: list(POOL))
    state = {"tmp_path": tmp_path, "race": False}
    barrier = threading.Barrier(SHOTS, timeout=10)
    waited = threading.local()

    def download(asset, query, cache_dir, variant="full"):
        if state["race"] and not getattr(waited, "done", False):
            waited.done = True
            barrier.wait()          # every shot holds its top clip before any claims
        path = tmp_path / f"{asset.asset_id}.mp4"
        path.write_bytes(b"clip")
        return str(path), asset.provenance(query) | {"variant": variant}

    monkeypatch.setattr(stock_media, "download_cached", download)
    return state


# --------------------------------------------------------------------------- #
# the claim itself
# --------------------------------------------------------------------------- #

def test_only_one_of_many_simultaneous_claims_wins():
    used = set()
    start = threading.Barrier(32)
    wins = []

    def claim():
        start.wait()
        wins.append(stock_media.claim_clip(used, {"provider": "pexels", "asset_id": "same"}))

    threads = [threading.Thread(target=claim) for _ in range(32)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert wins.count(True) == 1
    assert used == {"pexels:same"}


def test_a_released_clip_can_be_claimed_again():
    used = set()
    clip = {"provider": "pixabay", "asset_id": "42"}
    assert stock_media.claim_clip(used, clip)
    assert not stock_media.claim_clip(used, clip)
    stock_media.release_clip(used, clip)
    assert stock_media.claim_clip(used, clip)


def test_a_clip_without_an_identity_is_never_blocked():
    used = set()
    assert stock_media.claim_clip(used, {"provider": "rshorts-generated"})
    assert stock_media.claim_clip(used, {"provider": "rshorts-generated"})
    assert used == set()


# --------------------------------------------------------------------------- #
# stock_media.fetch
# --------------------------------------------------------------------------- #

def _fetch(offline_pool, used, shot_index=0):
    return stock_media.fetch(["ocean waves crashing"], 3.0, str(offline_pool["tmp_path"]),
                             log=lambda message: None, exclude=used, shot_index=shot_index)


def test_concurrent_fetches_never_select_the_same_clip(offline_pool):
    offline_pool["race"] = True
    used = set()        # empty: the case `exclude or set()` used to break
    with ThreadPoolExecutor(max_workers=SHOTS) as pool:
        results = list(pool.map(lambda index: _fetch(offline_pool, used, index), range(SHOTS)))
    chosen = [result[1]["asset_id"] for result in results]
    assert all(result is not None for result in results)
    assert len(set(chosen)) == SHOTS, f"shots shared a clip: {chosen}"
    assert used == {f"pexels:{asset_id}" for asset_id in chosen}
    # The ranking still decides: the three best clips, not arbitrary ones.
    assert set(chosen) == {"top", "second", "third"}


def test_an_empty_shared_set_receives_the_claim(offline_pool):
    used = set()
    result = _fetch(offline_pool, used)
    assert result[1]["asset_id"] == "top"
    assert used == {"pexels:top"}, "the claim must land in the caller's set, not a private copy"


def test_a_clip_claimed_mid_selection_falls_through_to_the_next(offline_pool, monkeypatch):
    """Deterministic form of the race: another shot claims the top clip while
    this one is downloading it."""
    used = set()
    real_download = stock_media.download_cached

    def download_then_lose(asset, query, cache_dir, variant="full"):
        if asset.asset_id == "top":
            used.add("pexels:top")
        return real_download(asset, query, cache_dir, variant)

    monkeypatch.setattr(stock_media, "download_cached", download_then_lose)
    result = _fetch(offline_pool, used)
    assert result is not None
    assert result[1]["asset_id"] == "second"
    assert used == {"pexels:top", "pexels:second"}


def test_a_single_shot_keeps_its_ranking_and_review_state(offline_pool):
    """Nothing but the claim changes for a shot with no competition."""
    path, credit, source = _fetch(offline_pool, set())
    assert credit["asset_id"] == "top"
    assert source == "network"
    assert credit["candidateState"] == stock_media.STATE_UNSEEN
    assert credit["needsReview"] is True
    assert credit["verificationStatus"] == stock_media.scene_vision.status(
        stock_media.scene_vision.NOT_INSPECTED)


def test_an_excluded_clip_is_still_skipped(offline_pool):
    result = _fetch(offline_pool, {"pexels:top", "pexels:second"})
    assert result[1]["asset_id"] == "third"


def test_nothing_left_still_returns_none(offline_pool):
    used = {f"pexels:{asset.asset_id}" for asset in POOL}
    assert _fetch(offline_pool, used) is None


# --------------------------------------------------------------------------- #
# faceless_local: the render's own concurrent shot path
# --------------------------------------------------------------------------- #

def test_concurrent_render_shots_ship_distinct_clips(offline_pool):
    import faceless_local

    offline_pool["race"] = True
    beat = faceless_local._Beat(narration="The ocean rises over the coast.",
                                visual_query="ocean waves crashing")
    used = set()
    traces = []

    def shot(index):
        return faceless_local._one_shot(
            beat, 3.0, ["ocean waves crashing"], used, str(offline_pool["tmp_path"]),
            0, index, SHOTS, lambda message: None, traces=traces)

    with ThreadPoolExecutor(max_workers=SHOTS) as pool:
        entries = list(pool.map(shot, range(SHOTS)))
    keys = [f"{e['provenance']['provider']}:{e['provenance']['asset_id']}" for e in entries]
    assert len(set(keys)) == SHOTS, f"render shots shared a clip: {keys}"
    assert all(e["provenance"]["provider"] == "pexels" for e in entries), "no shot fell back to a card"
    # Unverified stock keeps its honest flags when vision is off.
    assert all(e["provenance"]["needsReview"] for e in entries)
    assert all(not e["provenance"]["verified"] for e in entries)
