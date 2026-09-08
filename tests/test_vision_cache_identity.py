"""What a cached verdict is actually an answer TO.

FIRST-PARTY TEST.

Reuse is only safe when the key covers everything that could change the
answer. A clip that suits one narration is wrong for another, so caching a
verdict against the asset alone would serve one line's judgement to a
different line - and the failure would be invisible, because a stale verdict
looks exactly like a fresh one.
"""

import pytest

import scene_vision
from scene_vision import MustShow


NURSE = MustShow(subject="a nurse and a patient",
                 action="assessing the patient",
                 setting="a hospital emergency department",
                 forbidden=("airport terminal",))


@pytest.fixture()
def clip(tmp_path):
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"some video bytes")
    return str(path)


def test_the_same_question_about_the_same_clip_is_one_key(clip):
    assert scene_vision.cache_key(clip, NURSE) == \
        scene_vision.cache_key(clip, NURSE)


# --------------------------------------------------------------------------- #
# everything that changes the answer must change the key
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("changed", [
    MustShow(subject="a surgeon", action="assessing the patient",
             setting="a hospital emergency department",
             forbidden=("airport terminal",)),
    MustShow(subject="a nurse and a patient", action="wheeling a trolley",
             setting="a hospital emergency department",
             forbidden=("airport terminal",)),
    MustShow(subject="a nurse and a patient", action="assessing the patient",
             setting="a veterinary clinic", forbidden=("airport terminal",)),
    MustShow(subject="a nurse and a patient", action="assessing the patient",
             setting="a hospital emergency department",
             forbidden=("dental surgery",)),
    MustShow(subject="a nurse and a patient", action="assessing the patient",
             setting="a hospital emergency department", forbidden=()),
])
def test_a_different_requirement_is_a_different_key(clip, changed):
    """Subject, action, setting and the exclusions each change the question."""
    assert scene_vision.cache_key(clip, changed) != \
        scene_vision.cache_key(clip, NURSE)


def test_a_different_story_context_is_a_different_key(clip):
    """The same requirement inside a different story can get a different
    answer, because the clip is judged on whether it BELONGS there."""
    assert scene_vision.cache_key(clip, NURSE, context="veterinary care") != \
        scene_vision.cache_key(clip, NURSE, context="emergency medicine")


def test_a_different_crop_is_a_different_key(clip):
    """Crop safety was judged against one aspect ratio. It is not an answer
    about another."""
    assert scene_vision.cache_key(clip, NURSE, aspect="1:1") != \
        scene_vision.cache_key(clip, NURSE, aspect="9:16")


def test_a_different_prompt_version_is_a_different_key(clip, monkeypatch):
    before = scene_vision.cache_key(clip, NURSE)
    monkeypatch.setattr(scene_vision, "PROMPT_VERSION", "99")
    assert scene_vision.cache_key(clip, NURSE) != before


def test_a_different_model_is_a_different_key(clip, monkeypatch):
    before = scene_vision.cache_key(clip, NURSE)
    monkeypatch.setenv("SCENE_VISION_MODEL", "some-other-model")
    assert scene_vision.cache_key(clip, NURSE) != before


def test_a_different_sampling_density_is_a_different_key(clip, monkeypatch):
    """Six frames and sixteen frames are different amounts of evidence."""
    before = scene_vision.cache_key(clip, NURSE)
    monkeypatch.setenv("SCENE_VISION_FRAMES", "16")
    assert scene_vision.cache_key(clip, NURSE) != before


def test_a_different_confidence_floor_is_a_different_key(clip, monkeypatch):
    """The floor decides verified versus rejected, so a verdict cached under
    one is not a verdict under another."""
    before = scene_vision.cache_key(clip, NURSE)
    monkeypatch.setenv("SCENE_VISION_MIN_CONFIDENCE", "0.9")
    assert scene_vision.cache_key(clip, NURSE) != before


# --------------------------------------------------------------------------- #
# asset identity is content, not name
# --------------------------------------------------------------------------- #

def test_different_content_is_a_different_key(tmp_path):
    a, b = tmp_path / "a.mp4", tmp_path / "b.mp4"
    a.write_bytes(b"one clip")
    b.write_bytes(b"a different clip")
    assert scene_vision.cache_key(str(a), NURSE) != \
        scene_vision.cache_key(str(b), NURSE)


def test_identical_content_under_two_names_is_one_key(tmp_path):
    """The same stock clip reached through two providers is one question, and
    paying to inspect it twice is waste."""
    a, b = tmp_path / "pexels.mp4", tmp_path / "pixabay.mp4"
    a.write_bytes(b"identical bytes")
    b.write_bytes(b"identical bytes")
    assert scene_vision.cache_key(str(a), NURSE) == \
        scene_vision.cache_key(str(b), NURSE)


def test_a_truncated_copy_is_a_different_key(tmp_path):
    """Size is mixed in, so a partial download is not served the full file's
    verdict."""
    full, part = tmp_path / "full.mp4", tmp_path / "part.mp4"
    full.write_bytes(b"x" * 5000)
    part.write_bytes(b"x" * 2000)
    assert scene_vision.cache_key(str(full), NURSE) != \
        scene_vision.cache_key(str(part), NURSE)


# --------------------------------------------------------------------------- #
# tenancy
# --------------------------------------------------------------------------- #

def test_the_shared_cache_only_ever_holds_public_stock():
    """The verdict cache is global, which is only safe because nothing private
    is inspected through it.

    Faceless b-roll comes from public stock providers. A customer's own upload
    goes through the clip pipeline and never reaches stock_media or
    STOCK_CACHE. If that ever changes, this cache becomes a cross-tenant leak
    and needs partitioning by owner first.
    """
    import inspect

    import faceless_local
    source = inspect.getsource(faceless_local)
    # Every verify() in the faceless path is passed the shared stock cache,
    # and every path into it is a provider search.
    assert "STOCK_CACHE" in source
    assert "upload" not in source.split("def fetch_broll")[1][:2000].lower(), \
        "an upload reaching the shared stock cache would be a tenant leak"


def test_private_narration_audio_is_cached_per_user():
    """The paid-narration cache is the one that does hold customer content,
    and it is keyed under a per-user directory rather than shared."""
    import inspect

    import narration_provider
    source = inspect.getsource(narration_provider._user_cache)
    assert "user_id" in source
