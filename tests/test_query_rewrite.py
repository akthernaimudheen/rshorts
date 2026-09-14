"""A failed search may be retried differently - not laxly, and not for longer.

FIRST-PARTY TEST.

Two things could go wrong here, and both would be invisible in a finished
video. The rewrite could quietly relax the requirement until something passes,
which is verification theatre with extra steps. Or it could buy a second
helping of candidate budget, in which case any improvement is just the
budget increase that was already tried and already rejected as a fix.

So most of these tests are about what the rewrite is NOT allowed to do.
"""

import pytest

import faceless_local
import query_rewrite
import scene_vision
import stock_media


NEED = scene_vision.MustShow(
    subject="a nurse and a patient",
    action="the nurse assessing the patient",
    setting="a hospital emergency department",
    forbidden=("airport terminal", "dental surgery"))


class _Reply:
    def __init__(self, queries, strategy="direct", note=""):
        self.queries = queries
        self.strategy = strategy
        self.note = note


@pytest.fixture()
def llm(monkeypatch):
    """A rewriter that answers with whatever the test puts in `reply`."""
    import llm_backend
    state = {"reply": _Reply([]), "prompts": []}

    def fake(prompt, schema, model=None):
        state["prompts"].append(prompt)
        reply = state["reply"]
        return ({"queries": list(reply.queries), "strategy": reply.strategy,
                 "note": reply.note}, None)

    monkeypatch.setattr(llm_backend, "generate_json", fake)
    monkeypatch.setattr(llm_backend, "active", lambda: True)
    monkeypatch.setenv("QUERY_REWRITE_ENABLED", "true")
    return state


# --------------------------------------------------------------------------- #
# the requirement is not negotiable
# --------------------------------------------------------------------------- #

def test_a_forbidden_substitution_is_discarded_not_obeyed(llm):
    """Without this the rewrite is just a channel for relaxing the contract
    one phrasing at a time, and the airport comes back."""
    llm["reply"] = _Reply(["busy airport terminal", "nurse checking patient"])
    result = query_rewrite.rewrite(NEED, ["triage nurse"], [], log=lambda m: None)
    assert result.queries == ["nurse checking patient"]


def test_forbidden_matching_ignores_word_order_and_case(llm):
    llm["reply"] = _Reply(["Terminal Airport wide shot"])
    result = query_rewrite.rewrite(NEED, [], [], log=lambda m: None)
    assert result.queries == []


def test_a_query_already_tried_is_discarded(llm):
    llm["reply"] = _Reply(["triage nurse", "hospital intake desk"])
    result = query_rewrite.rewrite(NEED, ["Triage Nurse"], [], log=lambda m: None)
    assert result.queries == ["hospital intake desk"]


def test_the_rewrite_does_not_repeat_itself(llm):
    llm["reply"] = _Reply(["hospital intake desk", "hospital intake desk"])
    result = query_rewrite.rewrite(NEED, [], [], log=lambda m: None)
    assert result.queries == ["hospital intake desk"]


@pytest.mark.parametrize("bad", [
    "",
    "nurse",
    "a nurse assessing a patient in a busy hospital emergency department at night",
])
def test_things_that_are_not_stock_queries_are_discarded(llm, bad):
    llm["reply"] = _Reply([bad])
    assert query_rewrite.rewrite(NEED, [], [], log=lambda m: None).queries == []


def test_an_empty_requirement_is_never_rewritten(llm):
    """Nothing to preserve means nothing to rewrite towards, and a rewrite
    with no constraints is just a second guess."""
    llm["reply"] = _Reply(["anything at all"])
    assert not query_rewrite.rewrite(scene_vision.MustShow(), ["x"], [])
    assert llm["prompts"] == []


# --------------------------------------------------------------------------- #
# it rewrites the search, never the script
# --------------------------------------------------------------------------- #

def test_the_result_carries_queries_and_nothing_that_could_become_script():
    fields = set(vars(query_rewrite.Rewrite()))
    assert fields == {"queries", "strategy", "note"}


def test_the_narration_is_passed_in_and_never_comes_back(llm):
    """The line is context for choosing a picture. If a rewrite could return
    narration, a scene with no footage could be 'fixed' by changing what the
    video claims - which is inventing facts to suit a stock library."""
    line = "Sepsis kills roughly eleven million people a year."
    llm["reply"] = _Reply(["hospital intake desk"], note="too specific")
    result = query_rewrite.rewrite(NEED, [], [], narration=line,
                                   log=lambda m: None)
    assert line in llm["prompts"][0]
    assert line not in " ".join(result.queries)
    assert line not in result.note


def test_the_caller_never_writes_back_to_the_beat():
    """A source check, because the failure it guards against would look
    completely normal in a rendered video."""
    import inspect
    source = inspect.getsource(faceless_local._one_shot)
    body = source.split("query_rewrite.rewrite", 1)[-1]
    assert "beat.narration =" not in body
    assert "setattr(beat" not in body


