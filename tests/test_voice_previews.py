"""Listening to a voice must not cost what generating a video costs.

FIRST-PARTY TEST.

The sample text is fixed and identical for everyone, which is what makes this
almost free: the whole catalogue is one synthesis per voice, ever. These tests
exist to keep that property, because the obvious "improvements" - per-user
caching, configurable text - would quietly turn a one-off cost into a
per-request one.
"""

import os

import pytest

import deepgram_voices
import voice_previews


@pytest.fixture()
def previews(tmp_path, monkeypatch):
    monkeypatch.setenv("VOICE_PREVIEW_DIR", str(tmp_path))
    monkeypatch.setenv("VOICE_PREVIEWS_ENABLED", "true")
    monkeypatch.delenv("VOICE_PREVIEW_MAX_SYNTHESES", raising=False)

    calls = []

    def fake_request(text, model, speed, destination):
        calls.append((text, model))
        destination.write_bytes(b"RIFF" + b"\x00" * 4000)
        return {"ok": True}

    import narration_provider
    monkeypatch.setattr(narration_provider, "_request", fake_request)
    monkeypatch.setattr(narration_provider, "configured", lambda: True)
    return {"calls": calls, "dir": str(tmp_path)}


# --------------------------------------------------------------------------- #
# the economy
# --------------------------------------------------------------------------- #

def test_a_voice_is_synthesised_once_and_then_read_from_disk(previews):
    """The whole point. A second listener pays nothing."""
    first = voice_previews.get_or_create("aries")
    second = voice_previews.get_or_create("aries")
    assert first == second
    assert len(previews["calls"]) == 1


def test_the_sample_text_is_identical_for_every_voice(previews):
    for voice in ("aries", "apollo", "helena"):
        voice_previews.get_or_create(voice)
    texts = {text for text, _ in previews["calls"]}
    assert texts == {voice_previews.SAMPLE_TEXT}, \
        "varying the text would make every request a paid synthesis"


def test_each_voice_gets_its_own_file(previews):
    paths = {voice_previews.sample_path(v)
             for v in ("aries", "apollo", "helena")}
    assert len(paths) == 3


def test_the_whole_catalogue_costs_one_synthesis_each(previews):
    for voice in deepgram_voices.VOICES:
        voice_previews.get_or_create(voice)
    assert len(previews["calls"]) == len(deepgram_voices.VOICES)
    for voice in deepgram_voices.VOICES:
        voice_previews.get_or_create(voice)
    assert len(previews["calls"]) == len(deepgram_voices.VOICES)


def test_the_outgoing_request_uses_the_right_model(previews):
    voice_previews.get_or_create("apollo")
    assert previews["calls"][0][1] == "aura-2-apollo-en"


# --------------------------------------------------------------------------- #
# the separate budget
# --------------------------------------------------------------------------- #

def test_previews_have_their_own_ceiling(previews, monkeypatch):
    """A listener clicking through voices must never be the reason a creator
    cannot render."""
    monkeypatch.setenv("VOICE_PREVIEW_MAX_SYNTHESES", "2")
    voice_previews.get_or_create("aries")
    voice_previews.get_or_create("apollo")
    with pytest.raises(voice_previews.PreviewUnavailable) as caught:
        voice_previews.get_or_create("helena")
    assert "budget" in str(caught.value)


def test_an_already_cached_voice_is_served_past_the_ceiling(previews, monkeypatch):
    """The ceiling limits SYNTHESIS, not listening. A cached file costs
    nothing and refusing it would be pointless."""
    voice_previews.get_or_create("aries")
    monkeypatch.setenv("VOICE_PREVIEW_MAX_SYNTHESES", "1")
    assert voice_previews.get_or_create("aries")


def test_a_failed_synthesis_does_not_burn_the_allowance(previews, monkeypatch):
    import narration_provider

    def boom(*a, **k):
        raise RuntimeError("provider down")
    monkeypatch.setattr(narration_provider, "_request", boom)

    before = voice_previews.budget_remaining()
    with pytest.raises(voice_previews.PreviewUnavailable):
        voice_previews.get_or_create("aries")
    assert voice_previews.budget_remaining() == before


