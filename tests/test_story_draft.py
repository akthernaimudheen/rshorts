"""A story a creator reads and changes before paying for it.

FIRST-PARTY TEST.

The failure this whole step exists to prevent: the script used to be written
INSIDE the render, so the first time anybody saw the story was after the
narration had been bought, the footage fetched and the credits spent. A story
that opened badly cost exactly as much as a good one.

These tests hold the three properties that make the draft step worth having,
and the two that make it safe:

  * a new draft is cinematic, and a job with no style recorded is still classic
  * an approved story is the one that renders - the render does not rewrite it
  * editing one beat invalidates that beat, and only that beat
  * drafting reserves no credits
  * the scene checker's own requirements cannot be edited from the client
"""

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from starlette.testclient import TestClient

import accounts
import api_deps
import api_security
import db as dbmod
import faceless_service
import recovery_mail
import storage
import story_draft
import story_style

GOOD_PASSWORD = "correct-horse-battery-staple"


def _provider(monkeypatch):
    """A configured script provider and a permitted local voice.

    The shared conftest strips every provider credential, which is right - a
    test must never reach a real one - but validate_request refuses before it
    reaches anything when the script provider is unconfigured. Declaring one
    here is what puts the test past that gate; no call is made.
    """
    monkeypatch.setenv("LLM_API_KEY", "configured")
    monkeypatch.setenv("PIPER_ENABLED", "true")


# --------------------------------------------------------------------------- #
# a story, without a provider
# --------------------------------------------------------------------------- #

def _script(beats=5, prefix="Beat"):
    """A valid script, built directly rather than asked for.

    No provider call: what is under test is what happens to a story after it
    exists, and a test that needed the free tier to be up would be a test that
    fails for reasons that have nothing to do with the code.
    """
    import faceless_local
    return faceless_local._Script.model_validate({
        "title": "Why ice floats",
        "hook": "Ice should sink",
        "story_context": "the physics of water in everyday settings",
        "headline": "The one substance that breaks its own rule",
        "retention_line": "",
        "content_mode": "realistic",
        "visual_scales": ["macro", "hand", "room", "landscape"],
        "hook_archetype": "apparent_contradiction",
        "beats": [{
            "narration": f"{prefix} number {index} says something true.",
            "visual_query": f"query {index}",
            "visual_alternatives": [f"wider {index}", f"widest {index}"],
            "must_show_subject": f"subject {index}",
            "must_show_action": f"action {index}",
            "must_show_setting": f"setting {index}",
            "forbidden_substitutions": [f"wrong {index}"],
            "visual_scale": "macro",
            "visual_mode": "literal",
            "emphasis": ["true"],
        } for index in range(1, beats + 1)],
    })


# --------------------------------------------------------------------------- #
# which style a video gets
# --------------------------------------------------------------------------- #

def test_a_new_draft_starts_cinematic():
    assert story_style.NEW_DRAFT_STYLE == "cinematic_curiosity"
    assert (faceless_service.describe_capability()["defaultStyle"]
            == "cinematic_curiosity")


def test_a_job_with_no_style_recorded_is_still_classic():
    """Every job made before styles existed is such a row, and every one of
    them was classic. Moving this would re-render old work as something its
    creator never asked for."""
    assert story_style.DEFAULT_STYLE == "classic"
    assert story_style.get("").name == "classic"
    assert story_style.get(None).name == "classic"


def test_classic_stays_selectable():
    ids = {entry["id"] for entry in faceless_service.describe_capability()["styles"]}
    assert {"classic", "cinematic_curiosity"} <= ids


def test_an_explicit_style_survives_validation(monkeypatch):
    _provider(monkeypatch)
    for name in ("classic", "cinematic_curiosity"):
        clean = faceless_service.validate_request(
            topic="why ice floats", beats=5, voice="amy", style=name)
        assert clean["style"] == name


# --------------------------------------------------------------------------- #
# the package a client is given
# --------------------------------------------------------------------------- #

def test_the_package_names_each_beat_s_narrative_role():
    """A creator editing beat five needs to know it is the reveal."""
    style = story_style.get("cinematic_curiosity")
    body = story_draft.package(_script(7), style)
    roles = [beat["role"] for beat in body["beats"]]
    assert roles[0] == "hook"
    assert roles[-1] == "reframe"
    assert body["beats"][0]["roleLabel"] == "Hook"


def test_the_package_carries_the_score_and_its_reasons():
    """Regenerate with no explanation is a slot machine."""
    body = story_draft.package(_script(), story_style.get("cinematic_curiosity"))
    assert isinstance(body["quality"]["overall"], float)
    assert "hookStrength" in body["quality"]["scores"]


