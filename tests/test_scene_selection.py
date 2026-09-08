"""Inspection wired into selection, and reading from where the action is.

FIRST-PARTY TEST.

test_scene_vision.py covers the verifier in isolation. This is about what the
pipeline does with its answer: rejecting a clip that matched the words but not
the action, staying within budget, degrading honestly when nothing passes, and
starting the read at the verified moment instead of frame zero.
"""

import inspect as _inspect

import pytest

import faceless_local
import stock_media
import scene_vision
from scene_vision import Verdict
from stock_media import Asset


def _asset(provider, asset_id):
    return Asset(
        provider=provider, media_type="video", asset_id=asset_id, title=asset_id,
        source_url="https://example.com/a", attribution_url="https://example.com/a",
        download_url="https://example.com/a.mp4",
        author="A", license="Pexels License",
        license_url="https://www.pexels.com/license/",
        width=1080, height=1920, duration=30.0, verified_standalone_rights=True)


def _good(**kw):
    base = dict(state=scene_vision.VERIFIED, confidence=0.9,
                detail="the action is visible", start=4.0, end=9.0,
                shows_subject=True, setting_ok=True, crop_safe=True)
    base.update(kw)
    return Verdict(**base)


def _bad(detail="an empty corridor", reason=None):
    return Verdict(state=scene_vision.REJECTED,
                   reason=reason or scene_vision.CONTENT_MISMATCH,
                   detail=detail, confidence=0.8, shows_subject=False)


@pytest.fixture()
def library(tmp_path, monkeypatch):
    shelf = {}
    downloaded = []

    def fake_search(provider, adapter, query, cache_dir):
        return shelf.get((provider, query), [])

    def fake_download(asset, query, cache_dir, variant='full'):
        downloaded.append(asset.asset_id)
        return (str(tmp_path / f"{asset.asset_id}.mp4"),
                {"asset_id": asset.asset_id, "provider": asset.provider,
                 "media_type": "video", "query": query})

    monkeypatch.setattr(stock_media, "_search_cached", fake_search)
    monkeypatch.setattr(stock_media, "cached_for_query", lambda *a, **k: None)
    monkeypatch.setattr(stock_media, "download_cached", fake_download)
    monkeypatch.setattr(stock_media, "acceptable", lambda a, s=0.0: True)
    monkeypatch.setenv("PEXELS_API_KEY", "x")
    monkeypatch.setenv("PIXABAY_API_KEY", "x")
    return {"shelf": shelf, "downloaded": downloaded, "dir": str(tmp_path)}


LADDER = ["doctor examining patient", "clinician with patient", "hospital"]


# --------------------------------------------------------------------------- #
# rejection
# --------------------------------------------------------------------------- #

def test_a_clip_that_matches_the_words_but_not_the_action_is_rejected(library):
    """The whole point. Both clips match "hospital"; only one shows the exam."""
    library["shelf"][("pexels", LADDER[0])] = [_asset("pexels", "corridor"),
                                               _asset("pexels", "exam")]
    verdicts = {"corridor": _bad(), "exam": _good()}

    result = stock_media.fetch(
        LADDER, 5.0, library["dir"],
        inspect=lambda path, prov: verdicts[prov["asset_id"]],
        inspect_budget=3)

    assert result[1]["asset_id"] == "exam"
    assert result[1]["verificationState"] == scene_vision.VERIFIED


def test_the_evidence_travels_with_the_asset(library):
    library["shelf"][("pexels", LADDER[0])] = [_asset("pexels", "exam")]
    result = stock_media.fetch(
        LADDER, 5.0, library["dir"],
        inspect=lambda p, prov: _good(reason="a clinician leans over a bed"),
        inspect_budget=3)
    assert "clinician" in result[1]["verification"]["reason"]
    assert result[1]["verification"]["promptVersion"]


# --------------------------------------------------------------------------- #
# budget
# --------------------------------------------------------------------------- #

