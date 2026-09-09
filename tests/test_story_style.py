"""One clock, and everything reading it.

FIRST-PARTY TEST.

The failure this architecture exists to prevent is four subsystems each
deciding for themselves where the climax is, so most of these tests are about
agreement: that the music curve, the effects, the captions and the picture all
peak at the same beat, and that the beat they peak at is the one the narration
is building towards.

The second theme is that a style must be able to change nothing. Every video
rendered before this existed used the classic profile, and a test suite that
cannot tell "styles work" from "styles changed everything" is not evidence.
"""

import pytest

import story_engine
import story_quality
import story_style
import story_timeline
from faceless_local import _Beat, _Script


def beat(narration="a b c d e f", query="thing doing something", **kwargs):
    return _Beat(narration=narration, visual_query=query, **kwargs)


def script(count=7, **kwargs):
    return _Script(title="t", hook="h",
                   beats=[beat(f"line {i} with several words here")
                          for i in range(count)], **kwargs)


CURIOSITY = story_style.CINEMATIC_CURIOSITY
CLASSIC = story_style.CLASSIC


# --------------------------------------------------------------------------- #
# the style registry
# --------------------------------------------------------------------------- #

def test_an_unknown_style_falls_back_rather_than_raising():
    """An operator typo or an old job row is not a reason to fail a render
    that would otherwise work."""
    assert story_style.get("nonsense").name == story_style.DEFAULT_STYLE
    assert story_style.get(None).name == story_style.DEFAULT_STYLE
    assert story_style.get("").name == story_style.DEFAULT_STYLE


def test_the_default_is_the_old_behaviour():
    """Landing this must not re-shape anything already rendering."""
    assert story_style.DEFAULT_STYLE == "classic"
    assert not CLASSIC.role_profiles
    assert CLASSIC.layout == "full"
    assert CLASSIC.sfx_enabled is False


def test_the_catalogue_exposes_labels_not_tuning():
    for entry in story_style.catalogue():
        assert set(entry) == {"id", "label", "description", "targetSeconds"}


def test_roles_keep_the_spine_when_beats_are_scarce():
    """Hook and reframe are load-bearing: a video that loses either has no
    shape at all, so a short script drops from the middle."""
    for count in range(3, 8):
        roles = story_style.plan_roles(CURIOSITY, count)
        assert len(roles) == count
        assert roles[0] == story_style.HOOK
        assert roles[-1] == story_style.REFRAME
        assert story_style.REVEAL in roles


def test_extra_beats_extend_the_middle():
    roles = story_style.plan_roles(CURIOSITY, 9)
    assert roles[0] == story_style.HOOK and roles[-1] == story_style.REFRAME
    assert roles.count(story_style.ESCALATION) > 1


def test_the_classic_style_assigns_no_roles():
    assert story_style.plan_roles(CLASSIC, 5) == [""] * 5


# --------------------------------------------------------------------------- #
# the curve
# --------------------------------------------------------------------------- #

def test_the_final_third_is_more_intense_than_the_opening():
    """The one property the whole style exists to produce."""
    hook = CURIOSITY.role_profile(story_style.HOOK)
    reveal = CURIOSITY.role_profile(story_style.REVEAL)
    for field in ("narration_intensity", "visual_intensity",
                  "music_intensity", "caption_intensity"):
        assert getattr(reveal, field) > getattr(hook, field), field


def test_the_reveal_is_read_slower_and_followed_by_more_silence():
    hook = CURIOSITY.role_profile(story_style.HOOK)
    reveal = CURIOSITY.role_profile(story_style.REVEAL)
    assert reveal.pace < hook.pace
    assert reveal.pause_after > hook.pause_after


def test_the_picture_travels_outwards():
    positions = [CURIOSITY.role_profile(role).scale_position
                 for role in (story_style.HOOK, story_style.MECHANISM,
                              story_style.ESCALATION, story_style.HIDDEN_LAYER,
                              story_style.REVEAL, story_style.REFRAME)]
    assert positions == sorted(positions)


