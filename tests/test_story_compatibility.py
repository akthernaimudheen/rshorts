"""The story engine sits ON the production systems, not instead of them.

FIRST-PARTY TEST.

A creative change is exactly the kind of work that quietly erodes the
unglamorous machinery around it: verification gets bypassed because a
conceptual shot "obviously" cannot be checked, a budget gets raised because
the new style wants more candidates, a gate gets skipped because the video
looks good now.

None of that happened, and this is how that stays true.
"""

import inspect

import export_gate
import faceless_local
import job_budget
import scene_vision
import story_style
import story_timeline
from faceless_local import _Beat, _Script

CURIOSITY = story_style.CINEMATIC_CURIOSITY
CLASSIC = story_style.CLASSIC


# --------------------------------------------------------------------------- #
# nothing was disabled
# --------------------------------------------------------------------------- #

def test_scene_vision_is_still_consulted_for_every_shot():
    source = inspect.getsource(faceless_local._one_shot)
    assert "scene_vision.verify" in source
    assert "scene_vision.max_candidates()" in source


def test_the_job_budget_is_still_the_authority():
    """The budget moved from check-then-record (`can_inspect()` then
    `note_vision()`) to an atomic claim (`claim_vision_call()` before the call,
    `release_vision_call(cached=...)` after). That is stricter, not looser:
    parallel shots can no longer both pass a check and both spend the last
    call, and a cached verdict is released without counting as a dispatch.

    This used to assert the old method names, which made the refactor look
    like the budget had been removed. It asserts the property instead - and
    for EVERY vision dispatch in `_one_shot`, not merely the presence of a
    method name somewhere in the function.
    """
    import ast
    import textwrap
    source = inspect.getsource(faceless_local._one_shot)
    assert "budget.claim_vision_call()" in source
    assert "budget.release_vision_call(" in source
    assert "budget.can_rewrite()" in source

    claims, verifies = [], []
    for node in ast.walk(ast.parse(textwrap.dedent(source))):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            owner = getattr(node.func.value, "id", "")
            if node.func.attr == "claim_vision_call":
                claims.append(node.lineno)
            if node.func.attr == "verify" and owner == "scene_vision":
                verifies.append(node.lineno)
    assert verifies, "no scene_vision.verify dispatch found in _one_shot"
    for line in verifies:
        assert any(claim < line for claim in claims), (
            f"scene_vision.verify at _one_shot+{line} has no budget claim before it")


def test_query_rewriting_still_shares_the_shot_budget():
    """The style must not have become a reason to look at more candidates."""
    source = inspect.getsource(faceless_local._one_shot)
    assert "per_shot - spent" in source or "per_shot - reserve" in source
    assert "query_rewrite.rewrite" in source


def test_the_style_did_not_raise_any_ceiling(monkeypatch):
    monkeypatch.delenv("SCENE_VISION_MAX_CANDIDATES", raising=False)
    monkeypatch.delenv("JOB_MAX_VISION_CALLS", raising=False)
    assert scene_vision.max_candidates() == 3
    assert job_budget.JobBudget.from_env().max_vision_calls == 40


def test_every_verification_status_still_exists():
    for reason, expected in (
        (scene_vision.BUDGET_EXHAUSTED, "unverified_budget_exhausted"),
        (scene_vision.PROVIDER_FAILURE, "unverified_provider_failure"),
    ):
        assert scene_vision.status(scene_vision.uninspected(reason)) == expected
    assert scene_vision.status(
        scene_vision.Verdict(state=scene_vision.VERIFIED)) == "verified"
    assert scene_vision.status(None) == "unverified_not_inspected"


def test_a_forced_fallback_is_still_not_verified():
    """The distinction the whole verification architecture exists to keep."""
    verdict = scene_vision.uninspected(scene_vision.BUDGET_EXHAUSTED)
    assert verdict.needs_review() is True
    assert not verdict.usable()
    assert scene_vision.status(verdict) != "verified"


