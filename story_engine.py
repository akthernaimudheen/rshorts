"""story_engine.py — the brief handed to the model, built from a style.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

The existing prompt asks for a hook, some beats and an ending, and gets back
exactly that: a competent list of facts with an interesting sentence on the
front. Nothing in it asks the story to WITHHOLD anything, so nothing does, and
a viewer who has understood the mechanism by the third beat has no reason to
watch the fourth.

This builds the brief from a style profile instead. The roles come from the
style, each beat is told what job it is doing, and the shape it asks for is:

    claim → question → partial answer → new question → deeper answer → turn

The instruction that does most of the work is the one forbidding a beat from
closing the gap it opened. A beat that answers its own question has ended the
video early no matter how many beats come after it.

WHAT THIS MODULE DOES NOT DO
----------------------------
It does not retrieve, verify, score, render or spend anything. It builds a
string and validates what comes back against the schema that already exists.
Everything downstream - `stock_media`, `scene_vision`, `JobBudget`, the export
gate - is untouched and unaware a style was involved.
"""

from __future__ import annotations

import story_style

# Openings that announce themselves instead of starting. Checked after
# generation as well as forbidden in the prompt, because models reach for
# these under pressure and a hook is the one sentence that cannot be weak.
DEAD_OPENINGS = (
    "today we", "in this video", "have you ever", "did you know",
    "let's explore", "let me explain", "scientists have discovered",
    "here are", "welcome to", "imagine if", "picture this",
    "what if i told you", "believe it or not", "it turns out that",
)


def _archetype_menu(style: story_style.StyleProfile) -> str:
    lines = []
    for key in style.hook_archetypes:
        description = story_style.HOOK_ARCHETYPES.get(key, "")
        lines.append(f"  {key}\n      {description}")
    return "\n".join(lines)


def _beat_briefs(style: story_style.StyleProfile, beats: int) -> str:
    roles = story_style.plan_roles(style, beats)
    lines = []
    for index, role in enumerate(roles, 1):
        profile = style.role_profile(role)
        lines.append(f"  BEAT {index} — {role.upper().replace('_', ' ')}\n"
                     f"      {profile.intent}")
    return "\n".join(lines)


def content_rules(mode: str) -> str:
    mode = str(mode or "realistic").strip().lower()
    if mode == "fictional":
        return ("This topic is FICTIONAL. Invent freely, but keep the "
                "mechanism internally consistent - a made-up world still has "
                "to obey its own rules or the reveal means nothing.")
    if mode == "speculative":
        return ("This topic is SPECULATIVE. Mark what is possibility rather "
                "than fact, in the narration itself: 'might', 'if this holds', "
                "'the current guess is'. Do not state a hypothesis as a "
                "finding.")
    return ("This topic is FACTUAL. Every claim has to be true. If the real "
            "mechanism is less dramatic than you would like, say the real one "
            "- a story that needs an invented fact is the wrong story, and "
            "picking a different angle on the same topic is always available. "
            "Never invent a study, a number or a quotation.")