# --------------------------------------------------------------------------- #
# the plan
# --------------------------------------------------------------------------- #

def test_a_plan_assigns_pace_and_pause_per_beat():
    planned = story_timeline.plan(script(7), CURIOSITY)
    assert len(planned) == 7
    assert len({item.pause_after for item in planned}) > 1, \
        "identical pauses after every beat is the robotic failure"
    assert len({item.pace for item in planned}) > 1


def test_the_scale_ladder_comes_from_the_topic_when_it_names_one():
    """Forcing every subject onto a default ladder is how unrelated cosmic
    footage lands in a video about bread."""
    baked = script(5, visual_scales=["flour grain", "dough", "bubble", "jar",
                                     "bakery"])
    planned = story_timeline.plan(baked, CURIOSITY)
    assert {item.visual_scale for item in planned} <= {
        "flour grain", "dough", "bubble", "jar", "bakery"}


def test_a_beat_may_override_its_rung():
    one = script(5)
    one.beats[2].visual_scale = "cosmic"
    planned = story_timeline.plan(one, CURIOSITY)
    assert planned[2].visual_scale == "cosmic"


# --------------------------------------------------------------------------- #
# the clock is measured, not assumed
# --------------------------------------------------------------------------- #

def test_the_timeline_is_built_from_real_durations():
    """Planning a clock from intended lengths and rendering against real ones
    is how music peaks two seconds after the sentence it was lifting."""
    planned = story_timeline.plan(script(5), CURIOSITY)
    timeline = story_timeline.measure(planned, [4.0, 9.0, 3.0, 8.0, 5.0],
                                      CURIOSITY)
    assert timeline.total == 29.0
    assert [b.start for b in timeline.beats] == [0.0, 4.0, 13.0, 16.0, 24.0]
    assert timeline.beats[1].seconds == 9.0


def test_missing_durations_do_not_crash_the_clock():
    planned = story_timeline.plan(script(5), CURIOSITY)
    timeline = story_timeline.measure(planned, [4.0, 9.0], CURIOSITY)
    assert timeline.total == 13.0


def test_every_layer_peaks_on_the_same_beat():
    """The whole point of one clock."""
    planned = story_timeline.plan(script(7), CURIOSITY)
    timeline = story_timeline.measure(planned, [5.0] * 7, CURIOSITY)
    reveal = timeline.reveal()
    for field in ("narration_intensity", "visual_intensity",
                  "music_intensity", "caption_intensity"):
        peak = max(timeline.beats, key=lambda b: getattr(b, field))
        assert peak.index == reveal.index, field


def test_the_reveal_lands_in_the_last_half():
    planned = story_timeline.plan(script(7), CURIOSITY)
    timeline = story_timeline.measure(planned, [5.0] * 7, CURIOSITY)
    assert timeline.reveal_at() / timeline.total > 0.5


def test_reveal_level_is_full_from_the_pivot_onwards():
    planned = story_timeline.plan(script(7), CURIOSITY)
    timeline = story_timeline.measure(planned, [5.0] * 7, CURIOSITY)
    reveal = timeline.reveal()
    for item in timeline.beats:
        if item.index >= reveal.index:
            assert item.reveal_level == 1.0
        else:
            assert item.reveal_level < 1.0


def test_a_curve_has_a_point_at_every_boundary():
    planned = story_timeline.plan(script(5), CURIOSITY)
    timeline = story_timeline.measure(planned, [5.0] * 5, CURIOSITY)
    curve = timeline.curve("music_intensity")
    assert len(curve) == 10
    assert curve[0][0] == 0.0 and curve[-1][0] == timeline.total


