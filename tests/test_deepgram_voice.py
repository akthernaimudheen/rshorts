"""Choosing a narrator, and getting the one you chose.

FIRST-PARTY TEST.

The interface used to offer Piper's bundled voices while paid narration used a
single hidden server-wide model. So the selector described a voice the public
beta never used, and the voice it did use was invisible - including in the
export.
"""

import pytest

import deepgram_voices
import faceless_local
import faceless_service as fs
import narration_provider


@pytest.fixture()
def paid(monkeypatch):
    monkeypatch.setenv("DEEPGRAM_API_KEY", "test-key")
    # validate_request checks script generation before it reaches the voice.
    monkeypatch.setenv("LLM_API_KEY", "configured-for-test")
    monkeypatch.delenv("VOICE_PROVIDER", raising=False)
    monkeypatch.delenv("DEEPGRAM_TTS_MODEL", raising=False)
    monkeypatch.delenv("DEEPGRAM_DEFAULT_VOICE", raising=False)


# --------------------------------------------------------------------------- #
# the catalogue
# --------------------------------------------------------------------------- #

def test_aries_is_the_default():
    assert deepgram_voices.default_voice() == "aries"
    assert deepgram_voices.catalogue()[0]["id"] == "aries"
    assert deepgram_voices.catalogue()[0]["default"] is True


@pytest.mark.parametrize("key,model", [
    ("aries", "aura-2-aries-en"),
    ("thalia", "aura-2-thalia-en"),
    ("andromeda", "aura-2-andromeda-en"),
    ("helena", "aura-2-helena-en"),
    ("apollo", "aura-2-apollo-en"),
])
def test_every_catalogue_voice_maps_to_a_verified_model(key, model):
    """Each id was confirmed against the live endpoint before being listed."""
    assert deepgram_voices.model_for(key) == model


def test_an_unknown_voice_resolves_to_nothing():
    """Not to a default. A caller that cannot resolve the voice a job asked
    for must fail visibly rather than narrate in a different one."""
    assert deepgram_voices.model_for("nope") is None
    assert deepgram_voices.normalise("nope") is None


def test_a_request_cannot_inject_a_provider_model_id():
    """The voice arrives from a request and is interpolated into a provider
    URL that bills per character."""
    for hostile in ("aura-2-anything-en", "../../etc/passwd", "aria; rm -rf /"):
        assert deepgram_voices.model_for(hostile) is None


def test_the_operator_default_must_be_a_real_voice(monkeypatch):
    """A typo must not leave new jobs with no narrator."""
    monkeypatch.setenv("DEEPGRAM_DEFAULT_VOICE", "not-a-voice")
    assert deepgram_voices.default_voice() == "aries"


def test_the_operator_can_move_the_default(monkeypatch):
    monkeypatch.setenv("DEEPGRAM_DEFAULT_VOICE", "apollo")
    assert deepgram_voices.default_voice() == "apollo"


# --------------------------------------------------------------------------- #
# the request reaches the provider with the chosen voice
# --------------------------------------------------------------------------- #

def test_the_chosen_voice_becomes_the_provider_model(paid):
    assert narration_provider.model("apollo") == "aura-2-apollo-en"


def test_an_unknown_voice_is_refused_before_any_spend(paid):
    with pytest.raises(narration_provider.NarrationUnavailable) as caught:
        narration_provider.model("nope")
    assert "voice_not_supported" in str(caught.value)


def test_no_voice_falls_back_to_the_operator_default(paid):
    """Jobs created before voice selection existed have no snapshot."""
    assert narration_provider.model(None) == "aura-2-aries-en"


def test_two_voices_do_not_share_a_cache_entry(paid):
    """The same line in two narrators is two different recordings."""
    a = narration_provider._key("hello", "aura-2-aries-en", 1.0)
    b = narration_provider._key("hello", "aura-2-apollo-en", 1.0)
    assert a != b


def test_speed_participates_in_the_cache_key(paid):
    assert narration_provider._key("hello", "aura-2-aries-en", 1.0) != \
        narration_provider._key("hello", "aura-2-aries-en", 1.08)


# --------------------------------------------------------------------------- #
# validation snapshots the voice
# --------------------------------------------------------------------------- #

def test_validation_snapshots_the_selected_voice(paid):
    clean = fs.validate_request(topic="triage", beats=4, voice="apollo")
    assert clean["providerVoice"] == "apollo"
    assert clean["providerVoiceModel"] == "aura-2-apollo-en"


def test_a_queued_job_keeps_its_voice_when_the_default_moves(paid, monkeypatch):
    """The snapshot is the point. A job sitting in the queue must not be
    re-voiced because an operator changed the default."""
    clean = fs.validate_request(topic="triage", beats=4, voice="helena")
    monkeypatch.setenv("DEEPGRAM_DEFAULT_VOICE", "apollo")
    assert clean["providerVoice"] == "helena"


def test_no_voice_given_uses_the_default(paid):
    clean = fs.validate_request(topic="triage", beats=4, voice="")
    assert clean["providerVoice"] == deepgram_voices.default_voice()


def test_an_invalid_voice_is_rejected_with_the_real_options(paid):
    with pytest.raises(fs.FacelessError) as caught:
        fs.validate_request(topic="triage", beats=4, voice="bogus")
    message = str(caught.value)
    assert "Aries" in message and "Apollo" in message