# --------------------------------------------------------------------------- #
# evidence
# --------------------------------------------------------------------------- #

def test_what_the_verifier_saw_is_given_to_the_rewriter(llm):
    """The whole reason this should beat looking harder: the pipeline already
    knows the query returns airports, and now says so."""
    llm["reply"] = _Reply(["hospital intake desk"])
    query_rewrite.rewrite(
        NEED, ["crowded hallway"],
        [query_rewrite.Rejection("crowded hallway",
                                 scene_vision.SETTING_MISMATCH,
                                 "a busy airport concourse")],
        log=lambda m: None)
    prompt = llm["prompts"][0]
    assert "crowded hallway" in prompt
    assert "a busy airport concourse" in prompt


def test_a_tried_query_with_no_rejection_still_appears(llm):
    llm["reply"] = _Reply(["hospital intake desk"])
    query_rewrite.rewrite(NEED, ["triage board stickers"], [],
                          log=lambda m: None)
    assert "triage board stickers" in llm["prompts"][0]


# --------------------------------------------------------------------------- #
# failure is silent and harmless
# --------------------------------------------------------------------------- #

def test_a_model_error_is_not_an_error(llm, monkeypatch):
    import llm_backend

    def boom(*a, **k):
        raise RuntimeError("upstream 503")
    monkeypatch.setattr(llm_backend, "generate_json", boom)
    assert query_rewrite.rewrite(NEED, ["x"], []) is query_rewrite.NOTHING


def test_no_llm_means_no_rewrite(llm, monkeypatch):
    import llm_backend
    monkeypatch.setattr(llm_backend, "active", lambda: False)
    assert not query_rewrite.rewrite(NEED, ["x"], [])


def test_rewriting_is_off_until_an_operator_turns_it_on(monkeypatch):
    """It changes which footage ships. Landing the code must not change
    production; the switch flips once the videos have been looked at."""
    monkeypatch.delenv("QUERY_REWRITE_ENABLED", raising=False)
    assert query_rewrite.enabled() is False


def test_with_rewriting_off_the_search_behaves_exactly_as_before(shot,
                                                                 monkeypatch):
    """No reserved budget, one search, no model call."""
    monkeypatch.delenv("QUERY_REWRITE_ENABLED", raising=False)
    shot["results"].append(_clip("triage board stickers", review=True))
    _run(shot)
    assert len(shot["calls"]) == 1
    assert shot["calls"][0]["budget"] == scene_vision.max_candidates()


def test_rewriting_can_be_switched_off(llm, monkeypatch):
    monkeypatch.setenv("QUERY_REWRITE_ENABLED", "false")
    llm["reply"] = _Reply(["hospital intake desk"])
    assert not query_rewrite.rewrite(NEED, ["x"], [])
    assert llm["prompts"] == []


def test_an_unknown_strategy_falls_back_to_direct(llm):
    llm["reply"] = _Reply(["hospital intake desk"], strategy="creative")
    assert query_rewrite.rewrite(NEED, [], [],
                                 log=lambda m: None).strategy == "direct"


# --------------------------------------------------------------------------- #
# the budget is SHARED, not doubled
# --------------------------------------------------------------------------- #

class _Beat:
    narration = "Triage decides who is seen first."
    visual_query = "triage board stickers"
    must_show_subject = NEED.subject
    must_show_action = NEED.action
    must_show_setting = NEED.setting
    forbidden_substitutions = list(NEED.forbidden)

    def visual_queries(self):
        return ["triage board stickers", "hospital corridor", "hospital"]


def _clip(query, *, review, extra=None):
    # Mirrors what the real `stock_media.fetch` returns. A verified pick is
    # stamped `candidateState=vision_verified, verified=True`; an unchecked one
    # `candidateState=fallback_unverified, verified=False, fallback=True`.
    #
    # This fixture used to signal verification only through `needsReview`.
    # `_one_shot` now reads `candidateState`/`verificationStatus` - which is
    # what production fetch has always stamped - so a fixture speaking only the
    # older field made a genuinely verified rewrite look unverified, and these
    # tests failed while production behaved correctly.
    verified = not review
    provenance = {"query": query, "provider": "pexels", "asset_id": query,
                  "needsReview": review, "match": "exact",
                  "candidateState": (stock_media.STATE_VISION_VERIFIED if verified
                                     else stock_media.STATE_FALLBACK_UNVERIFIED),
                  "verificationStatus": ("verified" if verified
                                         else "unverified_not_inspected"),
                  "verified": verified, "fallback": not verified}
    provenance.update(extra or {})
    return (f"/tmp/{query}.mp4", provenance, "network")