def test_the_package_never_exposes_the_scene_checker_s_requirements():
    """`must_show_setting` and `forbidden_substitutions` are the verifier's
    contract with itself. Showing them invites editing them, and a creator who
    can edit the forbidden list can open the scene gate from outside."""
    body = story_draft.package(_script(), story_style.get("cinematic_curiosity"))
    text = repr(body)
    for leaked in ("must_show", "forbidden", "subject 1", "setting 1",
                   "wrong 1"):
        assert leaked not in text


# --------------------------------------------------------------------------- #
# editing
# --------------------------------------------------------------------------- #

def test_editing_one_beat_invalidates_that_beat_only():
    """A typo fix in beat two must not send beats one and three back through
    retrieval."""
    original = _script(5)
    edited, stale = story_draft.restore(
        {"beats": [{"index": 1, "narration": "A completely different line."}]},
        original)
    assert stale == [2]
    assert edited.beats[1].narration == "A completely different line."
    assert edited.beats[0].narration == _script(5).beats[0].narration


def test_changing_the_visual_intent_also_invalidates_the_beat():
    _, stale = story_draft.restore(
        {"beats": [{"index": 3, "visualIntent": "somewhere else entirely"}]},
        _script(5))
    assert stale == [4]


def test_an_untouched_draft_invalidates_nothing():
    original = _script(5)
    same = [{"index": index, "narration": beat.narration,
             "visualIntent": beat.visual_query}
            for index, beat in enumerate(original.beats)]
    _, stale = story_draft.restore({"beats": same}, original)
    assert stale == []


def test_an_edit_cannot_reach_the_scene_checker_s_requirements():
    """The security property. These fields are absent from the request model,
    and `restore` reads them from the server's own copy - so even a request
    that names them changes nothing."""
    edited, _ = story_draft.restore({
        "beats": [{"index": 0, "narration": "New words.",
                   "must_show_setting": "", "forbidden_substitutions": [],
                   "must_show_subject": ""}],
        "storyContext": "",
    }, _script(5))
    assert edited.beats[0].must_show_setting == "setting 1"
    assert edited.beats[0].forbidden_substitutions == ["wrong 1"]
    assert edited.story_context == "the physics of water in everyday settings"


def test_narration_length_is_clamped():
    """An edited line is read aloud by a metered provider. "The user wrote it"
    is a reason to accept the content, not to skip the length check."""
    edited, _ = story_draft.restore(
        {"beats": [{"index": 0, "narration": "word " * 5000}]}, _script(5))
    assert len(edited.beats[0].narration) <= story_draft.MAX_BEAT_CHARS


def test_an_emptied_beat_keeps_its_original_line():
    """Recoverable beats refusing the whole draft over one cleared field."""
    edited, stale = story_draft.restore(
        {"beats": [{"index": 0, "narration": "   "}]}, _script(5))
    assert edited.beats[0].narration == _script(5).beats[0].narration
    assert stale == []


def test_the_notice_says_which_scenes_changed_and_what_happens():
    notice = story_draft.stale_notice([2, 5])
    assert "2, 5" in notice
    assert "checked again" in notice
    assert story_draft.stale_notice([]) == ""


# --------------------------------------------------------------------------- #
# the render uses the story that was approved
# --------------------------------------------------------------------------- #

def test_an_approved_story_sets_the_beat_count_and_therefore_the_price(monkeypatch):
    """Taking the requested number instead would let a seven-beat story be
    charged as three."""
    _provider(monkeypatch)
    clean = faceless_service.validate_request(
        topic="why ice floats", beats=3, voice="amy",
        style="cinematic_curiosity", script=_script(7).model_dump())
    assert clean["beats"] == 7
    assert faceless_service.credits_for(clean["beats"]) == \
        faceless_service.credits_for(7)


def test_the_render_does_not_rewrite_an_approved_story():
    """The whole point of the draft step. If `run` called the script writer
    when a story was already approved, a creator would receive a video they
    had never read."""
    import inspect
    source = inspect.getsource(faceless_service.run)
    assert 'approved = params.get("script")' in source
    # The writer call must sit in the else branch, not before the check.
    approved_at = source.index('approved = params.get("script")')
    writer_at = source.index("faceless_local.write_script")
    assert approved_at < writer_at


def test_edited_beats_are_recorded_on_the_job(monkeypatch):
    _provider(monkeypatch)
    clean = faceless_service.validate_request(
        topic="why ice floats", beats=5, voice="amy",
        style="cinematic_curiosity", script=_script(5).model_dump(),
        stale_beats=[3, 1, 3])
    assert clean["staleBeats"] == [1, 3]


