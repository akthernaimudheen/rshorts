"""Schema v1 vocabulary and the hashes that name media.

FIRST-PARTY TEST (Pshots P0). docs/pshots/EDITPLAN_V1.md §3-4.
"""

import copy

import pytest

import pshots
from pshots import schema
from pshots_factory import canvas, hexid, valid_plan


def test_scene_ids_are_prompttoshorts_beat_shot_keys():
    assert pshots.scene_id(3, 2) == "3:2"
    for good in ("1:1", "8:3", "999:99"):
        assert schema.SCENE_ID_PATTERN.fullmatch(good)
    for bad in ("0:1", "1:0", "01:1", "1:100", "1000:1", "a:b", "1-1", " 1:1"):
        assert not schema.SCENE_ID_PATTERN.fullmatch(bad)


def test_media_hash_names_only_what_the_engine_reads():
    plan = valid_plan()
    base = pshots.media_sha256(plan)

    relabelled = copy.deepcopy(plan)
    relabelled["created"]["at"] = "2030-01-01T00:00:00Z"
    relabelled["product"]["scenes"]["1:1"]["provenance_sha256"] = hexid("other")
    assert pshots.media_sha256(relabelled) == base
    assert pshots.plan_sha256(relabelled) != pshots.plan_sha256(plan)

    for edit in (
        lambda p: p["media"]["audio"].update(mix_sha256=hexid("another mix")),
        lambda p: p["media"]["captions"].update(ass_sha256=hexid("another ass")),
        lambda p: p["media"]["shots"][2]["picture"]["motion"].update(direction="pull_out"),
        lambda p: p["media"]["profile"].update(version=2),
    ):
        changed = copy.deepcopy(plan)
        edit(changed)
        assert pshots.media_sha256(changed) != base


def test_conform_key_follows_pixels_not_position():
    shot = valid_plan()["media"]["shots"][2]          # 3:1, frames [229, 311)
    key = pshots.conform_key(shot, canvas())

    moved = copy.deepcopy(shot)
    moved["frames"] = [500, 582]                        # same length, elsewhere
    moved["samples"] = [1, 2]
    moved["scene_id"] = "7:1"
    assert pshots.conform_key(moved, canvas()) == key

    for edit in (
        lambda s: s.update(frames=[229, 312]),
        lambda s: s["picture"]["source"].update(sha256=hexid("new clip")),
        lambda s: s["picture"]["source"].update(in_us=40_000),
        lambda s: s["picture"]["motion"].update(zoom_per_frame_ppm=1200),
    ):
        changed = copy.deepcopy(shot)
        edit(changed)
        assert pshots.conform_key(changed, canvas()) != key

    other_canvas = canvas()
    other_canvas["fps"] = {"num": 25, "den": 1}
    assert pshots.conform_key(shot, other_canvas) != key


def test_the_contract_constants():
    assert (pshots.SCHEMA_NAME, pshots.SCHEMA_VERSION) == ("ptshort.editplan", 1)
    assert pshots.ROUNDING_RULE == "cumulative_half_up_v1"
    assert (pshots.MAX_SHOTS, pshots.MAX_SECONDS) == (64, 180)
    assert pshots.PROFILES == {("ptshort_vertical_h264", 1)}
    assert pshots.VERIFICATION_STATES == {"verified", "rejected", "uninspected", "unknown"}
    assert pshots.ALLOWED_SAMPLE_RATES == {48_000}


def test_engine_errors_carry_the_retry_contract():
    assert {code for code, retry in pshots.ERROR_CODES.items() if retry} \
        == {"deadline_exceeded", "environment"}
    error = pshots.EngineError("validation_failed", "frame count 392, plan 393")
    assert (error.code, error.retryable) == ("validation_failed", False)
    with pytest.raises(ValueError):
        pshots.EngineError("something_else")
