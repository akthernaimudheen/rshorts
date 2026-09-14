"""story_timeline.py — one clock every layer reads.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

Narration, picture, captions, music and sound effects were each deciding
independently what was happening at any given second. Nothing was wrong with
any one of them; the result was simply not a story, because four subsystems
each choosing their own climax produce four climaxes, none of which land
together.

So there is one timeline. It is built once, after the narration exists, and
every other layer reads it rather than re-deriving timing from its own inputs.

BUILT FROM MEASURED AUDIO, NOT FROM A PLAN
------------------------------------------
This is the part that matters. A style says a reveal should sit around
sixty-eight per cent through; it cannot say the reveal is at 40.8 seconds,
because that depends on how long the narrator actually took. Planning a clock
from intended durations and then rendering against real ones is exactly how
music ends up peaking two seconds after the sentence it was supposed to lift.

Two phases:

    plan(script, style)              roles, pace and pauses, before synthesis
    measure(plan, durations)         absolute times, from the rendered audio

The plan drives how the narration is spoken. The measurement drives
everything that happens afterwards. Nothing downstream is allowed to guess.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

import story_style


@dataclass
class BeatPlan:
    """What one beat is for, decided before a word of it is spoken."""
    index: int
    role: str = ""
    narration: str = ""
    pace: float = 1.0
    pause_after: float = 0.38
    narration_intensity: float = 0.4
    visual_intensity: float = 0.4
    music_intensity: float = 0.3
    caption_intensity: float = 0.5
    visual_scale: str = "object"
    sfx: str = ""
    intent: str = ""

    @property
    def words(self) -> int:
        return len(self.narration.split())


@dataclass
class StoryBeat:
    """One beat on the wall clock, once the narration is real."""
    index: int
    role: str
    start: float
    end: float
    narration: str = ""
    narration_intensity: float = 0.4
    visual_intensity: float = 0.4
    music_intensity: float = 0.3
    caption_intensity: float = 0.5
    visual_scale: str = "object"
    sfx: str = ""
    # 0 at the opening, 1 at the reveal and beyond: how much the viewer has
    # been told. Consumed by the caption and visual layers to decide how much
    # emphasis a moment has earned.
    reveal_level: float = 0.0

    @property
    def seconds(self) -> float:
        return max(0.0, self.end - self.start)

    def contains(self, when: float) -> bool:
        return self.start <= when < self.end


@dataclass
class StoryTimeline:
    """The master clock. Read-only to every layer that consumes it."""
    style: str
    beats: list = field(default_factory=list)
    total: float = 0.0

    # -- queries ------------------------------------------------------------ #

    def at(self, when: float) -> StoryBeat | None:
        for beat in self.beats:
            if beat.contains(when):
                return beat
        return self.beats[-1] if self.beats else None

    def role(self, role: str) -> StoryBeat | None:
        for beat in self.beats:
            if beat.role == role:
                return beat
        return None

    def reveal(self) -> StoryBeat | None:
        """The pivot, or the strongest beat if the style has no named one."""
        found = self.role(story_style.REVEAL)
        if found is not None:
            return found
        return max(self.beats, key=lambda b: b.narration_intensity,
                   default=None)

    def reveal_at(self) -> float:
        """When the picture, the music and the captions all open up."""
        beat = self.reveal()
        return beat.start if beat else self.total * 0.68

    def curve(self, field_name: str) -> list:
        """One layer's intensity as (time, value) points at beat boundaries.

        Points rather than a sampled function: the consumers interpolate, and
        a handful of anchors is both easier to reason about and impossible to
        get subtly out of step with the beats they came from.
        """
        points = []
        for beat in self.beats:
            value = float(getattr(beat, field_name, 0.0))
            points.append((round(beat.start, 3), value))
            points.append((round(beat.end, 3), value))
        return points

    def intensity_at(self, field_name: str, when: float) -> float:
        beat = self.at(when)
        return float(getattr(beat, field_name, 0.0)) if beat else 0.0

    def sfx_events(self) -> list:
        """Where a sound effect is earned, and nowhere else.

        Only beats whose ROLE calls for one. A cue on every scene change stops
        being punctuation and becomes texture, which is the failure mode this
        avoids by having the style name the moments instead of the renderer
        deciding per cut.
        """
        events = []
        for beat in self.beats:
            if not beat.sfx:
                continue
            # A hair before the beat opens, so the effect leads the line
            # rather than colliding with its first syllable.
            events.append({"at": round(max(0.0, beat.start - 0.12), 3),
                           "cue": beat.sfx, "role": beat.role,
                           "intensity": round(beat.visual_intensity, 3)})
        return events

    def as_dict(self) -> dict:
        return {"style": self.style, "total": round(self.total, 3),
                "revealAt": round(self.reveal_at(), 3),
                "beats": [asdict(beat) for beat in self.beats]}

    def summary(self) -> str:
        parts = [f"{b.role or 'beat'}@{b.start:.1f}-{b.end:.1f}s"
                 for b in self.beats]
        return f"{self.total:.1f}s | " + " → ".join(parts)


# --------------------------------------------------------------------------- #
# phase one: the plan
# --------------------------------------------------------------------------- #

def _scale_ladder(script) -> list:
    """The visual scale rungs this topic should travel, in order.

    Taken from the script when it names one, because the right progression for
    bread is not the right progression for a planet, and defaulting every
    subject to the cosmic ladder is how unrelated space footage ends up in a
    video about sourdough.
    """
    named = [str(rung).strip().lower()
             for rung in (getattr(script, "visual_scales", None) or [])
             if str(rung).strip()]
    return named or ["object", "surface", "internal", "micro", "system",
                     "network", "landscape"]


def plan(script, style: story_style.StyleProfile) -> list:
    """Roles, pace and pauses for each beat, before anything is spoken."""
    beats = list(getattr(script, "beats", []) or [])
    roles = story_style.plan_roles(style, len(beats))
    ladder = _scale_ladder(script)
    planned = []
    for index, (beat, role) in enumerate(zip(beats, roles)):
        profile = style.role_profile(role)
        rung = ladder[min(len(ladder) - 1,
                          int(round(profile.scale_position * (len(ladder) - 1))))]
        # A beat may override the rung when the topic demands it; the ladder
        # is a default, not a cage.
        stated = str(getattr(beat, "visual_scale", "") or "").strip().lower()
        planned.append(BeatPlan(
            index=index,
            role=role,
            narration=str(getattr(beat, "narration", "") or ""),
            pace=profile.pace,
            pause_after=profile.pause_after,
            narration_intensity=profile.narration_intensity,
            visual_intensity=profile.visual_intensity,
            music_intensity=profile.music_intensity,
            caption_intensity=profile.caption_intensity,
            visual_scale=stated or rung,
            sfx=profile.sfx,
            intent=profile.intent,
        ))
    return planned


# --------------------------------------------------------------------------- #
# phase two: the clock
# --------------------------------------------------------------------------- #

def measure(planned: list, durations: list,
            style: story_style.StyleProfile) -> StoryTimeline:
    """Turn the plan into absolute times using the narration that exists.

    `durations` are the real, measured lengths of each beat's audio including
    its trailing pause - the same numbers the renderer cuts picture to. Any
    other source of truth here reintroduces the drift this module exists to
    remove.
    """
    beats, cursor = [], 0.0
    reveal_seen = False
    total_planned = len(planned) or 1
    for index, item in enumerate(planned):
        length = float(durations[index]) if index < len(durations) else 0.0
        if item.role in (story_style.REVEAL, 'escalating_climax'):
            reveal_seen = True
        # Before the reveal this rises with position; from the reveal on it is
        # full. The distinction is what lets a caption know whether a moment
        # is building or landing.
        level = 1.0 if reveal_seen else round(index / total_planned, 3)
        beats.append(StoryBeat(
            index=index, role=item.role,
            start=round(cursor, 3), end=round(cursor + length, 3),
            narration=item.narration,
            narration_intensity=item.narration_intensity,
            visual_intensity=item.visual_intensity,
            music_intensity=item.music_intensity,
            caption_intensity=item.caption_intensity,
            visual_scale=item.visual_scale,
            sfx=item.sfx,
            reveal_level=level,
        ))
        cursor += length
    return StoryTimeline(style=style.name, beats=beats, total=round(cursor, 3))


def minimum_durations(planned: list, style: story_style.StyleProfile) -> list:
    """The floor each beat's audio slot must reach, pause included.

    `synth_voice` already accepts per-beat minimums; this is what fills them
    with the style's pacing instead of one constant gap after every sentence.
    Mechanical pauses are the single most robotic thing a synthetic narrator
    does, and the fix is that the length of a silence should depend on what
    just happened.
    """
    return [round(item.pause_after, 3) for item in planned]


def fits_duration(timeline: StoryTimeline,
                  style: story_style.StyleProfile) -> tuple:
    """Whether the spoken length landed inside the style's window.

    Reported rather than enforced. A story that needs sixty-seven seconds is
    better at sixty-seven than cut to fit, and the caller decides - but it
    should know.
    """
    if timeline.total < style.minimum_seconds:
        return False, (f"{timeline.total:.1f}s is under the "
                       f"{style.minimum_seconds:.0f}s floor for this style")
    if timeline.total > style.maximum_seconds:
        return False, (f"{timeline.total:.1f}s is over the "
                       f"{style.maximum_seconds:.0f}s ceiling for this style")
    return True, ""