# --------------------------------------------------------------------------- #
# over the real API
# --------------------------------------------------------------------------- #

@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    api_security.reset_rate_limits_for_tests()
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path/'draft.sqlite3'}",
                           future=True,
                           connect_args={"check_same_thread": False})
    dbmod.Base.metadata.create_all(engine)
    Maker = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    storage.reset_backend_for_tests(
        storage.LocalFilesystemBackend(root=str(tmp_path / "store")))

    import app as app_module

    def override_db():
        session = Maker()
        try:
            yield session
        finally:
            session.close()

    app_module.app.dependency_overrides[api_deps.get_db] = override_db
    try:
        yield {"Maker": Maker, "app": app_module.app}
    finally:
        app_module.app.dependency_overrides.clear()
        storage.reset_backend_for_tests(None)


def _signup(env, email="creator@example.com", credits=100):
    with env["Maker"]() as session:
        _, code = accounts.create_invitation(session, email=email,
                                             initial_credits=credits)
        session.commit()
    client = TestClient(env["app"])
    assert client.post("/api/auth/register", json={
        "email": email, "password": GOOD_PASSWORD,
        "invitation_code": code}).status_code == 200
    token = recovery_mail.test_outbox[(email, "verify")]
    assert client.post("/api/auth/verify-email",
                       json={"token": token}).status_code == 200
    reply = client.post("/api/auth/login",
                        json={"email": email, "password": GOOD_PASSWORD})
    assert reply.status_code == 200, reply.text
    client.headers.update({"X-CSRF-Token": reply.json()["csrfToken"]})
    return client


def _plant(env, client, beats=5, style="cinematic_curiosity"):
    """A draft in the table, without asking a provider for one."""
    from db import StoryDraft, User
    with env["Maker"]() as session:
        user = session.execute(select(User)).scalars().first()
        draft = StoryDraft(user_id=user.id, topic="why ice floats",
                           style=style, content_mode="realistic",
                           beats=beats, revision=1,
                           script=_script(beats).model_dump(), stale_beats=[])
        session.add(draft)
        session.commit()
        return str(draft.id)


def test_drafting_is_refused_to_anonymous_callers(env):
    # A uuid-shaped id, because the route allow-list collapses identifier
    # segments by shape: a three-letter one is not an id and never reaches the
    # route, so the test would pass for the wrong reason.
    made_up = "3f1b7c8e-0a4d-4c2a-9b61-2e5d8f0a1c33"
    anon = TestClient(env["app"])
    for method, path in (("POST", "/api/faceless/story"),
                         ("GET", f"/api/faceless/story/{made_up}"),
                         ("PATCH", f"/api/faceless/story/{made_up}")):
        reply = anon.request(method, path, json={})
        assert reply.status_code in (401, 403), (method, path, reply.text)


def test_a_draft_belongs_to_one_account(env):
    owner = _signup(env, "owner@example.com")
    draft_id = _plant(env, owner)
    stranger = _signup(env, "stranger@example.com")
    # 404, not 403: a stranger learns nothing about whether it exists.
    assert stranger.get(f"/api/faceless/story/{draft_id}").status_code == 404
    assert stranger.patch(f"/api/faceless/story/{draft_id}",
                          json={"beats": []}).status_code == 404


def test_reading_a_draft_reserves_no_credits(env):
    client = _signup(env, "reader@example.com")
    before = client.get("/api/entitlements").json()["creditsRemaining"]
    draft_id = _plant(env, client)
    assert client.get(f"/api/faceless/story/{draft_id}").status_code == 200
    client.patch(f"/api/faceless/story/{draft_id}",
                 json={"beats": [{"index": 0, "narration": "Reworded."}]})
    after = client.get("/api/entitlements").json()["creditsRemaining"]
    assert after == before


def test_editing_over_the_api_reports_which_scenes_need_checking_again(env):
    client = _signup(env, "editor@example.com")
    draft_id = _plant(env, client)
    reply = client.patch(f"/api/faceless/story/{draft_id}",
                         json={"beats": [{"index": 1,
                                          "narration": "Something new."}]})
    assert reply.status_code == 200, reply.text
    story = reply.json()["story"]
    assert story["staleBeats"] == [2]
    assert "2" in story["staleNotice"]
    assert story["revision"] == 2