def test_the_export_gate_still_holds_a_flagged_render():
    class _User:
        from db import UserRole
        id, role = "u1", UserRole.user
    flagged = {"needsSceneReview": True, "unresolvedScenes": [{"beat": 1}],
               "style": "cinematic_curiosity"}
    assert export_gate.state(flagged) == export_gate.NEEDS_REVIEW
    assert export_gate.held(flagged, _User()) is True


# --------------------------------------------------------------------------- #
# the conceptual mode narrows the question, it does not lower the bar
# --------------------------------------------------------------------------- #

def test_a_conceptual_requirement_still_states_what_must_be_shown():
    need = scene_vision.MustShow(
        subject="a signal crossing a synapse", action="travelling",
        setting="inside neural tissue", mode="conceptual")
    described = need.describe()
    assert "signal crossing a synapse" in described
    assert "travelling" in described
    # It permits a visualisation, and says the clip must still communicate it.
    assert "visualisation" in described or "visualization" in described
    assert "merely on the same topic does not" in described


def test_the_mode_changes_the_cache_key():
    """Asking whether a clip literally shows a thing and asking whether it
    communicates it are different questions; a verdict for one must not be
    served for the other."""
    literal = scene_vision.MustShow(subject="a neuron", action="firing")
    conceptual = scene_vision.MustShow(subject="a neuron", action="firing",
                                       mode="conceptual")
    assert literal.identity() != conceptual.identity()


def test_an_unstyled_beat_asks_exactly_the_old_question():
    """Every cached verdict from before this change must still be valid."""
    beat = _Beat(narration="x", visual_query="y", must_show_subject="a nurse",
                 must_show_action="assessing")
    need = faceless_local._requirement(beat)
    assert need.mode == ""
    baseline = scene_vision.MustShow(subject="a nurse", action="assessing")
    assert need.identity() == baseline.identity()
    assert need.describe() == baseline.describe()


# --------------------------------------------------------------------------- #
# the classic path is untouched
# --------------------------------------------------------------------------- #

def test_a_script_without_style_fields_still_validates():
    """Old job rows and the classic prompt both produce these."""
    script = _Script(title="t", hook="h",
                     beats=[_Beat(narration="a", visual_query="b")])
    assert script.headline == "" and script.retention_line == ""
    assert script.beats[0].visual_scale == "" and script.beats[0].emphasis == []
    assert script.content_mode == "realistic"


def test_the_classic_style_plans_no_pacing():
    script = _Script(title="t", hook="h",
                     beats=[_Beat(narration="a b c", visual_query="d")] * 3)
    planned = story_timeline.plan(script, CLASSIC)
    assert {item.role for item in planned} == {""}
    # One pause for every beat, which is the behaviour that existed before.
    assert len({item.pause_after for item in planned}) == 1


def test_synth_voice_without_a_plan_uses_the_delivery_pause():
    source = inspect.getsource(faceless_local.synth_voice)
    assert 'gap = settings["pause"]' in source
    assert "if beat_plan is not None" in source


def test_assemble_without_a_timeline_takes_the_original_path():
    source = inspect.getsource(faceless_local._finish_assembly)
    assert "if timeline is not None and style is not None:" in source
    assert "_music_bed(out_dir, total) if music else None" in source


def test_the_overlay_is_skipped_entirely_without_a_style():
    source = inspect.getsource(faceless_local._finish_assembly)
    assert "if style is not None:" in source


def test_every_assemble_path_forwards_the_timeline_and_style():
    """`assemble` returns from two places - the shot-list branch and the
    per-beat one - and only the second was updated. The shot-list branch is
    the one production uses, so the headline, the band, the music and the
    effects were all silently inert in every render: the code was present,
    reachable, tested, and never given the arguments that switch it on.

    Caught by looking at a rendered video rather than at the logs, which said
    nothing because nothing had failed.
    """
    source = inspect.getsource(faceless_local.assemble)
    calls = [line for line in source.splitlines()
             if "_finish_assembly(" in line]
    assert len(calls) == 2, "the branch count changed; check both forward on"
    forwarded = source.count("timeline=timeline, style=style")
    assert forwarded == len(calls), \
        "an assemble branch does not forward the story timeline"