@pytest.fixture()
def shot(monkeypatch, llm, tmp_path):
    """Records every fetch, and spends the budget each one is handed."""
    monkeypatch.setenv("SCENE_VISION_ENABLED", "true")
    monkeypatch.setenv("SCENE_VISION_MAX_CANDIDATES", "6")
    calls = []
    results = []

    def fake_fetch(queries, seconds, cache, log=print, exclude=None,
                   inspect=None, inspect_budget=0, **kwargs):
        calls.append({"queries": list(queries), "budget": inspect_budget})
        # Spend it, the way a real failing search does.
        for _ in range(inspect_budget if inspect else 0):
            inspect(f"/tmp/{queries[0]}.mp4", {"query": queries[0]})
        return results.pop(0) if results else None

    monkeypatch.setattr(stock_media, "fetch", fake_fetch)
    monkeypatch.setattr(faceless_local, "_gradient_card",
                        lambda *a, **k: None)
    monkeypatch.setattr(
        scene_vision, "verify",
        lambda *a, **k: scene_vision.Verdict(
            state=scene_vision.REJECTED, reason=scene_vision.SETTING_MISMATCH,
            detail="a busy airport concourse"))
    return {"calls": calls, "results": results, "dir": str(tmp_path)}


def _run(shot, log=lambda m: None):
    return faceless_local._one_shot(_Beat(), 3.0, _Beat().visual_queries(),
                                    set(), shot["dir"], 0, 0, 1, log)


def test_both_searches_together_spend_one_shots_budget(shot, llm):
    """Not two. Raising the candidate budget was tried first and barely moved
    the unresolved rate - if the rewrite quietly restored that increase, any
    improvement here would be the increase, not the rewrite."""
    llm["reply"] = _Reply(["hospital intake desk", "nurse checking patient"])
    shot["results"].extend([_clip("triage board stickers", review=True),
                            _clip("hospital intake desk", review=True)])
    _run(shot)
    assert len(shot["calls"]) == 2
    assert sum(c["budget"] for c in shot["calls"]) == scene_vision.max_candidates()


def test_the_second_search_uses_the_rewritten_queries(shot, llm):
    llm["reply"] = _Reply(["hospital intake desk", "nurse checking patient"])
    shot["results"].extend([_clip("triage board stickers", review=True),
                            _clip("hospital intake desk", review=False)])
    _run(shot)
    assert shot["calls"][1]["queries"] == ["hospital intake desk",
                                           "nurse checking patient"]


def test_exactly_one_rewrite_per_shot(shot, llm):
    """A second rewrite would be guessing against the same evidence, and it
    costs a model call on every shot that fails."""
    llm["reply"] = _Reply(["hospital intake desk"])
    shot["results"].extend([_clip("a", review=True), _clip("b", review=True)])
    _run(shot)
    assert len(shot["calls"]) == 2
    assert query_rewrite.MAX_REWRITES_PER_SHOT == 1


def test_a_resolved_search_is_not_rewritten(shot, llm):
    llm["reply"] = _Reply(["hospital intake desk"])
    shot["results"].append(_clip("triage board stickers", review=False))
    _run(shot)
    assert len(shot["calls"]) == 1
    assert llm["prompts"] == []


def test_nothing_is_reserved_when_no_rewrite_could_happen(shot, llm,
                                                          monkeypatch):
    """Holding budget back would be a pure loss if there is nobody to spend
    it - the first search would simply look at fewer candidates."""
    monkeypatch.setenv("QUERY_REWRITE_ENABLED", "false")
    shot["results"].append(_clip("triage board stickers", review=True))
    _run(shot)
    assert shot["calls"][0]["budget"] == scene_vision.max_candidates()


# --------------------------------------------------------------------------- #
# which result wins
# --------------------------------------------------------------------------- #

def test_a_verified_rewrite_replaces_an_unresolved_original(shot, llm):
    llm["reply"] = _Reply(["hospital intake desk"])
    shot["results"].extend([_clip("triage board stickers", review=True),
                            _clip("hospital intake desk", review=False)])
    entry = _run(shot)
    assert entry["provenance"]["query"] == "hospital intake desk"
    assert entry["provenance"]["rewritten"] is True


def test_an_unverified_rewrite_does_not_displace_the_original(shot, llm):
    """Swapping one unverified clip for another is not an improvement; it just
    makes the rewrite look like it accomplished something."""
    llm["reply"] = _Reply(["hospital intake desk"])
    shot["results"].extend([_clip("triage board stickers", review=True),
                            _clip("hospital intake desk", review=True)])
    entry = _run(shot)
    assert entry["provenance"]["query"] == "triage board stickers"
    assert not entry["provenance"].get("rewritten")