def build_prompt(topic: str, style: story_style.StyleProfile, beats: int,
                 content_mode: str = "realistic") -> str:
    """The brief for one story in one style."""
    low, high = style.words_per_beat
    cap_low, cap_high = style.caption_words
    head_low, head_high = style.headline_words
    return f"""You write short-form documentary stories that people watch to the end.

TOPIC: {topic}

{content_rules(content_mode)}

THE SHAPE. This is the whole job.

Not a hook and then facts. One continuous discovery, where each beat opens a
question the next one partly answers while opening another. The viewer should
always have something unresolved.

    claim → question → partial answer → new question → deeper answer → turn

The rule that matters most: A BEAT MUST NOT CLOSE THE GAP IT OPENED. If beat
two explains the mechanism completely, the video ended at beat two and
everything after it is padding. Give one layer at a time and let the next
layer be stranger than the last.

Bad:  "X happens because A causes B, which activates C, producing D."
Good: "At first nothing looks different. But underneath, something has
       already changed." …then reveal what, one beat later.

WRITE EXACTLY {beats} BEATS, each doing this job:

{_beat_briefs(style, beats)}

THE OPENING. Highest-priority sentence in the video.

Pick the archetype that actually fits this topic. Do not force every subject
into the same template:

{_archetype_menu(style)}

Four to six seconds, roughly {low}-16 words. Simple, conversational,
immediately understandable, slightly unsettling. Open a gap you do not close.

Never start with any of these: "today we", "in this video", "have you ever",
"did you know", "let's explore", "scientists have discovered", "here are",
"imagine if", "what if I told you". They announce a video instead of starting
one.

Set `hook_archetype` to the name of the one you used.

THE ENDING. Two jobs, in order.

1. Pay off the hook. Answer it plainly.
2. Reframe it. The last line should change what the FIRST line meant, so the
   viewer re-reads the opening in their head.

The final line is short, quotable, and connected to the opening. Not "and
that's how it works", not a summary, not "thanks for watching".

WRITING FOR A SPEAKING VOICE

A synthetic narrator reads this aloud. It cannot act and cannot stress a word
mid-sentence. Write so it does not have to.

- Short clauses. {low}-{high} words per beat, and vary them hard: a four-word
  sentence straight after a long one lands. Three medium sentences in a row
  become a drone.
- Put the important word at the END of its clause. The end of a phrase carries
  emphasis for free; the middle carries none.
- Contractions and spoken words. "moreover", "additionally", "furthermore",
  "thus" sound wrong out loud.
- Numbers and symbols as words: "twenty", not "20".
- One rhetorical question in the whole script, in beat one only.
- No stage directions, no beat numbers, no "meanwhile".

`emphasis`: up to three words FROM THIS BEAT'S narration that carry its
meaning - a name, a number, the surprising word. Copy them exactly as they
appear. They get visual weight in the captions, so choose the words a viewer
would need if the sound were off.

THE PICTURE

`visual_scales` is the ladder this topic's images climb, closest to widest,
five to seven rungs, using only rungs that exist for THIS subject. Bread has
no cosmic scale; a planet has no molecular one worth showing. Examples:

    a drug      molecule / bloodstream / tissue / brain / neuron / network
    a bridge    bolt / deck / span / structure / valley / weather system
    sourdough   flour grain / dough surface / gas bubble / jar / bakery

Per beat, `visual_scale` names the rung this shot sits on. Move outwards as
the story deepens - the last beats should look bigger than the first.

`visual_mode` is how the shot works:
    literal        you can point a camera at it
    conceptual     an invisible process, shown as scientific visualisation
    metaphorical   an image standing in for an idea

Choose conceptual when the subject genuinely cannot be filmed. Then the query
should say so: "3D neural network animation", "molecular visualisation",
"data flow visualisation", "microscopic footage". Stock libraries do hold
these, and they beat a literal shot that shows the wrong thing.

VISUAL SEARCHES - where most scripts fail.

Stock libraries index plain physical subjects. They have "rain window night".
They have nothing for "uncertainty" or "the future of work"; a query naming an
idea instead of an object returns nothing and the beat becomes a blank card.

- Shape every query as SUBJECT + ACTION or SUBJECT + SETTING, two to five
  words. Never the narration sentence itself.
  Good: "hands kneading dough", "empty subway platform", "neural network
  animation", "storm clouds timelapse".
  Useless: "innovation", "feeling stuck", "the moment it changes".
- No mood adjectives. "lonely" is not filmable; "man alone on bench" is.
- Avoid text, logos, charts, screenshots, brands.
- Prefer motion: timelapse, aerial, slow motion, macro, handheld.

- `visual_alternatives` is a BROADENING LADDER, not synonyms:
    visual_query    the precise shot you want
    alternative 1   same idea, different subject or camera
    alternative 2   a broad common subject that certainly exists
  The last is the safety net.

- `story_context` is one sentence naming the world the whole video lives in.
  Every clip is judged against it.

- `must_show_setting` is the world THIS beat must be in, checked separately
  from the action. This is where plausible wrong answers get caught: "crowded
  hallway" returns a busy airport, which is a crowded hallway and belongs in
  no hospital story.

- `forbidden_substitutions`: up to three plausible wrong answers a stock
  library would return for YOUR query. Think what your words could innocently
  mean elsewhere, and name those places.

- `must_show_subject` and `must_show_action` state what has to be TRUE of the
  footage, not what to search for. Fill them when the line depends on a
  specific action; leave the action empty when any footage of the place would
  genuinely do, because a requirement that does not matter rejects usable
  clips.

- Do not reuse a subject across beats. Repeated footage reads as a mistake.

ON SCREEN

`headline`: {head_low}-{head_high} words, held for the whole video. It states
the curiosity promise - what the viewer is here to find out. It is NOT the
spoken hook repeated; the hook opens the story, the headline frames it.
Two short lines' worth of words, no punctuation beyond a comma or an ellipsis.

`retention_line`: a short bottom line only if this story genuinely has
something worth waiting for. Leave it empty otherwise - used on every video it
stops meaning anything.

`title` is the file name a creator will see. Plain and descriptive.
"""


def hook_is_dead(text: str) -> str:
    """The dead-opening this hook uses, or empty.

    Checked after generation as well as forbidden in the prompt. Models reach
    for these under pressure, and the hook is the one sentence a video cannot
    afford to have weak - so it is worth catching rather than trusting.
    """
    lowered = " ".join(str(text or "").lower().split())
    for opening in DEAD_OPENINGS:
        if lowered.startswith(opening):
            return opening
    return ""


def repair_notes(script, style: story_style.StyleProfile) -> list:
    """What is structurally wrong with a returned script.

    Reported so the caller can decide - retry, render anyway, or refuse. It
    deliberately does not mutate the script: silently rewriting a model's
    output produces a story nobody chose.
    """
    notes = []
    beats = list(getattr(script, "beats", []) or [])
    if not beats:
        return ["no beats"]

    dead = hook_is_dead(beats[0].narration)
    if dead:
        notes.append(f"the hook opens with '{dead}'")

    words = sum(len(b.narration.split()) for b in beats)
    spoken = words / max(60, style.words_per_minute) * 60
    if spoken < style.minimum_seconds * 0.75:
        notes.append(f"only ~{spoken:.0f}s of narration for a "
                     f"{style.target_seconds:.0f}s style")
    if spoken > style.maximum_seconds * 1.25:
        notes.append(f"~{spoken:.0f}s of narration overruns a "
                     f"{style.target_seconds:.0f}s style")

    # Uniform sentence lengths are the signature of a list of facts wearing a
    # story's clothes. Measured as spread rather than as distinct values: the
    # count version needed a three-beat script to have three IDENTICAL
    # lengths before it said anything, which is nearly never, so it silently
    # passed the exact scripts it was written to catch.
    lengths = [len(b.narration.split()) for b in beats]
    if len(lengths) > 1:
        mean = sum(lengths) / len(lengths)
        spread = (sum((n - mean) ** 2 for n in lengths) / len(lengths)) ** 0.5
        if mean > 0 and spread / mean < 0.18:
            notes.append("every beat is nearly the same length; "
                         "the rhythm will drone")

    if style.role_profiles and not getattr(script, "headline", ""):
        notes.append("no headline")
    return notes