def test_a_failed_synthesis_leaves_no_partial_file(previews, monkeypatch):
    import narration_provider
    monkeypatch.setattr(narration_provider, "_request",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    with pytest.raises(voice_previews.PreviewUnavailable):
        voice_previews.get_or_create("aries")
    assert voice_previews.cached("aries") is None
    assert not [n for n in os.listdir(previews["dir"]) if n.endswith(".part")]


def test_the_ceiling_is_capped_in_code(monkeypatch):
    monkeypatch.setenv("VOICE_PREVIEW_MAX_SYNTHESES", "999999")
    assert voice_previews.max_syntheses() <= 400


# --------------------------------------------------------------------------- #
# cache identity
# --------------------------------------------------------------------------- #

def test_changing_the_sample_text_invalidates_the_cache(previews, monkeypatch):
    before = voice_previews.sample_path("aries")
    monkeypatch.setattr(voice_previews, "SAMPLE_TEXT", "something else")
    assert voice_previews.sample_path("aries") != before


def test_repointing_a_name_at_a_new_model_invalidates_it(previews, monkeypatch):
    """A catalogue edit must not serve the old recording under a new label."""
    before = voice_previews.sample_path("aries")
    monkeypatch.setitem(deepgram_voices.VOICES, "aries",
                        {**deepgram_voices.VOICES["aries"],
                         "model": "aura-2-somethingelse-en"})
    assert voice_previews.sample_path("aries") != before


def test_the_preview_cache_holds_no_customer_content():
    """Which is why it is shared while the narration cache is per-user: a
    fixed sentence in a public voice is not private to whoever asked first."""
    import inspect
    source = inspect.getsource(voice_previews.sample_path)
    assert "user" not in source.lower()


# --------------------------------------------------------------------------- #
# refusals
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("voice", ["nope", "", None, "aura-2-aries-en"])
def test_an_unknown_voice_is_refused(previews, voice):
    with pytest.raises(voice_previews.PreviewUnavailable) as caught:
        voice_previews.get_or_create(voice)
    assert "unknown_voice" in str(caught.value)


def test_previews_can_be_switched_off(previews, monkeypatch):
    monkeypatch.setenv("VOICE_PREVIEWS_ENABLED", "false")
    with pytest.raises(voice_previews.PreviewUnavailable):
        voice_previews.get_or_create("aries")


def test_no_provider_means_no_preview(previews, monkeypatch):
    import narration_provider
    monkeypatch.setattr(narration_provider, "configured", lambda: False)
    with pytest.raises(voice_previews.PreviewUnavailable) as caught:
        voice_previews.get_or_create("aries")
    assert "provider_not_configured" in str(caught.value)


# --------------------------------------------------------------------------- #
# the route
# --------------------------------------------------------------------------- #

def test_the_route_is_registered_and_allow_listed():
    import app as app_module
    import product_config
    paths = {getattr(r, "path", "") for r in app_module.app.routes}
    assert "/api/voices/{voice_id}/preview" in paths
    assert "GET /api/voices/{voice_id}/preview" in product_config.BETA_ALLOWED_ROUTES


def test_the_route_is_public_but_bounded():
    """Previews are deliberately playable before sign-in (the landing page
    offers them). That is only safe because each caller is rate-limited -
    by account when signed in, by client IP otherwise - and synthesis has a
    global ceiling, so an anonymous caller can never run up provider cost."""
    import inspect

    import api_beta
    import voice_previews
    source = inspect.getsource(api_beta.voice_preview)
    assert "auth=Depends(current_session)" in source
    assert "client_ip(request)" in source
    assert 'check_rate_limit("voice_preview", identifier)' in source
    assert "max_syntheses" in inspect.getsource(voice_previews)


def test_the_route_is_rate_limited():
    import inspect

    import api_beta
    assert 'check_rate_limit("voice_preview"' in \
        inspect.getsource(api_beta.voice_preview)


def test_the_route_charges_no_credits():
    import inspect

    import api_beta
    source = inspect.getsource(api_beta.voice_preview)
    for term in ("reserve", "credits_for", "entitlements"):
        assert term not in source


def test_the_counter_actually_increments(previews):
    """It did not. open("w") truncates before the read inside the block, so
    the count was permanently one and the ceiling could never be reached - a
    budget that silently did nothing."""
    before = voice_previews._syntheses()
    voice_previews._note_synthesis()
    voice_previews._note_synthesis()
    voice_previews._note_synthesis()
    assert voice_previews._syntheses() == before + 3