def test_an_unverified_rewrite_is_never_shipped_as_footage(shot, llm):
    """POLICY CHANGED. This test used to be "an unverified rewrite still beats
    nothing at all": when the original search found nothing, an unchecked
    rewrite shipped with a review flag.

    The product now refuses to ship unverified stock at all. With inspection on,
    `_one_shot` still CHOOSES the rewrite, then safe fallback declines it and
    hands the shot to the fallback engine. Footage nobody confirmed matches the
    narration is exactly the "semantically ridiculous" failure the product is
    meant to prevent, so the unchecked clip must not be what renders - and the
    shot must stay visibly unresolved rather than be presented as solved.
    """
    llm["reply"] = _Reply(["hospital intake desk"])
    shot["results"].extend([None, _clip("hospital intake desk", review=True)])
    prov = _run(shot)["provenance"]

    # The unchecked stock clip is not what renders...
    assert not (prov.get("provider") == "pexels"
                and prov.get("asset_id") == "hospital intake desk"), (
        "an unverified rewrite was shipped as footage")
    assert not prov.get("rewritten")
    # ...and the shot is honestly marked as unresolved, not passed off as done.
    assert prov["verified"] is False
    assert prov["needsReview"] is True
    assert prov["candidateState"] == stock_media.STATE_FALLBACK_UNVERIFIED


def test_an_unresolved_shot_stays_marked_after_a_rewrite(shot, llm):
    """A rewrite is another attempt, not a lower bar."""
    llm["reply"] = _Reply(["hospital intake desk"])
    shot["results"].extend([_clip("a", review=True), _clip("b", review=True)])
    assert _run(shot)["provenance"]["needsReview"] is True


# --------------------------------------------------------------------------- #
# illustrations are labelled, not passed off as footage
# --------------------------------------------------------------------------- #

def test_an_illustration_says_so(shot, llm):
    llm["reply"] = _Reply(["animated medical diagram"], strategy="illustration",
                          note="this cannot be filmed")
    shot["results"].extend([_clip("triage board stickers", review=True),
                            _clip("animated medical diagram", review=False)])
    credit = _run(shot)["provenance"]
    assert credit["illustration"] is True
    assert credit["rewriteStrategy"] == "illustration"
    assert "illustration" in credit["reviewReason"]


def test_a_direct_rewrite_is_not_labelled_an_illustration(shot, llm):
    llm["reply"] = _Reply(["hospital intake desk"])
    shot["results"].extend([_clip("a", review=True),
                            _clip("hospital intake desk", review=False)])
    assert not _run(shot)["provenance"].get("illustration")


def test_a_sequence_strategy_is_recorded(shot, llm):
    llm["reply"] = _Reply(["hands moving sticky notes", "wall of sticky notes"],
                          strategy="sequence")
    shot["results"].extend([_clip("a", review=True),
                            _clip("hands moving sticky notes", review=False)])
    assert _run(shot)["provenance"]["rewriteStrategy"] == "sequence"


# --------------------------------------------------------------------------- #
# one rewrite per requirement, not per shot
# --------------------------------------------------------------------------- #

def test_shots_of_one_beat_share_a_single_rewrite(llm):
    """A real run paid for two near-identical rewrites on the beat that needed
    rewriting most, because both its shots asked the same question."""
    llm["reply"] = _Reply(["hospital intake desk"])
    memo = {}
    first = query_rewrite.rewrite(NEED, ["a"], [], memo=memo, log=lambda m: None)
    second = query_rewrite.rewrite(NEED, ["b"], [], memo=memo, log=lambda m: None)
    assert first.queries == second.queries
    assert len(llm["prompts"]) == 1


def test_a_different_requirement_gets_its_own_rewrite(llm):
    llm["reply"] = _Reply(["hospital intake desk"])
    memo = {}
    query_rewrite.rewrite(NEED, [], [], memo=memo, log=lambda m: None)
    other = scene_vision.MustShow(subject="an ambulance", action="arriving",
                                  setting="a hospital entrance")
    query_rewrite.rewrite(other, [], [], memo=memo, log=lambda m: None)
    assert len(llm["prompts"]) == 2


def test_an_empty_answer_is_remembered_too(llm):
    """Otherwise every shot of the beat re-asks a question that was already
    answered with nothing."""
    llm["reply"] = _Reply([])
    memo = {}
    query_rewrite.rewrite(NEED, [], [], memo=memo, log=lambda m: None)
    query_rewrite.rewrite(NEED, [], [], memo=memo, log=lambda m: None)
    assert len(llm["prompts"]) == 1


def test_shots_sharing_a_rewrite_still_get_different_clips(shot, llm):
    """Sharing the rewritten QUERY is fine; sharing the footage is not. The
    exclusion set the caller already keeps is what separates the two."""
    import inspect
    source = inspect.getsource(faceless_local._one_shot)
    second_search = source.split("attempt.queries", 1)[-1]
    assert "exclude=used" in second_search