def test_inspection_stops_at_the_budget(library):
    """Each inspection is a model call. Past the budget, candidates are taken
    on ranking alone - which is exactly the behaviour that existed before."""
    library["shelf"][("pexels", LADDER[0])] = [
        _asset("pexels", f"c{i}") for i in range(6)]
    calls = []

    result = stock_media.fetch(
        LADDER, 5.0, library["dir"],
        inspect=lambda p, prov: calls.append(prov["asset_id"]) or _bad(),
        inspect_budget=2)

    assert len(calls) == 2
    assert result is not None, "past the budget a candidate must still be returned"


def test_no_inspector_picks_the_same_clip_but_says_it_is_unchecked(library):
    """Switching inspection off must not change WHICH clip is chosen - and
    must not make the result look checked.

    This test used to assert the opposite: that no verification field appeared
    at all. That absence was indistinguishable downstream from "no reason to
    review", so an install running without a vision key presented every scene
    as finished.
    """
    library["shelf"][("pexels", LADDER[0])] = [_asset("pexels", "first")]
    result = stock_media.fetch(LADDER, 5.0, library["dir"])
    assert result[1]["asset_id"] == "first"
    assert result[1]["verificationState"] == scene_vision.UNINSPECTED
    assert result[1]["needsReview"] is True


def test_a_cache_hit_past_the_budget_is_not_silently_finished(library, tmp_path):
    """Found by a real run: a warm cache plus a spent budget returned a clip
    with no verification field, and the review screen showed the scene as
    done. Nobody had looked at it."""
    asset = _asset("pexels", "cached-one")
    library["shelf"][("pexels", LADDER[0])] = [asset]
    stock_media.fetch(LADDER, 5.0, library["dir"])      # warm the cache

    result = stock_media.fetch(
        LADDER, 5.0, library["dir"],
        inspect=lambda p, prov: _bad(), inspect_budget=0)
    assert result is not None
    assert result[1]["verificationState"] == scene_vision.UNINSPECTED
    assert result[1]["verificationReason"] == scene_vision.BUDGET_EXHAUSTED
    assert result[1]["needsReview"] is True


# --------------------------------------------------------------------------- #
# failing safe
# --------------------------------------------------------------------------- #

def test_an_uninspected_verdict_is_not_a_rejection(library):
    """No key, unreadable frames, a provider error. A clip nobody actually
    looked at must not be discarded as though it had failed."""
    library["shelf"][("pexels", LADDER[0])] = [_asset("pexels", "only")]
    never_looked = scene_vision.uninspected(scene_vision.PROVIDER_FAILURE)

    result = stock_media.fetch(LADDER, 5.0, library["dir"],
                               inspect=lambda p, prov: never_looked,
                               inspect_budget=3)
    assert result[1]["asset_id"] == "only"


def test_the_closest_rejected_clip_beats_a_gradient_card(library):
    """When nothing passes, an imperfect clip is still better than a blank
    coloured screen - provided the provenance says which it is."""
    library["shelf"][("pexels", LADDER[0])] = [_asset("pexels", "weak")]
    result = stock_media.fetch(
        LADDER, 5.0, library["dir"],
        inspect=lambda p, prov: _bad("only a waiting room"),
        inspect_budget=3)

    assert result is not None
    assert result[1]["asset_id"] == "weak"
    assert result[1]["verificationState"] != scene_vision.VERIFIED, \
        "a rejected clip must not be recorded as a verified match"
    assert result[1]["needsReview"] is True


def test_a_more_precise_rejection_is_preferred_over_a_generic_one(library):
    """If everything is being salvaged, salvage from the closest rung."""
    library["shelf"][("pexels", LADDER[0])] = [_asset("pexels", "precise")]
    library["shelf"][("pexels", LADDER[2])] = [_asset("pexels", "generic")]
    result = stock_media.fetch(
        LADDER, 5.0, library["dir"],
        inspect=lambda p, prov: _bad(), inspect_budget=8)
    assert result[1]["asset_id"] == "precise"


# --------------------------------------------------------------------------- #
# the source interval
# --------------------------------------------------------------------------- #

