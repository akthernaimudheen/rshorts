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

import os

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
    """Each beat's job AND its word count.

    The count is the fix for two measured failures. Rhythm scored 2.7-3.3 out
    of ten on every cold topic because a range - "10 to 30 words a beat" - is
    read as its midpoint and produced seven beats of twenty-two. And duration
    ranged from 51 to 81 seconds against a 55-65 window because nothing said
    what the total had to be. A number per beat fixes both: it is a target
    that can be hit, it varies by design, and seven of them add up.
    """
    roles = story_style.plan_roles(style, beats)
    targets = style.beat_word_targets(beats)
    lines = []
    for index, (role, words) in enumerate(zip(roles, targets), 1):
        profile = style.role_profile(role)
        label = role.upper().replace("_", " ") if role else f"BEAT {index}"
        lines.append(f"  BEAT {index} — {label} — {words} WORDS\n"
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


# The story controls a creator gets, as instructions rather than as five
# separate prompts. Each one is a REVISION of a brief that is otherwise
# identical, so a re-roll changes what the creator asked to change and leaves
# the topic, the length and the shape where they were.
#
# None of these may loosen a factual rule. "More suspenseful" is a instruction
# about ordering and withholding, not about inventing - the content rules above
# still apply and are still sent, and a direction that could be read as licence
# to embellish says so explicitly.
DIRECTIONS = {
    "stronger_hook": (
        "REVISION — the opening did not earn the second sentence. Rewrite beat "
        "one so it starts already inside the surprising part. Open the gap in "
        "the first six words. Keep every fact; change where you begin."),
    "more_suspense": (
        "REVISION — this told the viewer too much too early. Hold the "
        "explanation back: state the effect before the cause, and let the "
        "reveal beat carry information the earlier beats deliberately withheld. "
        "Withhold, do not embellish - no fact may change."),
    "different_angle": (
        "REVISION — a previous draft took the obvious approach to this topic. "
        "Find a different true entry point: a different mechanism, a different "
        "consequence, or a different person it happens to. Same topic, "
        "different story."),
    "shorter": (
        "REVISION — cut. Every beat should lose its least load-bearing "
        "sentence. Aim for the LOW end of each beat's word count. If a beat "
        "could be deleted without breaking the chain, merge it into its "
        "neighbour."),
    "expand": (
        "REVISION — this moved too fast to land. Give the mechanism and the "
        "escalation the room they need. Aim for the HIGH end of each beat's "
        "word count. Add steps in the chain, not adjectives to the existing "
        "ones."),
}


def direction_note(direction: str) -> str:
    """The revision instruction for one story control, or nothing."""
    return DIRECTIONS.get(str(direction or "").strip().lower(), "")


def build_prompt(topic: str, style: story_style.StyleProfile, beats: int,
                 content_mode: str = "realistic", direction: str = "") -> str:
    """The brief for one story in one style."""
    low, high = style.words_per_beat
    head_low, head_high = style.headline_words
    total = style.target_words()
    per_beat = max(low, round(total / max(1, beats)))
    revision = direction_note(direction)
    revision = f"\n{revision}\n" if revision else ""
    return f"""You write short-form documentary stories people watch to the end.

TOPIC: {topic}
{revision}

{content_rules(content_mode)}

LENGTH — check this before you answer, and again after.

Each beat below names its own WORD COUNT. Hit each one within two or three
words. They add up to {total}, which is a {style.target_seconds:.0f}-second
video, and the counts are not suggestions: earlier drafts of this brief gave a
range instead and came back at a third of the target length.

The counts DELIBERATELY differ from each other. That is the rhythm. A long
explanatory beat followed by a short one that lands is the whole shape; seven
beats of the same length is a drone whatever the words are. Do not even them
out.

Inside a beat, vary the sentences too. A {high}-word beat is two or three
sentences of different lengths, not one long one.

THE SHAPE — this is the whole job.

One continuous discovery, not a hook and then facts. Each beat opens a
question the next one partly answers while opening another:

    claim → question → partial answer → new question → deeper answer → turn

THE RULE THAT MATTERS MOST: A BEAT MUST NOT CLOSE THE GAP IT OPENED. If beat
two explains the mechanism completely, the video ended at beat two. One layer
at a time, each stranger than the last.

Bad:  "X happens because A causes B, which activates C, producing D."
Good: "At first nothing looks different. But underneath, something has
       already changed." …then reveal what, a beat later.

WRITE EXACTLY {beats} BEATS:

{_beat_briefs(style, beats)}

THE OPENING — highest-priority sentence in the video. Pick the archetype that
fits this topic; do not force every subject into one template:

{_archetype_menu(style)}

Roughly {low}-16 words. Conversational, immediately understandable, slightly
unsettling. Open a gap you do not close. Set `hook_archetype` to the one used.

NEVER start with: "today we", "in this video", "have you ever", "did you
know", "let's explore", "scientists have discovered", "here are", "imagine
if", "what if I told you". They announce a video instead of starting one.

THE ENDING — pay off the hook plainly, then REFRAME it: the last line changes
what the FIRST line meant. Short and quotable. Not a summary, not "that's how
it works", not "thanks for watching".

FOR A SPEAKING VOICE (a synthetic narrator; it cannot act or stress a word
mid-sentence)

- Hit each beat's stated word count. Vary sentence length inside it.
- Important word at the END of its clause - the end carries emphasis for free.
- Contractions. No "moreover", "furthermore", "thus" - wrong out loud.
- Numbers as words: "twenty", not "20". No brackets or semicolons.
- One rhetorical question in the script, beat one only.

`emphasis`: up to 3 words FROM THIS BEAT, copied exactly - the name, the
number, the surprising word. The words a viewer would need with sound off.

THE PICTURE

`visual_scales`: the ladder this topic's images climb, closest to widest, 5-7
rungs that exist for THIS subject. Bread has no cosmic scale.
    a drug      molecule / bloodstream / tissue / brain / neuron / network
    a bridge    bolt / deck / span / structure / valley / weather system
Per beat, `visual_scale` is its rung. Move outwards as the story deepens.

`visual_mode`: literal (point a camera at it), conceptual (invisible process
shown as scientific visualisation) or metaphorical (image standing in for the
idea). Use conceptual when the subject cannot be filmed - then say so in the
query: "3D neural network animation", "molecular visualisation", "microscopic
footage". Libraries hold these, and they beat a literal shot of the wrong
thing.

VISUAL SEARCHES — where most scripts fail. Stock libraries index physical
subjects. They have "rain window night"; they have nothing for "uncertainty",
and such a query returns a blank card.

- SUBJECT + ACTION or SUBJECT + SETTING, 2-5 words. Never the narration
  sentence. Good: "hands kneading dough", "empty subway platform".
  Useless: "innovation", "feeling stuck".
- No mood adjectives - "lonely" is not filmable, "man alone on bench" is.
- No text, logos, charts, brands. Prefer motion: timelapse, aerial, macro.
- Do not reuse a subject across beats.
- `visual_alternatives` is a BROADENING ladder, not synonyms: the precise
  shot, then the same idea differently, then a broad subject that certainly
  exists (the safety net).
- `story_context`: one sentence naming the world the whole video lives in.
- `must_show_setting`: the world THIS beat must be in, checked separately from
  the action. "Crowded hallway" returns a busy airport, which is a crowded
  hallway and belongs in no hospital story.
- `forbidden_substitutions`: up to 3 plausible wrong answers your query could
  innocently return. Name those places.
- `must_show_subject`/`must_show_action`: what must be TRUE of the footage,
  not what to search. Leave the action empty when any footage of the place
  would do - a requirement that does not matter rejects usable clips.

ON SCREEN

`headline`: {head_low}-{head_high} words held all video, stating the curiosity
promise. NOT the spoken hook repeated - the hook opens the story, the headline
frames it. No punctuation beyond a comma or ellipsis.

`retention_line`: a short bottom line ONLY if this story has something worth
waiting for. Empty otherwise; on every video it stops meaning anything.

`title`: the file name a creator sees. Plain and descriptive.
"""


def gemini_available() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY", "").strip())


def write_with_gemini(prompt: str, schema, log=None):
    """Ask Gemini for the script instead. Returns a dict, or raises.

    The project has always named Gemini as the fallback for the free-tier
    text provider, and it was wired for the clip pipeline's scoring passes and
    never for script generation - so a Groq daily ceiling stopped the tool
    producing videos at all, which is the one failure a documented fallback
    exists to prevent. Groq's free tier is two hundred thousand tokens a day
    and a seven-beat script costs about five thousand.

    Deliberately a direct call rather than a route through `gemini_worker`:
    that is a subprocess with fixed modes and its own prompt templates, and
    adding a mode to it to send one string would be a much larger change than
    the problem deserves. `scene_vision` already talks to this SDK the same
    way.
    """
    say = log or (lambda message: None)
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("no Gemini key for the script fallback")

    import time

    from google import genai
    from google.genai import types as genai_types

    import scene_vision

    # A PINNED model, not the "latest" alias. `GEMINI_MODEL` is set to
    # gemini-flash-latest here and returned 503 "experiencing high demand" on
    # the first call - the same lesson `scene_vision` already learned and
    # pinned for: the alias routes to whatever is newest and therefore
    # busiest. Its pinned choice is the default, and an operator can still
    # override deliberately.
    model = (os.environ.get("STORY_GEMINI_MODEL", "").strip()
             or scene_vision.DEFAULT_MODEL)
    say(f"   ↩️ primary text provider unavailable; writing with {model}")
    client = genai.Client(api_key=key)

    attempts = 3
    for attempt in range(attempts):
        try:
            response = client.models.generate_content(
                model=model, contents=prompt,
                config=genai_types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=schema,
                    temperature=0.9,
                ))
            break
        except Exception as exc:
            # A demand spike clears in seconds. Anything else is real, and
            # waiting on it only makes the render slower.
            transient = "503" in str(exc) or "UNAVAILABLE" in str(exc) \
                or "high demand" in str(exc)
            if not transient or attempt + 1 >= attempts:
                raise
            say(f"   {model} busy; retrying in {2 * (attempt + 1)}s")
            time.sleep(2 * (attempt + 1))

    parsed = getattr(response, "parsed", None)
    if parsed is not None:
        return parsed.model_dump() if hasattr(parsed, "model_dump") else parsed
    import json
    return json.loads(response.text or "{}")


