"""story_draft.py — a story a creator can read and change before paying for it.

FIRST-PARTY MODULE.

Until now a faceless video was one irreversible act: a topic went in, and
several minutes later a finished file came out. The script was written inside
the render, so the first time anybody saw the story was after the narration had
been bought, the footage fetched and the credits spent. A story that opened
badly cost exactly as much as a good one.

This splits the story out of the render. Drafting is text only - no narration,
no stock retrieval, no vision calls, no credits - so a creator can read the
opening, ask for a different angle, edit a line, and only then commit.

WHAT IT DOES NOT DO
-------------------
It does not render, price, or reserve anything, and it does not decide whether
a story is good enough to ship. It produces a package, scores it with the
existing scorer, and hands both back.

WHY AN EDITED STORY IS RE-VALIDATED RATHER THAN TRUSTED
-------------------------------------------------------
The narration a creator types is read aloud by a metered provider and burnt
into captions. `restore` puts it back through the same schema the model's
answer goes through, and clamps its length, because "the user wrote it" is a
reason to accept the content and not a reason to skip the checks.
"""

from __future__ import annotations

import story_quality
import story_style

# One beat's narration, in characters. Generous against any real spoken beat -
# forty words is about 240 characters - and small enough that an edited draft
# cannot turn into an essay the narration provider is then charged for.
MAX_BEAT_CHARS = 600
MAX_HEADLINE_CHARS = 120
MAX_HOOK_CHARS = 200

# What a creator may ask for after reading a draft. Names only: the wording
# lives in `story_engine.DIRECTIONS`, so the interface never carries prompt
# text and a change to the instruction is one edit in one place.
DIRECTIONS = ("stronger_hook", "more_suspense", "different_angle", "shorter",
              "expand")