def test_the_segment_builder_accepts_a_start_offset():
    sig = _inspect.signature(faceless_local._segment)
    assert "start" in sig.parameters
    assert sig.parameters["start"].default == 0.0


def test_a_zero_offset_produces_the_previous_command(monkeypatch):
    """An uninspected render must be byte-for-byte what it was before."""
    seen = {}
    monkeypatch.setattr(faceless_local.subprocess, "run",
                        lambda cmd, **kw: seen.setdefault("cmd", cmd))
    faceless_local._segment("in.mp4", 5.0, "out.mp4", push_in=True, start=0.0)
    assert "-ss" not in seen["cmd"]


def test_a_nonzero_offset_seeks_before_the_input(monkeypatch):
    """Before -i, so ffmpeg jumps instead of decoding and discarding
    everything up to the offset."""
    seen = {}
    # A long source, so the offset is comfortable and is not clamped.
    monkeypatch.setattr(faceless_local, "_probe_duration", lambda p: 60.0)
    monkeypatch.setattr(faceless_local.subprocess, "run",
                        lambda cmd, **kw: seen.setdefault("cmd", cmd))
    faceless_local._segment("in.mp4", 5.0, "out.mp4", push_in=True, start=12.5)

    cmd = seen["cmd"]
    assert "-ss" in cmd
    assert cmd.index("-ss") < cmd.index("-i")
    assert cmd[cmd.index("-ss") + 1] == "12.500"


def test_assemble_defaults_to_reading_from_the_beginning():
    sig = _inspect.signature(faceless_local.assemble)
    assert sig.parameters["offsets"].default is None