def is_rate_limited(exc: Exception) -> bool:
    """Whether this failure is the provider refusing on quota.

    Matched on the message because the OpenAI-compatible client surfaces it as
    a RuntimeError carrying the body rather than as a typed error.
    """
    text = str(exc).lower()
    return "429" in text or "rate limit" in text or "quota" in text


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

    lengths = [len(b.narration.split()) for b in beats]
    words = sum(lengths)

    # Measured against the per-beat targets rather than a loose duration
    # window. The window let scripts land anywhere from 51 to 81 seconds
    # against a 55-65 second style, because a total stated once is easy to
    # drift away from and hard to attribute when it happens.
    if style.role_profiles:
        targets = style.beat_word_targets(len(beats))
        drift = sum(abs(a - b) for a, b in zip(lengths, targets))
        if drift > max(8, 0.22 * sum(targets)):
            worst = max(range(len(lengths)),
                        key=lambda i: abs(lengths[i] - targets[i]))
            notes.append(
                f"the beats are {words} words against {sum(targets)} asked "
                f"for; beat {worst + 1} is {lengths[worst]} where "
                f"{targets[worst]} was wanted")

    spoken = words / max(60, style.words_per_minute) * 60
    if spoken < style.minimum_seconds * 0.85:
        notes.append(f"only ~{spoken:.0f}s of narration for a "
                     f"{style.target_seconds:.0f}s style")
    if spoken > style.maximum_seconds * 1.15:
        notes.append(f"~{spoken:.0f}s of narration overruns a "
                     f"{style.target_seconds:.0f}s style")

    # Uniform sentence lengths are the signature of a list of facts wearing a
    # story's clothes. Measured as spread rather than as distinct values: the
    # count version needed a three-beat script to have three IDENTICAL
    # lengths before it said anything, which is nearly never, so it silently
    # passed the exact scripts it was written to catch.
    if len(lengths) > 1:
        mean = sum(lengths) / len(lengths)
        spread = (sum((n - mean) ** 2 for n in lengths) / len(lengths)) ** 0.5
        if mean > 0 and spread / mean < 0.18:
            notes.append("every beat is nearly the same length; "
                         "the rhythm will drone")

    if style.role_profiles and not getattr(script, "headline", ""):
        notes.append("no headline")
    return notes