def _clip(text, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


# --------------------------------------------------------------------------- #
# shaping it for a client
# --------------------------------------------------------------------------- #

def package(script, style) -> dict:
    """The story as an interface can render and edit it.

    Carries the narrative role of each beat, because a creator editing beat
    five needs to know it is the reveal. Carries the quality score and its
    reasons, because "regenerate" with no explanation is a slot machine.

    Does NOT carry the retrieval requirements (`must_show_*`,
    `forbidden_substitutions`) or the tuning behind the style. Those are the
    verifier's contract with itself; exposing them invites editing them, and a
    creator who can edit the forbidden list can edit the scene gate.
    """
    roles = story_style.plan_roles(style, len(script.beats))
    quality = story_quality.score(script, style)
    targets = _targets(style, len(script.beats))
    return {
        "style": style.name,
        "styleLabel": style.label,
        "title": script.title,
        "headline": script.headline,
        "hook": script.hook,
        "retentionLine": script.retention_line,
        "contentMode": script.content_mode or "realistic",
        "storyContext": script.story_context,
        "beats": [
            {
                "index": index,
                "role": role,
                "roleLabel": _ROLE_LABELS.get(role, role.replace("_", " ")),
                "narration": beat.narration,
                "words": len(beat.narration.split()),
                "targetWords": target,
                "visualIntent": beat.visual_query,
                "visualScale": beat.visual_scale,
                "visualMode": beat.visual_mode,
                "emphasis": list(beat.emphasis or []),
            }
            for index, (beat, role, target)
            in enumerate(zip(script.beats, roles, targets))
        ],
        "quality": {
            "overall": quality.overall,
            "scores": dict(quality.scores),
            "notes": list(quality.notes),
        },
        "estimatedSeconds": round(_spoken_seconds(script, style), 1),
    }


_ROLE_LABELS = {
    "hook": "Hook",
    "mechanism": "Mechanism",
    "escalation": "Escalation",
    "hidden_layer": "Hidden layer",
    "reveal": "Reveal",
    "consequence": "Consequence",
    "reframe": "Reframe",
}


def _targets(style, beats: int) -> list:
    try:
        return style.beat_word_targets(beats)
    except Exception:
        return [0] * beats


def _spoken_seconds(script, style) -> float:
    """A word-count estimate, not a measurement.

    The real duration comes from `story_timeline.measure` after the audio
    exists. This is the number a draft screen can show before anything has been
    spoken, and it is labelled as an estimate wherever it appears.
    """
    words = sum(len(beat.narration.split()) for beat in script.beats)
    wpm = max(60.0, float(getattr(style, "words_per_minute", 150)))
    return words / wpm * 60.0


# --------------------------------------------------------------------------- #
# taking an edited one back
# --------------------------------------------------------------------------- #

EDITABLE = ("title", "headline", "hook", "retentionLine", "beats")


def restore(payload: dict, original) -> tuple:
    """An edited draft, back into a script. Returns (script, stale_beats).

    The creator's request supplies only the fields a creator can see and
    change. EVERYTHING else - the story context, the content mode, and every
    retrieval requirement on every beat - is read from the server's own copy of
    the story, never from the request. That asymmetry is the security property:
    `must_show_setting` and `forbidden_substitutions` are what the scene
    checker judges footage against, and a client able to send those could widen
    the gate from outside by sending empty ones.

    `stale_beats` are the 1-based beats whose narration or visual intent the
    creator changed. Their retrieval plan was derived from words that are no
    longer there, so the beat is recorded as needing fresh footage and fresh
    verification. Only those beats: a typo fix in beat two must not invalidate
    beats one and three.
    """
    edited = dict(payload or {})
    beats_in = {int(item.get("index", position)): item
                for position, item in enumerate(edited.get("beats") or [])}
    if not original.beats:
        raise ValueError("This story has no beats.")

    stale = []
    for index, beat in enumerate(original.beats):
        item = beats_in.get(index)
        if not item:
            continue
        narration = _clip(item.get("narration"), MAX_BEAT_CHARS)
        # An emptied beat is an edit that cannot be spoken. Keeping the
        # original line is the recoverable answer; refusing the whole draft
        # because one field was cleared is not.
        narration = narration or beat.narration
        intent = _clip(item.get("visualIntent"), 100) or beat.visual_query
        if narration != beat.narration or intent != beat.visual_query:
            stale.append(index + 1)
        beat.narration = narration
        beat.visual_query = intent

    if "title" in edited:
        original.title = _clip(edited["title"], 200) or original.title
    if "hook" in edited:
        original.hook = _clip(edited["hook"], MAX_HOOK_CHARS) or original.hook
    if "headline" in edited:
        original.headline = _clip(edited["headline"], MAX_HEADLINE_CHARS)
    if "retentionLine" in edited:
        original.retention_line = _clip(edited["retentionLine"],
                                        MAX_HEADLINE_CHARS)

    # Back through the schema rather than trusted as mutated. The clamps above
    # bound length; this is what enforces type and shape, and it costs nothing.
    import faceless_local
    script = faceless_local._Script.model_validate(original.model_dump())
    return script, sorted(set(stale))


# --------------------------------------------------------------------------- #
# persistence — owner-scoped, every time
# --------------------------------------------------------------------------- #

def _script_of(draft):
    import faceless_local
    return faceless_local._Script.model_validate(draft.script)


def load(db, *, user_id: str, draft_id: str):
    """One draft belonging to this user, or None.

    The user id is part of the lookup rather than checked afterwards. A filter
    cannot be forgotten the way an `if` can.
    """
    from db import StoryDraft
    return db.query(StoryDraft).filter(
        StoryDraft.id == str(draft_id),
        StoryDraft.user_id == str(user_id)).one_or_none()


def create(db, *, user_id: str, topic: str, beats: int, style,
           content_mode: str = "realistic", meter=None, log=None):
    """Write a story and keep it. No credits, no narration, no retrieval."""
    from db import StoryDraft
    try:
        db.close()
    except Exception:
        pass
    script = _write(topic, beats, style, content_mode, "", meter, log)
    draft = StoryDraft(user_id=str(user_id), topic=topic, style=style.name,
                       content_mode=content_mode, beats=int(beats),
                       revision=1, script=script.model_dump(), stale_beats=[])
    db.add(draft)
    db.commit()
    return draft


def regenerate(db, draft, *, style, direction: str = "", meter=None, log=None):
    """Rewrite this draft's story under one of the creator's directions.

    Replaces rather than branches. A creator asking for a stronger hook wants
    the story to change, not a second story to choose between - and the edits
    they had made were to a draft they have just asked to be rewritten, so
    `stale_beats` resets with it.
    """
    topic = draft.topic
    beats = draft.beats
    content_mode = draft.content_mode
    draft_id = draft.id
    try:
        db.close()
    except Exception:
        pass
    script = _write(topic, beats, style, content_mode,
                    direction, meter, log)
    from db import StoryDraft
    draft = db.query(StoryDraft).filter_by(id=draft_id).one()
    draft.script = script.model_dump()
    draft.revision = int(draft.revision or 1) + 1
    draft.stale_beats = []
    db.commit()
    return draft


def apply_edits(db, draft, payload: dict, *, style):
    """Take a creator's edits. Returns (draft, stale_beats)."""
    script, stale = restore(payload, _script_of(draft))
    draft.script = script.model_dump()
    draft.revision = int(draft.revision or 1) + 1
    # Cumulative, not replaced: a beat edited two revisions ago still needs
    # fresh footage, and a creator who edits beat two and then beat five has
    # invalidated both.
    draft.stale_beats = sorted(set(list(draft.stale_beats or []) + stale))
    db.commit()
    return draft, draft.stale_beats


def view(draft, style) -> dict:
    """What the client gets: the sanitised story, its id, and its revision."""
    body = package(_script_of(draft), style)
    body.update({
        "draftId": str(draft.id),
        "revision": int(draft.revision or 1),
        "topic": draft.topic,
        "beatCount": int(draft.beats),
        "staleBeats": list(draft.stale_beats or []),
        "staleNotice": stale_notice(draft.stale_beats or []),
        "directions": list(DIRECTIONS),
    })
    return body


def _write(topic, beats, style, content_mode, direction, meter, log):
    import faceless_local
    return faceless_local.write_script(
        topic, int(beats), log or (lambda message: None), style=style,
        content_mode=content_mode, meter=meter,
        direction=direction if direction in DIRECTIONS else "")


def stale_notice(stale_beats) -> str:
    """What to tell a creator who has just edited a line. Plain, and true."""
    count = len(stale_beats or [])
    if not count:
        return ""
    which = "Scene" if count == 1 else "Scenes"
    listed = ", ".join(str(index) for index in stale_beats)
    return (f"{which} {listed} changed, so {'its' if count == 1 else 'their'} "
            f"footage will be found and checked again before this renders.")