def test_duration_fit_is_reported_not_enforced():
    """A story needing sixty-seven seconds is better at sixty-seven than cut
    to fit; the caller decides, but should know."""
    planned = story_timeline.plan(script(7), CURIOSITY)
    short = story_timeline.measure(planned, [2.0] * 7, CURIOSITY)
    fits, why = story_timeline.fits_duration(short, CURIOSITY)
    assert fits is False and "under" in why
    right = story_timeline.measure(planned, [8.5] * 7, CURIOSITY)
    assert story_timeline.fits_duration(right, CURIOSITY)[0] is True


# --------------------------------------------------------------------------- #
# sound effects are punctuation
# --------------------------------------------------------------------------- #

def test_effects_land_only_on_beats_that_earned_one():
    planned = story_timeline.plan(script(7), CURIOSITY)
    timeline = story_timeline.measure(planned, [5.0] * 7, CURIOSITY)
    events = timeline.sfx_events()
    assert 0 < len(events) < len(timeline.beats), \
        "a cue on every beat is texture, not punctuation"
    assert any(event["role"] == story_style.REVEAL for event in events)


def test_a_cue_leads_its_beat_rather_than_colliding_with_it():
    planned = story_timeline.plan(script(7), CURIOSITY)
    timeline = story_timeline.measure(planned, [5.0] * 7, CURIOSITY)
    for event in timeline.sfx_events():
        beat_start = timeline.beats[
            [b.role for b in timeline.beats].index(event["role"])].start
        assert event["at"] <= beat_start


def test_the_classic_style_produces_no_cues():
    planned = story_timeline.plan(script(5), CLASSIC)
    timeline = story_timeline.measure(planned, [5.0] * 5, CLASSIC)
    assert timeline.sfx_events() == []


# --------------------------------------------------------------------------- #
# the brief
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("opening", [
    "Today we're going to look at bridges.",
    "In this video, we explore the ocean.",
    "Have you ever wondered why?",
    "Did you know that salt dissolves?",
    "Scientists have discovered a new thing.",
])
def test_announced_openings_are_caught(opening):
    assert story_engine.hook_is_dead(opening)


def test_a_real_hook_is_not_flagged():
    assert not story_engine.hook_is_dead(
        "One gram of this changes what your brain does with light.")


def test_the_brief_names_every_beat_and_its_job():
    prompt = story_engine.build_prompt("bridges", CURIOSITY, 7)
    for role in ("HOOK", "MECHANISM", "ESCALATION", "REVEAL", "REFRAME"):
        assert role in prompt
    assert "MUST NOT CLOSE THE GAP" in prompt


def test_content_mode_changes_the_rules():
    factual = story_engine.content_rules("realistic")
    invented = story_engine.content_rules("fictional")
    speculative = story_engine.content_rules("speculative")
    assert "Never invent" in factual
    assert "Invent freely" in invented
    assert "possibility" in speculative
    assert factual != invented != speculative


def test_repair_notes_catch_a_flat_script():
    flat = _Script(title="t", hook="h", beats=[
        beat("Did you know the ocean is salty and blue today"),
        beat("The ocean is salty and blue and wide today"),
        beat("The ocean is salty and blue and cold today"),
    ])
    notes = story_engine.repair_notes(flat, CURIOSITY)
    assert any("dead" in note or "hook opens" in note for note in notes)
    assert any("same length" in note for note in notes), notes


# --------------------------------------------------------------------------- #
# the score has to be able to say no
# --------------------------------------------------------------------------- #