def test_the_shot_list_branch_reaches_the_overlay(monkeypatch, tmp_path):
    """The behavioural half of the test above: drive the real function and
    assert the overlay was handed the style."""
    seen = {}

    def fake_finish(script, segs, vo, out_dir, log, music, durations,
                    timeline=None, style=None):
        seen["timeline"] = timeline
        seen["style"] = style
        return "final.mp4"

    monkeypatch.setattr(faceless_local, "_finish_assembly", fake_finish)
    monkeypatch.setattr(faceless_local, "_segment", lambda *a, **k: None)

    class _Marker:
        pass
    marker = _Marker()
    faceless_local.assemble(
        _Script(title="t", hook="h",
                beats=[_Beat(narration="a", visual_query="b")]),
        [], [3.0], "vo.wav", str(tmp_path), log=lambda m: None,
        shot_list=[{"path": "x.mp4", "seconds": 3.0, "start": 0.0}],
        timeline=marker, style=CURIOSITY)
    assert seen["style"] is CURIOSITY
    assert seen["timeline"] is marker


# --------------------------------------------------------------------------- #
# provenance and redaction
# --------------------------------------------------------------------------- #

def test_the_music_licence_travels_with_the_export():
    import music_catalog
    credit = music_catalog.credit({"id": "x", "license": "CC0",
                                   "commercial_use": True, "synthetic": False,
                                   "author": "A", "mood": "dark_cinematic"})
    for key in ("license", "commercial_use", "attribution_required",
                "synthetic"):
        assert key in credit


def test_no_new_module_emits_a_credential():
    """Reading a key is fine; putting it anywhere it can be seen is not.

    This started as a ban on the string "API_KEY" anywhere in the new modules,
    which was the wrong test: the Gemini script fallback has to READ the key,
    and a blanket rule would have forced it to obscure the read rather than
    proving anything about the key's safety. What matters is that the value
    never reaches a log line, a return value or an exception.
    """
    import job_errors

    modules = ("story_engine", "story_timeline", "story_quality",
               "music_catalog", "sfx", "audio_mix", "story_overlay",
               "story_captions", "story_style")
    for name in modules:
        source = inspect.getsource(__import__(name))
        # The key is only ever bound to a local and handed to a client.
        for line in source.splitlines():
            stripped = line.strip()
            if "API_KEY" not in stripped or stripped.startswith("#"):
                continue
            assert stripped.startswith(("key =", "return bool(os.environ",
                                        "key = os.environ")), \
                f"{name}: {stripped}"
        for emitter in ("say(f\"", "log(f\"", "print(f\""):
            for line in source.splitlines():
                if emitter in line:
                    assert "key" not in line.lower() or "keyed" in line.lower(), \
                        f"{name}: {line.strip()}"
    assert job_errors.redact("key=sk-abc123456789") != "key=sk-abc123456789"


def test_the_gemini_fallback_never_returns_or_logs_its_key():
    source = inspect.getsource(story_engine_module().write_with_gemini)
    assert "return key" not in source
    # The only use is constructing the client.
    assert "api_key=key" in source
    for line in source.splitlines():
        if "say(" in line:
            assert "key" not in line


def story_engine_module():
    import story_engine
    return story_engine


def test_the_pace_multiplier_is_clamped_by_the_provider():
    """A style asking for something the provider will not accept must get the
    nearest legal value, not a failed render."""
    import narration_provider
    source = inspect.getsource(narration_provider.generate)
    assert "min(1.5, max(0.7," in source
    assert "_key(text, voice_model, speaking_speed)" in source