@pytest.mark.parametrize("bad", [None, "abc", -5.0, float("nan")])
def test_a_nonsense_offset_falls_back_to_zero(bad, monkeypatch):
    """Offsets come from a model's answer, so they are untrusted."""
    seen = []
    monkeypatch.setattr(faceless_local, "_segment",
                        lambda src, dur, out, push_in, start=0.0: seen.append(start))
    monkeypatch.setattr(faceless_local.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(faceless_local.os.path, "isfile", lambda p: True)
    try:
        faceless_local.assemble(None, ["a.mp4"], [5.0], "vo.wav", "/tmp",
                                log=lambda *a: None, music=False, offsets=[bad])
    except Exception:
        pass                      # assembly continues past _segment; only the
                                  # offset handling is under test here
    assert seen and (seen[0] == 0.0 or seen[0] >= 0.0)


def test_the_service_renders_a_shot_list():
    """Several shots can sit inside one narration beat, so the picture is
    driven by the shot list rather than one clip per beat. Each shot carries
    its own source offset, which is where the verified interval now lands."""
    source = _inspect.getsource(__import__("faceless_service").run)
    assert "shots=True" in source
    assert "shot_list=shots" in source


def test_every_shot_carries_its_own_offset_and_length():
    import faceless_local
    source = _inspect.getsource(faceless_local._one_shot)
    assert '"seconds": span' in source
    assert 'sourceStart' in source


def test_a_cached_clip_is_inspected_too(library, monkeypatch):
    """A cache hit is a clip nobody has looked at yet.

    Returning it unexamined meant verification quietly stopped happening as
    the stock cache filled: the first render of a topic was checked and every
    later one was not. Found by a sample run reporting 3 of 4 scenes verified
    with no obvious reason for the fourth.
    """
    monkeypatch.setattr(
        stock_media, "cached_for_query",
        lambda cache_dir, provider, query, seconds: (
            "/tmp/cached.mp4",
            {"asset_id": "cached", "provider": provider,
             "media_type": "video", "query": query})
        if provider == "pexels" and query == LADDER[0] else None)
    library["shelf"][("pixabay", LADDER[0])] = [_asset("pixabay", "fresh")]

    looked = []
    result = stock_media.fetch(
        LADDER, 5.0, library["dir"],
        inspect=lambda p, prov: looked.append(prov["asset_id"]) or (
            _bad() if prov["asset_id"] == "cached" else _good()),
        inspect_budget=3)

    assert "cached" in looked, "a cached clip was returned without inspection"
    assert result[1]["asset_id"] == "fresh"


def test_a_usable_cached_clip_carries_its_evidence(library, monkeypatch):
    monkeypatch.setattr(
        stock_media, "cached_for_query",
        lambda cache_dir, provider, query, seconds: (
            "/tmp/c.mp4",
            {"asset_id": "cached", "provider": provider,
             "media_type": "video", "query": query})
        if provider == "pexels" and query == LADDER[0] else None)

    result = stock_media.fetch(LADDER, 5.0, library["dir"],
                               inspect=lambda p, prov: _good(),
                               inspect_budget=3)
    assert result[1]["asset_id"] == "cached"
    assert result[1]["verificationState"] == scene_vision.VERIFIED


# --------------------------------------------------------------------------- #
# the offset must never cost a clean segment
# --------------------------------------------------------------------------- #

def test_the_offset_yields_when_the_clip_would_run_out(monkeypatch):
    """_segment runs with -stream_loop -1, and acceptable() only guarantees a
    source as long as the BEAT. Seeking eats that margin, so a clip just long
    enough wraps to frame one partway through and the viewer sees a hard cut.
    Reported as shaking on the first sample."""
    seen = {}
    monkeypatch.setattr(faceless_local, "_probe_duration", lambda p: 8.0)
    monkeypatch.setattr(faceless_local.subprocess, "run",
                        lambda cmd, **kw: seen.setdefault("cmd", cmd))

    # Wants 7s starting at 3s, from an 8s clip: only 5s remain.
    faceless_local._segment("in.mp4", 7.0, "out.mp4", push_in=True, start=3.0)

    cmd = seen["cmd"]
    offset = float(cmd[cmd.index("-ss") + 1]) if "-ss" in cmd else 0.0
    assert offset + 7.0 <= 8.0 + 1e-6,         f"seeking to {offset}s leaves less than the 7s the beat needs"


def test_a_comfortable_offset_is_left_alone(monkeypatch):
    monkeypatch.setattr(faceless_local, "_probe_duration", lambda p: 30.0)
    seen = {}
    monkeypatch.setattr(faceless_local.subprocess, "run",
                        lambda cmd, **kw: seen.setdefault("cmd", cmd))
    faceless_local._segment("in.mp4", 6.0, "out.mp4", push_in=True, start=4.0)
    cmd = seen["cmd"]
    assert cmd[cmd.index("-ss") + 1] == "4.000"


def test_an_unprobeable_source_keeps_the_offset(monkeypatch):
    """A failed probe must not silently discard a verified interval."""
    monkeypatch.setattr(faceless_local, "_probe_duration", lambda p: 0.0)
    seen = {}
    monkeypatch.setattr(faceless_local.subprocess, "run",
                        lambda cmd, **kw: seen.setdefault("cmd", cmd))
    faceless_local._segment("in.mp4", 5.0, "out.mp4", push_in=True, start=2.0)
    cmd = seen["cmd"]
    assert cmd[cmd.index("-ss") + 1] == "2.000"


def test_a_clip_shorter_than_the_beat_seeks_to_zero(monkeypatch):
    """Looping is unavoidable here; adding an offset only makes it worse."""
    monkeypatch.setattr(faceless_local, "_probe_duration", lambda p: 3.0)
    seen = {}
    monkeypatch.setattr(faceless_local.subprocess, "run",
                        lambda cmd, **kw: seen.setdefault("cmd", cmd))
    faceless_local._segment("in.mp4", 6.0, "out.mp4", push_in=True, start=1.5)
    assert "-ss" not in seen["cmd"] or seen["cmd"][seen["cmd"].index("-ss") + 1] == "0.000"


# --------------------------------------------------------------------------- #
# verification must never make a video worse
# --------------------------------------------------------------------------- #

def test_exhausting_the_budget_falls_back_to_the_best_ranked_clip(library):
    """The flaw that made verified videos look worse than unverified ones.

    Three well-ranked candidates were rejected, the budget ran out, and the
    FOURTH - lower ranked, lower quality, and unverified - was accepted. That
    loses the production quality without gaining the relevance. Ranking's
    choice is the floor.
    """
    library["shelf"][("pexels", LADDER[0])] = [
        _asset("pexels", "best"), _asset("pexels", "second"),
        _asset("pexels", "third"), _asset("pexels", "fourth")]

    result = stock_media.fetch(
        LADDER, 5.0, library["dir"],
        inspect=lambda p, prov: _bad(), inspect_budget=3)

    assert result[1]["asset_id"] == "best",         "a lower-ranked clip was preferred over the one ranking chose"


def test_a_verified_match_still_wins_over_the_best_ranked(library):
    """Non-degradation is a floor, not a ceiling: when something does show the
    action, it is still preferred over the top-ranked mismatch."""
    library["shelf"][("pexels", LADDER[0])] = [_asset("pexels", "pretty"),
                                               _asset("pexels", "correct")]
    verdicts = {"pretty": _bad(), "correct": _good()}

    result = stock_media.fetch(
        LADDER, 5.0, library["dir"],
        inspect=lambda p, prov: verdicts[prov["asset_id"]], inspect_budget=3)
    assert result[1]["asset_id"] == "correct"


def test_the_fallback_still_carries_the_rejection_evidence(library):
    """Falling back must not silently relabel a mismatch as a good scene."""
    library["shelf"][("pexels", LADDER[0])] = [_asset("pexels", "only")]
    result = stock_media.fetch(
        LADDER, 5.0, library["dir"],
        inspect=lambda p, prov: _bad("a fire truck, not an emergency room"),
        inspect_budget=3)

    assert result[1]["asset_id"] == "only"
    assert result[1]["verificationState"] != scene_vision.VERIFIED
    # The rejection's own words must survive into the salvage, or the review
    # screen can only say "unverified" without saying what was wrong.
    assert "fire truck" in result[1]["reviewReason"]


# --------------------------------------------------------------------------- #
# an unresolved scene must be visible as unresolved
# --------------------------------------------------------------------------- #

def test_a_rejected_clip_that_is_still_used_is_marked_for_review(library):
    """Keeping the best available clip is right - it beats a gradient card.
    Keeping it SILENTLY is not: an unresolved scene would be indistinguishable
    from a finished one everywhere downstream."""
    library["shelf"][("pexels", LADDER[0])] = [_asset("pexels", "only")]
    result = stock_media.fetch(
        LADDER, 5.0, library["dir"],
        inspect=lambda p, prov: _bad("a fire truck, not an emergency room"),
        inspect_budget=3)

    assert result[1]["needsReview"] is True
    assert "fire truck" in result[1]["reviewReason"]


def test_a_verified_scene_is_not_marked(library):
    library["shelf"][("pexels", LADDER[0])] = [_asset("pexels", "good")]
    result = stock_media.fetch(LADDER, 5.0, library["dir"],
                               inspect=lambda p, prov: _good(),
                               inspect_budget=3)
    assert not result[1].get("needsReview")


def test_an_uninspected_scene_is_marked_for_review(library):
    """Reversed deliberately. The earlier reasoning was that a provider
    outage should not mark every scene - but "nobody looked at this" is
    exactly what a creator needs to know before publishing, and it is the
    same amount of evidence as a rejection: none. The REASON distinguishes a
    provider outage from a spent budget, so a UI can still tell them apart."""
    library["shelf"][("pexels", LADDER[0])] = [_asset("pexels", "only")]
    never = scene_vision.uninspected(scene_vision.PROVIDER_FAILURE)
    result = stock_media.fetch(LADDER, 5.0, library["dir"],
                               inspect=lambda p, prov: never, inspect_budget=3)
    assert result[1]["needsReview"] is True
    assert result[1]["verificationState"] == scene_vision.UNINSPECTED
    assert result[1]["verificationReason"] == scene_vision.PROVIDER_FAILURE


def test_a_gradient_card_is_always_unresolved():
    import inspect

    import faceless_local
    source = inspect.getsource(faceless_local._one_shot)
    assert '"needsReview": True' in source