# --------------------------------------------------------------------------- #
# deepgram-only actually enforces
# --------------------------------------------------------------------------- #

def test_provider_required_reads_the_setting(monkeypatch):
    monkeypatch.setenv("VOICE_PROVIDER", "deepgram")
    assert narration_provider.provider_required() is True
    monkeypatch.setenv("VOICE_PROVIDER", "auto")
    assert narration_provider.provider_required() is False


def test_a_pinned_provider_failure_refuses_rather_than_substituting(
        paid, monkeypatch, tmp_path):
    """The whole point of the setting. A public beta that quietly narrates in
    a different voice has shipped a video the creator did not ask for."""
    monkeypatch.setenv("VOICE_PROVIDER", "deepgram")
    monkeypatch.setattr(narration_provider, "configured", lambda: True)

    def boom(*a, **k):
        raise narration_provider.NarrationUnavailable("budget_exhausted")
    monkeypatch.setattr(narration_provider, "generate", boom)

    class Beat:
        narration = "one line"

    with pytest.raises(faceless_local.NarrationRefused) as caught:
        faceless_local.synth_voice([Beat()], "amy", str(tmp_path),
                                   log=lambda *a: None,
                                   delivery="energetic",
                                   narration_context=object(),
                                   provider_voice="aries")
    assert caught.value.code == "budget_exhausted"


def test_the_refusal_message_is_actionable_and_mentions_credits(paid):
    message = faceless_local._narration_message("budget_exhausted")
    assert "credits have not been charged" in message
    assert "http" not in message, "a provider URL must not reach the creator"


@pytest.mark.parametrize("code", ["budget_exhausted", "job_character_limit",
                                  "voice_not_supported", "not_configured",
                                  "provider_cooldown", "something_new"])
def test_every_code_produces_a_sentence_not_a_code(code):
    message = faceless_local._narration_message(code)
    assert message and code not in message


def test_an_unpinned_provider_still_falls_back(paid, monkeypatch, tmp_path):
    """Local development is unchanged: only VOICE_PROVIDER=deepgram enforces."""
    monkeypatch.setenv("VOICE_PROVIDER", "auto")
    monkeypatch.setattr(narration_provider, "configured", lambda: True)
    monkeypatch.setattr(narration_provider, "generate",
                        lambda *a, **k: (_ for _ in ()).throw(
                            narration_provider.NarrationUnavailable("x")))

    class Beat:
        narration = "one line"

    # Falls through to the local voice, which is gated and will refuse for its
    # own reason - the point is that it does NOT raise NarrationRefused.
    with pytest.raises(Exception) as caught:
        faceless_local.synth_voice([Beat()], "amy", str(tmp_path),
                                   log=lambda *a: None, delivery="energetic",
                                   narration_context=object())
    assert not isinstance(caught.value, faceless_local.NarrationRefused)


# --------------------------------------------------------------------------- #
# what the interface and the export report
# --------------------------------------------------------------------------- #

def test_the_capability_offers_the_provider_catalogue(paid):
    capability = fs.describe_capability()
    assert capability["narrationProvider"] == "deepgram"
    assert capability["defaultVoice"] == "aries"
    assert [v["id"] for v in capability["voices"]] == \
        [v["id"] for v in deepgram_voices.catalogue()]


def test_the_local_catalogue_keeps_its_unavailability_reasons(monkeypatch):
    """An empty dropdown is not actionable; "set PIPER_ENABLED" is."""
    monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)
    monkeypatch.setattr(narration_provider, "configured", lambda: False)
    voices = fs.voice_catalogue()
    assert voices and all(v.get("localTestOnly") for v in voices)
    assert any(v.get("reason") for v in voices)


def test_the_export_records_what_actually_spoke():
    narration = [{"provider": "deepgram", "model": "aura-2-apollo-en"}]
    assert fs._spoken_voice_label(narration, "apollo", "amy") == "Apollo"


def test_a_local_fallback_is_not_reported_as_the_chosen_voice():
    """These are different facts and only one is what the listener hears."""
    narration = [{"provider": "piper", "model": "en_US-amy-medium"}]
    assert fs._spoken_voice_label(narration, "apollo", "amy") == "amy"


# --------------------------------------------------------------------------- #
# the snapshot has to survive into the job row
# --------------------------------------------------------------------------- #

def test_the_endpoint_persists_the_whole_validated_request():
    """Found on a real public job: the endpoint listed three fields by hand
    and silently dropped providerVoice, so the worker fell back to the
    operator default and the export reported the wrong narrator."""
    import inspect

    import api_beta
    source = inspect.getsource(api_beta)
    assert "params=dict(clean)" in source,         "hand-picking params drops any field added to validate_request"


def test_validated_keys_reach_the_job_params(paid):
    """Whatever validate_request returns must be storable as-is."""
    clean = fs.validate_request(topic="triage", beats=3, voice="apollo")
    import json
    stored = json.loads(json.dumps(dict(clean)))
    assert stored["providerVoice"] == "apollo"
    assert stored["providerVoiceModel"] == "aura-2-apollo-en"


def test_the_label_is_not_the_raw_model_id(paid):
    """A creator should see Aries, not aura-2-aries-en."""
    narration = [{"provider": "deepgram", "model": "aura-2-aries-en"}]
    assert fs._spoken_voice_label(narration, "aries", "amy") == "Aries"
