"""story_style.py — what kind of short this is, as data rather than prose.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

The pipeline had exactly one way to tell a story: a hook, some beats, an
ending, all baked into a single prompt string. Every video therefore had the
same shape, the same pace, the same flat energy from first second to last, and
the only way to change any of that was to edit the prompt and change it for
everything at once.

A style is a profile: duration, hook archetypes, the roles beats play, how
fast the narrator speaks in each of them, how long the pauses are, where the
reveal sits, and how loud the picture, music and captions get as the story
moves. Adding FAST_FACT or HORROR later is a new entry in `STYLES`, not a new
branch in a dozen functions.

WHY THE NUMBERS LOOK THE WAY THEY DO
------------------------------------
They were measured, not invented. A reference reel of this kind was
transcribed and timed: 150 words over 61 seconds is 148 words per minute; its
spoken units run a median of six words; a pause follows nearly every one of
them, from 0.30s in the calm opening to 0.78s immediately before the closing
line; and its audio energy sits flat through the middle and rises about two
decibels in the last third. Those are the properties this profile encodes.

WHAT A STYLE IS NOT
-------------------
It is not content. No topic, no phrasing, no imagery, no script. It describes
SHAPE - how long a beat runs, how much room the narrator is given, when the
music opens up - and the story engine fills that shape from the topic.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# --------------------------------------------------------------------------- #
# beat roles — the narrative jobs a beat can be doing
# --------------------------------------------------------------------------- #

HOOK = "hook"
MECHANISM = "mechanism"
ESCALATION = "escalation"
HIDDEN_LAYER = "hidden_layer"
REVEAL = "reveal"
CONSEQUENCE = "consequence"
REFRAME = "reframe"

ROLES = (HOOK, MECHANISM, ESCALATION, HIDDEN_LAYER, REVEAL, CONSEQUENCE,
         REFRAME)

# The eight ways to open. Named so the story engine can be told to pick the
# strongest for a topic rather than pouring every subject into "When you…",
# which is what one template for everything produces.
HOOK_ARCHETYPES = {
    "thing_unexpected_consequence":
        "Name an ordinary thing, then the consequence nobody expects from it.",
    "action_hidden_consequence":
        "Name something people do, then what it quietly sets off.",
    "ordinary_secret_mechanism":
        "Take a familiar object and point at the machinery inside it.",
    "small_massive_consequence":
        "Something tiny, and the size of what it moves.",
    "claim_contradiction":
        "State the accepted thing, then the fact that breaks it.",
    "question_unexpected_answer":
        "Ask a question whose honest answer is not the obvious one.",
    "normal_strange_explanation":
        "A common experience, and the strange reason behind it.",
    "impossible_event_explanation":
        "Something that sounds impossible, then the mechanism that allows it.",
    # --- Viral hooks modelled on top-performing What If channels ---
    "second_person_drop":
        "Drop the viewer into the scenario in second person: 'If you were "
        "dropped into [setting] right now, [shocking survival threat].' "
        "Immediate personal stakes, present tense.",
    "counter_intuitive_disaster":
        "Subvert the obvious consequence: 'If [event] happened tomorrow, "
        "the first thing to collapse isn\'t [obvious]\u2014it\'s [counter-intuitive "
        "thing].' The surprise is what breaks FIRST.",
    "paradoxical_good_news_bad_news":
        "Deliver a paradox: 'The good news: [comforting fact]. The bad news: "
        "[horrifying physical or social reality].' Two truths that should not "
        "coexist.",
    "scale_rupture":
        "Take one everyday rule and stretch it until physics shatters: 'Every "
        "time you [mundane action], [cosmic or bodily consequence at extreme "
        "scale].' The gap between small and enormous IS the hook.",
}

# Visual scale rungs. The picture is expected to travel along these as the
# explanation deepens - the point is that the world gets BIGGER as the story
# does. Which rungs a topic uses is the story engine's decision; forcing
# every subject up to "cosmic" is how unrelated space footage ends up in a
# video about bread.
SCALES = ("object", "surface", "internal", "micro", "system", "network",
          "landscape", "cosmic")


@dataclass(frozen=True)
class RoleProfile:
    """How one narrative role is performed.

    `weight` is this beat's share of the script's words - not a timestamp.
    Beats stretch and shrink with how much the narrator has to say, and a
    rigid clock would either clip speech or leave silence.

    The weights vary hard ON PURPOSE. Every cold-topic render scored 2.7-3.3
    out of ten on narration rhythm, because a brief asking for "ten to thirty
    words a beat" gets seven beats of twenty-two: a range is read as a target
    and the result drones. Naming a different number for each beat is what
    produces a long explanatory passage followed by a four-word line that
    lands, which is the shape the reference actually has.
    """
    weight: float = 1.0
    # Multiplier on the style's base speaking rate. Below 1.0 is slower.
    pace: float = 1.0
    # Seconds of silence after the beat. The reveal earns the longest one.
    pause_after: float = 0.38
    narration_intensity: float = 0.4
    visual_intensity: float = 0.4
    music_intensity: float = 0.3
    caption_intensity: float = 0.5
    # Which rung of SCALES this role should generally sit on, as a fraction
    # through the ladder. The engine maps it onto the topic's own progression.
    scale_position: float = 0.0
    sfx: str = ""
    # A one-line brief handed to the script model for this beat.
    intent: str = ""


@dataclass(frozen=True)
class StyleProfile:
    name: str
    label: str
    description: str

    target_seconds: float = 60.0
    minimum_seconds: float = 55.0
    maximum_seconds: float = 65.0

    # The rate THIS NARRATOR actually delivers at, used to size the script.
    #
    # Not the reference's rate. The documentary reel this style is modelled on
    # runs at 148 words a minute; the paid narrator measures 247 on the
    # energetic preset, 208 on calm, and 179 at the provider's slowest legal
    # speed - so 148 is simply not reachable with this voice, and planning a
    # word count from it produced a script that rendered to a third of the
    # target length. Planning uses the measured number; the reference's 148
    # remains the thing the pacing is reaching for.
    words_per_minute: int = 148
    words_per_beat: tuple = (10, 26)
    beats: int = 7

    # Which of `VOICE_DELIVERIES` this style narrates with. The pipeline
    # hardcoded "energetic" - a 1.08x rate - for every faceless video, which
    # is simply the wrong instrument for a style whose whole character is
    # deep, calm and controlled. A narrator cannot sound unhurried at eight
    # per cent above their natural speed no matter what the per-beat pace
    # multipliers do on top.
    delivery: str = "energetic"

    roles: tuple = ROLES
    role_profiles: dict = field(default_factory=dict)
    hook_archetypes: tuple = tuple(HOOK_ARCHETYPES)

    # Where the pivot should land as a fraction of the running time. The last
    # third has to feel bigger than the opening; this is what makes that a
    # property of the style rather than an accident of the topic.
    reveal_at: float = 0.68

    headline_words: tuple = (5, 10)
    retention_line: bool = True
    caption_words: tuple = (2, 6)

    music_mood: str = "dark_cinematic"
    # Music sits this far under the narration, in dB, before ducking.
    music_bed_db: float = -22.0
    music_duck_db: float = -8.0
    sfx_enabled: bool = True

    # Letterboxing the picture into a centre band is what makes a persistent
    # headline safe - it never covers the subject. Configurable because it
    # changes the look of every video in the style.
    layout: str = "banded"
    band_top: float = 0.14
    band_bottom: float = 0.12

    def role_profile(self, role: str) -> RoleProfile:
        return self.role_profiles.get(role, RoleProfile())

    def seconds_per_word(self) -> float:
        return 60.0 / max(60, self.words_per_minute)

    def pause_budget(self) -> float:
        """Total silence the pauses will add, in seconds.

        Real seconds of the finished video that are not speech. Sizing a
        script as though the whole duration were talking overshoots by several
        seconds on a seven-beat story, which is enough to push a video past
        the style's own ceiling.
        """
        if not self.role_profiles:
            return 0.0
        roles = plan_roles(self, self.beats)
        return sum(self.role_profile(role).pause_after for role in roles)

    def target_words(self) -> int:
        """How many spoken words fit the target duration at this pace."""
        speaking = max(1.0, self.target_seconds - self.pause_budget())
        return int(speaking * self.words_per_minute / 60.0)

    def beat_word_targets(self, beats: int) -> list:
        """A word count for EACH beat, summing to the script's total.

        Two problems, one fix.

        Rhythm: a range gets read as its midpoint, so "10 to 30 words a beat"
        produced seven beats of twenty-two and a narration-rhythm score of 2.7
        out of ten. A different number per beat is a target the model can hit
        and be judged against.

        Duration: the same range let a script land anywhere between 51 and 81
        seconds against a 55-65 window, because nothing said what the SUM had
        to be. Per-beat counts that add up are a far tighter constraint than a
        total stated once, since a model that drifts on one beat has six more
        chances to be reminded.

        The counts are clamped to the style's own bounds, then the rounding
        error is pushed onto the longest beat - which can absorb a word or two
        without changing its character, where the four-word closing line
        cannot.
        """
        beats = max(1, int(beats))
        if not self.role_profiles:
            return [max(1, self.target_words() // beats)] * beats

        roles = plan_roles(self, beats)
        weights = [max(0.05, self.role_profile(role).weight) for role in roles]
        total_weight = sum(weights) or 1.0
        low, high = self.words_per_beat
        counts = [int(round(self.target_words() * weight / total_weight))
                  for weight in weights]
        counts = [max(low, min(high, count)) for count in counts]

        # Spread the rounding and clamping error over the beats that have room
        # for it, longest first. Pushing it all onto one beat put 58 words in
        # a beat the style caps at 40 - the fix for a bound cannot be to break
        # the same bound somewhere else.
        drift = self.target_words() - sum(counts)
        while drift:
            step = 1 if drift > 0 else -1
            movable = [i for i in range(len(counts))
                       if (counts[i] < high if step > 0 else counts[i] > low)]
            if not movable:
                break
            movable.sort(key=lambda i: counts[i], reverse=step > 0)
            for index in movable:
                if not drift:
                    break
                counts[index] += step
                drift -= step
        return counts


# --------------------------------------------------------------------------- #
# CINEMATIC_CURIOSITY
# --------------------------------------------------------------------------- #
#
# The curve is the whole point. Narration, picture, music and captions all
# start restrained, tighten through the middle, peak together at the reveal,
# and settle for the closing line. Read down any column and you should see one
# story getting bigger, not four subsystems each deciding for themselves where
# the climax is.

_CURIOSITY_ROLES = {
    HOOK: RoleProfile(
        weight=0.6, pace=1.0, pause_after=0.42,
        narration_intensity=0.35, visual_intensity=0.30,
        music_intensity=0.15, caption_intensity=0.55,
        scale_position=0.0, sfx="soft_whoosh",
        intent="Open the gap. One ordinary thing and the consequence nobody "
               "expects from it. Do not explain anything yet."),
    MECHANISM: RoleProfile(
        weight=1.2, pace=0.99, pause_after=0.36,
        narration_intensity=0.42, visual_intensity=0.42,
        music_intensity=0.30, caption_intensity=0.55,
        scale_position=0.22,
        intent="Name the thing doing the work, and one fact about it that "
               "makes the gap wider rather than closing it."),
    ESCALATION: RoleProfile(
        weight=0.9, pace=0.98, pause_after=0.34,
        narration_intensity=0.55, visual_intensity=0.58,
        music_intensity=0.45, caption_intensity=0.62,
        scale_position=0.42, sfx="low_pulse",
        intent="Follow the mechanism one step further in. Something the "
               "viewer did not know was involved is now involved."),
    HIDDEN_LAYER: RoleProfile(
        weight=1.15, pace=0.96, pause_after=0.52,
        narration_intensity=0.66, visual_intensity=0.70,
        music_intensity=0.58, caption_intensity=0.70,
        scale_position=0.60, sfx="riser",
        intent="The layer under the mechanism. Say what is actually "
               "happening, and make it stranger than the last beat."),
    REVEAL: RoleProfile(
        weight=0.7, pace=0.93, pause_after=0.70,
        narration_intensity=0.92, visual_intensity=0.95,
        music_intensity=0.85, caption_intensity=0.95,
        scale_position=0.82, sfx="deep_impact",
        intent="The turn. State it plainly and slowly - this is the sentence "
               "the whole video was built to deliver."),
    CONSEQUENCE: RoleProfile(
        weight=1.1, pace=0.96, pause_after=0.48,
        narration_intensity=0.75, visual_intensity=0.82,
        music_intensity=0.78, caption_intensity=0.78,
        scale_position=0.93,
        intent="What the reveal means, in the world the viewer lives in. "
               "Concrete, not abstract."),
    REFRAME: RoleProfile(
        weight=0.5, pace=0.94, pause_after=0.30,
        narration_intensity=0.62, visual_intensity=0.72,
        music_intensity=0.45, caption_intensity=0.72,
        scale_position=1.0, sfx="shimmer",
        intent="Close by changing what the opening line meant. Short. "
               "The viewer should reinterpret the first sentence."),
}

CINEMATIC_CURIOSITY = StyleProfile(
    name="cinematic_curiosity",
    label="Cinematic curiosity",
    description=("A mini-documentary that withholds. One continuous "
                 "discovery, escalating to a reveal that reframes the "
                 "opening line."),
    target_seconds=60.0, minimum_seconds=55.0, maximum_seconds=65.0,
    # Measured on this narrator at the documentary delivery (0.86), not the
    # reference reel's 148 - see StyleProfile.words_per_minute for why the two
    # differ and why planning has to use the measured one.
    words_per_minute=193,
    words_per_beat=(11, 40),
    beats=7,
    role_profiles=_CURIOSITY_ROLES,
    reveal_at=0.68,
    headline_words=(5, 10),
    retention_line=True,
    caption_words=(2, 6),
    music_mood="dark_cinematic",
    layout="banded",
    # Not "energetic", which the pipeline applied to every faceless video and
    # which measures 247 words a minute on this narrator - a newsreader, not a
    # documentary. The word count above is calibrated against this delivery,
    # so the two have to move together.
    delivery="documentary",
)


# The existing behaviour, named. Everything rendered before styles existed was
# this: no roles, no curve, one pace throughout, no headline, no music. It is
# a real entry rather than a null so that "the old look" stays reproducible
# and so the comparison in either direction is a config change.
CLASSIC = StyleProfile(
    name="classic",
    label="Classic",
    description="The original faceless short: hook, beats, ending.",
    target_seconds=45.0, minimum_seconds=20.0, maximum_seconds=90.0,
    words_per_minute=150,
    words_per_beat=(12, 28),
    beats=5,
    role_profiles={},
    reveal_at=0.0,
    retention_line=False,
    music_mood="",
    sfx_enabled=False,
    layout="full",
)


# --------------------------------------------------------------------------- #
# VIRAL_WHAT_IF — modelled on top-performing What If / curiosity channels
# --------------------------------------------------------------------------- #
#
# The reference reels (What If Earth Was a Donut, What If Humans Stopped
# Aging, One Week in Ancient Greece) share a shape that the cinematic style
# does not have:
#
#   visceral personal hook → sensory reality → hidden twist → climax → loop
#
# Faster than cinematic (5 beats, ~50s), full-screen 9:16 borderless, short
# punchy headline badge, and a delivery that leans forward rather than sitting
# back. The hook archetypes include second-person immersion and paradoxical
# setups that the academic archetypes cannot reach.

VISCERAL_HOOK = "visceral_hook"
SENSORY_REALITY = "sensory_reality"
HIDDEN_TWIST = "hidden_twist"
ESCALATING_CLIMAX = "escalating_climax"
MIND_BENDER = "mind_bender"

_VIRAL_ROLES_SEQ = (VISCERAL_HOOK, SENSORY_REALITY, HIDDEN_TWIST,
                    ESCALATING_CLIMAX, MIND_BENDER)

_VIRAL_ROLES = {
    VISCERAL_HOOK: RoleProfile(
        weight=0.55, pace=1.02, pause_after=0.35,
        narration_intensity=0.45, visual_intensity=0.40,
        music_intensity=0.25, caption_intensity=0.65,
        scale_position=0.0, sfx="soft_whoosh",
        intent="Immediate personal stakes in under 8 words. Drop the viewer "
               "INTO the scenario — second person, present tense, one "
               "shocking consequence or paradox. No preamble, no question, "
               "no 'imagine'. Start inside the action."),
    SENSORY_REALITY: RoleProfile(
        weight=1.15, pace=1.0, pause_after=0.32,
        narration_intensity=0.50, visual_intensity=0.55,
        music_intensity=0.40, caption_intensity=0.60,
        scale_position=0.25,
        intent="Make the viewer FEEL the scenario. What does it look like, "
               "smell like, feel like? Concrete sensory details of the "
               "physical world this premise creates. One domino falls — name "
               "the first visible consequence, but leave its cause for later."),
    HIDDEN_TWIST: RoleProfile(
        weight=1.05, pace=0.98, pause_after=0.40,
        narration_intensity=0.68, visual_intensity=0.72,
        music_intensity=0.58, caption_intensity=0.72,
        scale_position=0.50, sfx="low_pulse",
        intent="The consequence that 99%% of people never think about. Flip "
               "the expected chain: the REAL danger or wonder is not where "
               "the viewer is looking. Introduce a new layer of stakes that "
               "makes the scenario stranger than the hook promised."),
    ESCALATING_CLIMAX: RoleProfile(
        weight=0.85, pace=0.95, pause_after=0.55,
        narration_intensity=0.92, visual_intensity=0.95,
        music_intensity=0.88, caption_intensity=0.95,
        scale_position=0.80, sfx="deep_impact",
        intent="The extreme limit. Push the scenario to its absolute peak — "
               "the point where everything either collapses or transforms. "
               "State it plainly and let the silence after it do the work. "
               "This is the sentence the video exists to deliver."),
    MIND_BENDER: RoleProfile(
        weight=0.50, pace=0.96, pause_after=0.25,
        narration_intensity=0.60, visual_intensity=0.65,
        music_intensity=0.40, caption_intensity=0.70,
        scale_position=1.0, sfx="shimmer",
        intent="The philosophical twist or mind-bending reframe. Change what "
               "the opening line MEANT. Loop back to the hook so the viewer "
               "wants to watch again. Short, quotable, slightly unsettling."),
}

# Viral hooks include the classic set plus the four immersive viral archetypes.
_VIRAL_HOOK_ARCHETYPES = (
    "second_person_drop", "counter_intuitive_disaster",
    "paradoxical_good_news_bad_news", "scale_rupture",
    "thing_unexpected_consequence", "claim_contradiction",
    "question_unexpected_answer", "impossible_event_explanation",
)

VIRAL_WHAT_IF = StyleProfile(
    name="viral_what_if",
    label="Viral What If",
    description=("High-retention curiosity short modelled on top What If "
                 "channels. Visceral hook, sensory immersion, hidden twist, "
                 "escalating climax, mind-bending loop."),
    target_seconds=52.0, minimum_seconds=42.0, maximum_seconds=58.0,
    words_per_minute=185,
    words_per_beat=(10, 38),
    beats=5,
    roles=_VIRAL_ROLES_SEQ,
    role_profiles=_VIRAL_ROLES,
    hook_archetypes=_VIRAL_HOOK_ARCHETYPES,
    reveal_at=0.72,
    headline_words=(2, 5),
    retention_line=False,
    caption_words=(2, 5),
    music_mood="dark_cinematic",
    layout="full",
    delivery="energetic",
    sfx_enabled=True,
    band_top=0.0,
    band_bottom=0.0,
)


STYLES = {style.name: style
          for style in (VIRAL_WHAT_IF, CINEMATIC_CURIOSITY, CLASSIC)}

# Two defaults, deliberately, because they answer two different questions.
#
# DEFAULT_STYLE is what a row with NO style recorded renders as. Every job made
# before styles existed is such a row, every one of them was classic, and so
# this stays classic: otherwise old work re-renders as something its creator
# never asked for.
#
# NEW_DRAFT_STYLE is what a new draft STARTS on. It is advertised to the client,
# which sends it back explicitly on the request - so a cinematic video is
# cinematic because the draft said so, not because the server happened to be
# configured that way on the day it ran. Moving this moves new work only.
DEFAULT_STYLE = CLASSIC.name
NEW_DRAFT_STYLE = VIRAL_WHAT_IF.name


def get(name: str | None) -> StyleProfile:
    """The named style, or the default.

    Falls back rather than raising: an unknown style is an operator typo or an
    old job row, and neither is a reason to fail a render that would otherwise
    work.
    """
    return STYLES.get(str(name or "").strip().lower(), STYLES[DEFAULT_STYLE])


def names() -> list:
    return sorted(STYLES)


def catalogue() -> list:
    """What a client can offer, without exposing the tuning."""
    return [{"id": style.name, "label": style.label,
             "description": style.description,
             "targetSeconds": style.target_seconds}
            for style in STYLES.values()]


def plan_roles(style: StyleProfile, beats: int) -> list:
    """Assign a narrative role to each beat of a script of this length.

    The roles are a fixed sequence, so a shorter script drops the middle
    rather than the ends: hook and reframe are load-bearing, and a video that
    loses either has no shape at all. The reveal is placed by the style's
    `reveal_at` and everything else fills around it.
    """
    beats = max(3, int(beats))
    if not style.role_profiles:
        return [""] * beats
    if beats >= len(style.roles):
        roles = list(style.roles)
        # Extra beats extend the middle, where a story can take more steps.
        mid_idx = None
        for candidate in (ESCALATION, "escalating_climax", "escalation"):
            if candidate in roles:
                mid_idx = roles.index(candidate)
                break
        if mid_idx is None:
            mid_idx = max(0, len(roles) // 2)
        target_role = roles[mid_idx]
        while len(roles) < beats:
            roles.insert(mid_idx + 1, target_role)
        return roles[:beats]

    # Fewer beats than roles: keep the spine and drop from the middle
    # outwards, in the order the story can most afford to lose them.
    if style.name == "viral_what_if":
        spine = list(style.roles)
        droppable = ["hidden_twist", "sensory_reality"]
        while len(spine) > beats and droppable:
            candidate = droppable.pop(0)
            if candidate in spine:
                spine.remove(candidate)
        return spine[:beats]

    spine = [HOOK, MECHANISM, ESCALATION, HIDDEN_LAYER, REVEAL, CONSEQUENCE,
             REFRAME]
    droppable = [HIDDEN_LAYER, CONSEQUENCE, ESCALATION, MECHANISM]
    while len(spine) > beats and droppable:
        candidate = droppable.pop(0)
        if candidate in spine:
            spine.remove(candidate)
    return spine[:beats]