def test_a_weak_script_scores_below_a_strong_one():
    strong = _Script(
        title="t", hook="h", headline="One gram can rewrite a mood",
        visual_scales=["molecule", "tissue", "organ", "network", "landscape"],
        beats=[
            _Beat(narration="Swallow one gram and something in your head "
                            "changes.",
                  visual_query="mushroom macro", visual_scale="molecule",
                  emphasis=["changes"], must_show_subject="a mushroom"),
            _Beat(narration="There's a molecule inside. But it isn't the one "
                            "doing the work.",
                  visual_query="molecular animation", visual_scale="tissue",
                  visual_mode="conceptual", emphasis=["molecule"],
                  must_show_subject="a molecule"),
            _Beat(narration="Your liver rebuilds it into a shape that fits a "
                            "lock you already carry.",
                  visual_query="liver cells microscope", visual_scale="organ",
                  visual_mode="conceptual", emphasis=["rebuilds"],
                  must_show_subject="liver tissue"),
            _Beat(narration="Underneath, the network that keeps you feeling "
                            "like you goes quiet.",
                  visual_query="neural network animation",
                  visual_scale="network", visual_mode="conceptual",
                  emphasis=["quiet"], must_show_subject="neurons"),
            _Beat(narration="Nothing broke. Your head just rewired, briefly.",
                  visual_query="aerial forest dawn", visual_scale="landscape",
                  emphasis=["rewired"], must_show_subject="a forest"),
        ])
    weak = _Script(title="t", hook="h", beats=[
        _Beat(narration="Did you know the ocean is very salty indeed today?",
              visual_query="ocean"),
        _Beat(narration="The ocean is salty because of salt in the water.",
              visual_query="ocean"),
        _Beat(narration="The ocean is salty because of salt in the water.",
              visual_query="ocean"),
        _Beat(narration="Thanks for watching, that's how the ocean works.",
              visual_query="ocean"),
    ])
    good = story_quality.score(strong, CURIOSITY)
    bad = story_quality.score(weak, CURIOSITY)
    assert good.overall > bad.overall + 2.5
    assert story_quality.acceptable(good)
    assert not story_quality.acceptable(bad)


def test_the_score_names_what_is_wrong():
    weak = _Script(title="t", hook="h", beats=[
        _Beat(narration="Did you know the ocean is salty?", visual_query="ocean"),
        _Beat(narration="Thanks for watching everyone bye.", visual_query="ocean"),
    ])
    report = story_quality.score(weak, CURIOSITY)
    joined = " ".join(report.notes).lower()
    assert "dead phrase" in joined
    assert "sign-off" in joined
    assert report.scores["hookStrength"] < 5


def test_a_repeated_beat_scores_worse_than_one_that_advances():
    """The first version of this metric scored a well-written story BELOW one
    with two identical beats, because it treated low vocabulary overlap as a
    change of subject rather than as normal prose."""
    repeated = _Script(title="t", hook="h", beats=[
        _Beat(narration="The bridge deck begins to twist in the wind.",
              visual_query="bridge deck"),
        _Beat(narration="The bridge deck begins to twist in the wind.",
              visual_query="bridge span"),
        _Beat(narration="The bridge deck begins to twist in the wind again.",
              visual_query="bridge cables"),
    ])
    advancing = _Script(title="t", hook="h", beats=[
        _Beat(narration="The bridge deck begins to twist in the wind.",
              visual_query="bridge deck"),
        _Beat(narration="Steel cables absorb the motion and pass it along.",
              visual_query="steel cables"),
        _Beat(narration="Somewhere below, a damper turns that energy to heat.",
              visual_query="damper mechanism"),
    ])
    assert (story_quality.score(advancing, CURIOSITY).scores[
                "narrativeProgression"] >
            story_quality.score(repeated, CURIOSITY).scores[
                "narrativeProgression"])


def test_scoring_never_raises_on_a_broken_script():
    assert story_quality.score(_Script(title="", hook="", beats=[]),
                               CURIOSITY).overall == 0.0


# --------------------------------------------------------------------------- #
# length, which the first real render got badly wrong
# --------------------------------------------------------------------------- #

def test_the_word_target_predicts_the_style_duration():
    """The first cold-topic render came out at 22.5s against a 55-65s window,
    because the script was sized from the reference reel's 148 words a minute
    while the narrator actually delivers 193."""
    words = CURIOSITY.target_words()
    predicted = words / CURIOSITY.words_per_minute * 60 + CURIOSITY.pause_budget()
    assert CURIOSITY.minimum_seconds <= predicted <= CURIOSITY.maximum_seconds