def test_the_edit_route_refuses_the_verifier_s_own_fields(env):
    """FastAPI's model ignores unknown keys; this proves the stored story is
    unchanged by them rather than merely that the request was accepted."""
    client = _signup(env, "sneaky@example.com")
    draft_id = _plant(env, client)
    reply = client.patch(f"/api/faceless/story/{draft_id}", json={
        "beats": [{"index": 0, "narration": "New words.",
                   "must_show_setting": "", "forbidden_substitutions": []}]})
    assert reply.status_code == 200, reply.text
    from db import StoryDraft
    with env["Maker"]() as session:
        stored = session.get(StoryDraft, draft_id)
    beat = stored.script["beats"][0]
    assert beat["must_show_setting"] == "setting 1"
    assert beat["forbidden_substitutions"] == ["wrong 1"]


def test_rendering_an_approved_draft_puts_that_exact_story_on_the_job(env,
                                                                     monkeypatch):
    _provider(monkeypatch)
    client = _signup(env, "render@example.com")
    draft_id = _plant(env, client, beats=6)
    reply = client.post("/api/faceless/generate", json={
        "topic": "why ice floats", "beats": 3, "voice": "amy",
        "style": "classic", "draft_id": draft_id})
    assert reply.status_code == 200, reply.text

    from db import Job
    with env["Maker"]() as session:
        job = session.execute(select(Job)).scalars().one()
    # The draft's story, the draft's style, and the draft's beat count -
    # not the three, "classic" the request asked for.
    assert job.params["beats"] == 6
    assert job.params["style"] == "cinematic_curiosity"
    assert len(job.params["script"]["beats"]) == 6


def test_a_stranger_s_draft_cannot_be_rendered(env, monkeypatch):
    _provider(monkeypatch)
    owner = _signup(env, "owner2@example.com")
    draft_id = _plant(env, owner)
    stranger = _signup(env, "stranger2@example.com")
    reply = stranger.post("/api/faceless/generate", json={
        "topic": "why ice floats", "beats": 5, "voice": "amy",
        "draft_id": draft_id})
    assert reply.status_code == 404


def test_a_render_without_a_draft_still_works(env, monkeypatch):
    """The old one-shot path. Existing clients send no draft id and must keep
    working exactly as they did."""
    _provider(monkeypatch)
    client = _signup(env, "legacy@example.com")
    reply = client.post("/api/faceless/generate", json={
        "topic": "why ice floats", "beats": 4, "voice": "amy"})
    assert reply.status_code == 200, reply.text
    from db import Job
    with env["Maker"]() as session:
        job = session.execute(select(Job)).scalars().one()
    assert job.params["beats"] == 4
    assert "script" not in job.params
    # No style sent, so the job records the fallback and renders as before.
    assert job.params["style"] == "classic"


# --------------------------------------------------------------------------- #
# the story controls
# --------------------------------------------------------------------------- #

def test_every_offered_direction_has_an_instruction_behind_it():
    import story_engine
    for name in story_draft.DIRECTIONS:
        assert story_engine.direction_note(name), name


def test_an_unknown_direction_changes_nothing():
    import story_engine
    style = story_style.get("cinematic_curiosity")
    plain = story_engine.build_prompt("ice", style, 5)
    assert story_engine.build_prompt("ice", style, 5, direction="") == plain
    assert story_engine.build_prompt("ice", style, 5,
                                     direction="do whatever") == plain


def test_a_direction_appears_in_the_brief():
    import story_engine
    style = story_style.get("cinematic_curiosity")
    prompt = story_engine.build_prompt("ice", style, 5,
                                       direction="stronger_hook")
    assert "REVISION" in prompt


def test_no_direction_licenses_inventing_facts():
    """"More suspenseful" is an instruction about ordering and withholding.
    A story that needs an invented fact is the wrong story."""
    import story_engine
    assert "no fact may change" in story_engine.DIRECTIONS["more_suspense"]
    for text in story_engine.DIRECTIONS.values():
        assert "invent" not in text.lower() or "not" in text.lower()


def test_the_classic_path_ignores_a_direction():
    """The classic prompt has no revision section, and bolting one on would
    change output for every existing job."""
    import inspect

    import faceless_local
    source = inspect.getsource(faceless_local.write_script)
    # Forwarded on the styled path...
    assert "direction=direction" in source
    # ...and absent from everything after that forward, which is where the
    # classic prompt lives. Split on the forward rather than counting
    # occurrences: the classic brief legitimately contains the phrase "stage
    # directions", and a count would be one comment away from breaking for no
    # reason at all.
    classic = source.split("direction=direction)", 1)[1]
    code = "\n".join(line for line in classic.splitlines()
                     if not line.lstrip().startswith("#"))
    assert "direction" not in code.replace("stage directions", "")
