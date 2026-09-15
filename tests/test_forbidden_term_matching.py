"""Forbidden terms reject a clip only when the whole phrase is present.

FIRST-PARTY TEST. stock_media.detect_semantic_contradiction step 1.

The old rule rejected a clip when any one word of a forbidden phrase appeared
anywhere in its metadata, and matched raw substrings. Replayed over nine
production jobs on 2026-09-15 it removed 1,971 of 8,908 candidates before the
verifier saw them - including exactly the aurora footage a scene asked for,
because "clear sky" was forbidden and the clips said "night sky".
"""

import pytest

from scene_vision import MustShow
from stock_media import Asset, detect_semantic_contradiction, forbidden_term_present


def _asset(title="", tags="", url="https://www.pexels.com/video/clip-1/"):
    return Asset(provider="pexels", media_type="video", asset_id="1", title=title,
                 source_url=url, attribution_url=url, download_url=url + "clip.mp4",
                 author="A", license="Pexels License", license_url="https://www.pexels.com/license/",
                 width=1080, height=1920, duration=10.0, verified_standalone_rights=True, tags=tags)


def _contradiction(asset, forbidden, subject="aurora display", query="aurora borealis"):
    must = MustShow(subject=subject, action="", setting="", forbidden=tuple(forbidden))
    return detect_semantic_contradiction(asset, query=query, must_show=must, narration="")


@pytest.mark.parametrize("asset", [
    _asset(title="a digital alarm clock ringing"),
    _asset(tags="bedroom, digital alarm clock, morning"),
    _asset(url="https://www.pexels.com/video/digital-alarm-clock-on-a-table-123/"),
    _asset(title="Digital ALARM Clock"),
])
def test_the_full_phrase_rejects(asset):
    assert forbidden_term_present(asset, "digital alarm clock")
    rejected, reason = _contradiction(asset, ["digital alarm clock"], subject="old clock", query="antique clock")
    assert rejected and "digital alarm clock" in reason


@pytest.mark.parametrize("asset", [
    _asset(title="antique clock ticking"),
    _asset(tags="watch, ticking, time, clock, hour"),
    _asset(tags="digital, alarm clock"),                    # the words, but split across tags
    _asset(title="alarm", tags="digital clock"),             # scattered across fields
])
def test_part_of_the_phrase_does_not_reject(asset):
    assert not forbidden_term_present(asset, "digital alarm clock")
    assert _contradiction(asset, ["digital alarm clock"], subject="old clock", query="antique clock") == (False, "")


def test_words_are_matched_on_token_boundaries_not_substrings():
    sunrise = _asset(tags="sunrise, fog, landscape")
    assert not forbidden_term_present(sunrise, "sun")
    assert forbidden_term_present(sunrise, "sunrise")
    assert not forbidden_term_present(_asset(title="restart the engine"), "art")
    assert forbidden_term_present(_asset(title="street art mural"), "art")


def test_case_and_punctuation_do_not_matter():
    asset = _asset(title="Clear-Sky Timelapse!")
    assert forbidden_term_present(asset, "clear sky")
    assert forbidden_term_present(asset, "  CLEAR SKY ")


def test_legitimate_clips_that_share_a_word_survive():
    """The production case: an aurora scene with 'clear sky' and 'calm sea' forbidden."""
    aurora = _asset(tags="northern lights, aurora borealis, night sky, stars")
    coast = _asset(tags="aurora borealis, northern lights, mountains, sea, lights")
    for clip in (aurora, coast):
        assert _contradiction(clip, ["clear sky", "calm sea"]) == (False, "")
    blue = _asset(title="clear sky over a calm sea")
    rejected, reason = _contradiction(blue, ["clear sky", "calm sea"])
    assert rejected and "clear sky" in reason


def test_single_word_forbidden_terms_still_reject_the_exact_word():
    assert _contradiction(_asset(tags="city, building, downtown"), ["city"],
                          subject="objects floating", query="objects float")[0]
    assert not _contradiction(_asset(tags="velocity, speed"), ["city"],
                              subject="objects floating", query="objects float")[0]


def test_empty_terms_are_ignored():
    assert not forbidden_term_present(_asset(title="anything"), "")
    assert not forbidden_term_present(_asset(title="anything"), "  ")
    assert _contradiction(_asset(title="aurora"), ["", "   "]) == (False, "")


def test_the_canonical_contradiction_pairs_are_unchanged():
    """Step 2 still runs after step 1: a liquid drink for a frozen scene is rejected."""
    drink = _asset(title="pouring a drink into a cup", tags="drink, cup, liquid")
    must = MustShow(subject="frozen atmosphere", action="freezing solid", forbidden=())
    rejected, reason = detect_semantic_contradiction(drink, query="freezing solid", must_show=must,
                                                     narration="the air freezes solid")
    assert rejected and "liquid" in reason