def test_the_pause_budget_is_counted_as_real_seconds():
    """Sizing a script as though the whole duration were talking overshoots by
    several seconds on a seven-beat story."""
    assert CURIOSITY.pause_budget() > 2.5
    naive = CURIOSITY.target_seconds * CURIOSITY.words_per_minute / 60
    assert CURIOSITY.target_words() < naive


def test_the_brief_names_a_word_count_for_every_beat():
    """A range is read as its midpoint. "10 to 30 words a beat" produced seven
    beats of twenty-two and a rhythm score of 2.7 out of ten."""
    prompt = story_engine.build_prompt("x", CURIOSITY, 7)
    targets = CURIOSITY.beat_word_targets(7)
    for index, words in enumerate(targets, 1):
        assert f"BEAT {index} — " in prompt
        assert f"— {words} WORDS" in prompt
    assert "DELIBERATELY differ" in prompt


def test_the_per_beat_targets_sum_to_the_script_total():
    """Duration ranged 51-81s against a 55-65 window because nothing said what
    the SUM had to be. Seven counts that add up is a far tighter constraint
    than one total stated once."""
    for beats in range(5, 9):
        assert sum(CURIOSITY.beat_word_targets(beats)) == \
            CURIOSITY.target_words(), beats


def test_the_targets_vary_enough_to_be_heard():
    targets = CURIOSITY.beat_word_targets(7)
    mean = sum(targets) / len(targets)
    spread = (sum((n - mean) ** 2 for n in targets) / len(targets)) ** 0.5
    # The same threshold `repair_notes` and the quality score use for "this
    # will drone".
    assert spread / mean > 0.18, targets


def test_no_beat_target_breaks_the_style_bounds():
    """The first version pushed all the rounding error onto the longest beat
    and put 58 words in one the style caps at 40. The fix for a bound cannot
    break the same bound elsewhere."""
    low, high = CURIOSITY.words_per_beat
    for beats in range(3, 10):
        for count in CURIOSITY.beat_word_targets(beats):
            assert low <= count <= high, (beats, count)


def test_the_reveal_and_the_reframe_are_the_shortest_beats():
    """A turn stated in twenty words read slowly hits harder than the same
    turn in thirty-five, and a closing line has to be repeatable."""
    roles = story_style.plan_roles(CURIOSITY, 7)
    targets = dict(zip(roles, CURIOSITY.beat_word_targets(7)))
    assert targets[story_style.REFRAME] == min(targets.values())
    assert targets[story_style.REVEAL] < targets[story_style.MECHANISM]


def test_a_flat_script_is_caught_and_the_worst_beat_named():
    flat = _Script(title="t", hook="h", headline="a b c d e f",
                   beats=[beat(" ".join(["w"] * 22)) for _ in range(7)])
    notes = " ".join(story_engine.repair_notes(flat, CURIOSITY))
    assert "asked for" in notes and "beat " in notes
    assert "drone" in notes


def test_a_script_on_target_has_nothing_to_repair():
    targets = CURIOSITY.beat_word_targets(7)
    good = _Script(title="t", hook="h", headline="a b c d e f",
                   beats=[beat(" ".join(["w"] * n)) for n in targets])
    assert story_engine.repair_notes(good, CURIOSITY) == []


def test_the_classic_style_gets_an_even_split():
    """No roles means no rhythm shaping; the old behaviour is unchanged."""
    assert len(set(CLASSIC.beat_word_targets(5))) == 1


def test_a_short_script_is_flagged_for_a_retry():
    short = _Script(title="t", hook="h", headline="a b c d e f",
                    beats=[beat("four words only here"),
                           beat("another short beat of six words"),
                           beat("and a third one right here now")])
    notes = story_engine.repair_notes(short, CURIOSITY)
    assert any("of narration for a" in note for note in notes)


def test_the_cinematic_style_does_not_use_the_fast_delivery():
    """A style whose character is deep and unhurried cannot be delivered at
    eight per cent above the narrator's natural speed."""
    assert CURIOSITY.delivery == "documentary"
    assert CLASSIC.delivery == "energetic"

    import narration_provider
    assert (narration_provider.DELIVERY_SPEED["documentary"] <
            narration_provider.DELIVERY_SPEED["calm"] <
            narration_provider.DELIVERY_SPEED["energetic"])


def test_every_delivery_the_styles_name_actually_exists():
    import faceless_local
    import narration_provider
    for style in story_style.STYLES.values():
        assert style.delivery in faceless_local.VOICE_DELIVERIES, style.name
        assert style.delivery in narration_provider.DELIVERY_SPEED, style.name


def test_a_rate_limit_is_recognised_but_a_real_error_is_not():
    assert story_engine.is_rate_limited(RuntimeError("LLM server 429 ..."))
    assert story_engine.is_rate_limited(RuntimeError("tokens per day quota"))
    assert not story_engine.is_rate_limited(RuntimeError("connection refused"))
    assert not story_engine.is_rate_limited(ValueError("bad schema"))


def test_the_script_falls_back_to_gemini_on_a_quota_wall(monkeypatch):
    """The project always named Gemini as the fallback for the free-tier text
    provider; it was wired for the clip pipeline and never for scripts, so a
    daily ceiling stopped the tool making videos at all."""
    import faceless_local
    import llm_backend

    def refuse(*a, **k):
        raise RuntimeError("LLM server 429: tokens per day (TPD) exhausted")

    written = {}

    def gemini(prompt, schema, log=None):
        written["prompt"] = prompt
        return {"title": "t", "hook": "h", "headline": "a b c d e f",
                "beats": [{"narration": "one two three four five six seven",
                           "visual_query": "a thing moving"}] * 7}

    monkeypatch.setattr(llm_backend, "generate_json", refuse)
    monkeypatch.setattr(story_engine, "gemini_available", lambda: True)
    monkeypatch.setattr(story_engine, "write_with_gemini", gemini)
    result = faceless_local.write_script("x", 7, log=lambda m: None,
                                         style=CURIOSITY)
    assert len(result.beats) == 7
    assert "TOPIC: x" in written["prompt"]


def test_a_non_quota_failure_is_not_masked_by_the_fallback(monkeypatch):
    """A schema error or a dead connection is a real problem. Silently asking
    a different provider would hide it."""
    import faceless_local
    import llm_backend

    def broken(*a, **k):
        raise RuntimeError("connection refused")

    monkeypatch.setattr(llm_backend, "generate_json", broken)
    monkeypatch.setattr(story_engine, "gemini_available", lambda: True)
    monkeypatch.setattr(story_engine, "write_with_gemini",
                        lambda *a, **k: pytest.fail("should not have fallen back"))
    with pytest.raises(RuntimeError, match="connection refused"):
        faceless_local.write_script("x", 7, log=lambda m: None, style=CURIOSITY)


def test_the_fallback_pins_a_model_rather_than_an_alias():
    """gemini-flash-latest returned 503 'high demand' on the first real call -
    the same lesson scene_vision already learned and pinned for."""
    import inspect

    import scene_vision
    source = inspect.getsource(story_engine.write_with_gemini)
    assert "scene_vision.DEFAULT_MODEL" in source
    assert "latest" not in scene_vision.DEFAULT_MODEL


def test_the_documentary_delivery_slows_piper_too():
    """The paid provider and the local voice have to agree about what
    'unhurried' means, or a development render sounds nothing like a live
    one."""
    import faceless_local
    fast = faceless_local.VOICE_DELIVERIES["energetic"]
    slow = faceless_local.VOICE_DELIVERIES["documentary"]
    assert slow["length_scale"] > fast["length_scale"]
    assert slow["pause"] > fast["pause"]
