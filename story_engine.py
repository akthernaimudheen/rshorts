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


# Patterns that indicate a hypothetical thought experiment rather than a
# factual explainer. Matched case-insensitively against the topic string.
_HYPOTHETICAL_PATTERNS = (
    "what if", "what happens if", "what would happen",
    "could you survive", "imagine you", "if you were",
    "if humans", "if earth", "if the sun", "if everyone",
    "travel back in time", "travel to the past", "time travel",
    "nobody aged", "stopped aging", "never died", "lived forever",
    "spent one week in", "spent a day in", "dropped into",
    "shaped like a", "was flat", "was a donut",
)


def detect_content_mode(topic: str, explicit_mode: str = "") -> str:
    """Pick the content mode from the topic when the creator did not choose.

    A prompt starting with 'What if you spent one week in Ancient Greece'
    is a thought experiment, not a factual claim, and sending it through
    the factual straitjacket ('every claim must be true, never invent')
    produces a dry lecture on why the premise is impossible rather than the
    visceral scenario the viewer came for.

    If the creator explicitly chose a mode (other than 'auto', 'realistic', or ''),
    that wins. Otherwise the topic is tested against known hypothetical patterns.
    """
    mode = str(explicit_mode or "").strip().lower()
    if mode not in ("", "realistic", "auto"):
        return mode
    lowered = topic.lower().strip()
    for pattern in _HYPOTHETICAL_PATTERNS:
        if pattern in lowered:
            return "hypothetical_curiosity"
    return "realistic"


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
    if mode == "hypothetical_curiosity":
        return ("This topic is a HYPOTHETICAL THOUGHT EXPERIMENT / CATASTROPHIC SCENARIO.\n"
                "- Structure the narrative as a clear, high-stakes countdown or cascading domino stages of disaster "
                "(e.g., 'Four: The sky goes pitch black...', 'Number three: Everything freezes... Brrr.', "
                "'Number two: Photosynthesis stops...', 'Number one: Earth floats into deep space...').\n"
                "- Commit to the premise completely with extreme, physical consequences.\n"
                "- Plain, crystal-clear conversational English: write for an everyday listener (6th-grade reading level), NOT a science journal.\n"
                "- Explain each step simply and plainly: what happens first, what happens next, and what happens after that.\n"
                "- Spoken conversational delivery: short punchy sentences (< 12 words each). "
                "Include natural spoken punctuation and emotional reactions ('Brrr.', 'Suddenly, nighttime is permanent.', 'A lonely, frozen world.').\n"
                "- Include concrete physical numbers and timeframes: 'within eight minutes and twenty seconds', "
                "'minus one hundred degrees Celsius', 'within days'.\n"
                "- NEVER write run-on sentences or academic clauses. NEVER give boring textbook disclaimers like 'this is impossible'.")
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
    # Smart mode detection: hypothetical topics get the curiosity mode
    # automatically instead of the factual straitjacket.
    content_mode = detect_content_mode(topic, content_mode)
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

- SIMPLICITY & CLARITY FIRST:
  * Write at a 6th-grade listening level. Use simple, everyday words.
  * Strictly avoid abstract philosophical metaphors or dense physics terminology (e.g. do NOT say "Earth loses its anchor", "living on borrowed time", or "atmosphere collapses and snows").
  * Tell a crystal-clear, step-by-step story: what happens first, what happens next, and why it matters.
  * The listener should instantly understand every sentence without having to think twice.
- Short, punchy sentences. Maximum 10-12 words per sentence. Never write a run-on sentence.
- NO semicolons. Break compound thoughts into separate sentences.
- Use natural spoken pacing, contractions ('you\'d', 'wouldn\'t', 'it\'s'), and punchy conversational interjections.
- Hit each beat's stated word count. Vary sentence length inside it.
- Important word at the END of its clause - the end carries emphasis for free.
- Numbers as words: "twenty", not "20"; "eight minutes twenty seconds", "minus one hundred degrees".
- One rhetorical question in the script, beat one only.

`emphasis`: up to 3 words FROM THIS BEAT, copied exactly - the name, the
number, the surprising word. The words a viewer would need with sound off.

THE PICTURE

`visual_scales`: the ladder this topic's images climb, closest to widest, 5-7
rungs that exist for THIS subject. Bread has no cosmic scale.
    a drug      molecule / bloodstream / tissue / brain / neuron / network
    a bridge    bolt / deck / span / structure / valley / weather system
Per beat, `visual_scale` is its rung. Move outwards as the story deepens.

`visual_mode`: literal (point a camera at it) or cinematic B-roll footage.

VISUAL SEARCHES — where most scripts fail. Stock video libraries (Pexels, Pixabay) index REAL PHYSICAL CINEMATIC FOOTAGE.
They do NOT have 3D science animations, abstract diagrams, or metaphorical artwork.

- Queries must be PHYSICAL, TANGIBLE, and DIRECTLY FILMABLE (2-3 words).
- NO drama words or camera modifiers in visual queries: do NOT use 'sudden', 'catastrophic', 'terrifying', 'extreme', 'complete', 'timelapse', 'slow motion', 'hyperlapse'.
  * BAD:  'sudden city blackout timelapse' (stock engines match 'city' and 'timelapse', returning busy highway traffic!)
  * GOOD: 'dark city night' or 'blackout city night' (returns true darkness!)
  * BAD:  'catastrophic dying plant timelapse'
  * GOOD: 'withered dead plant'
  * BAD:  'terrifying frozen ocean blocks'
  * GOOD: 'frozen ocean ice winter'
- If describing darkness or cosmic events -> 'solar eclipse dark sky', 'dark city night', 'planet earth in space', 'starry night sky deep space'.
- If describing extreme cold -> 'snow blizzard wind storm', 'frozen lake ice winter', 'frost on window ice'.
- If describing ecosystem collapse -> 'withered dead plant', 'withered dead crops field', 'dead trees winter forest'.
- If describing rogue planetary motion -> 'planet earth space dark', 'orbiting planet deep space', 'stars galaxy space'.
- STRICTLY FORBIDDEN in visual queries: 'animation', 'diagram', 'cross-section', 'bloom', 'field lines', 're-birth', 'rebirth', 'infographic', 'rendering', 'drawing', 'illustration'.
- `visual_shots`: 2-4 distinct, chronological physical camera scenes tracking the sentences of this beat in narrative order (e.g. darkness falling -> frost on city window -> winter frozen forest).
- Always provide 2-3 distinct, filmable `visual_alternatives` that stock libraries definitely have.
- Structure each shot query as: [NOUN] + [VISUAL STATE] (2-3 words). Never the narration sentence.
- `story_context`: one sentence naming the world the whole video lives in.
- `must_show_setting`: the world THIS beat must be in.
- `forbidden_substitutions`: up to 3 plausible wrong answers your query could innocently return.

ON SCREEN

`headline`: {head_low}-{head_high} UPPERCASE words. Bold, punchy, high-intrigue.
Think YouTube Shorts thumbnail text: "DONUT EARTH", "SURVIVING TIME TRAVEL",
"ONE WEEK IN ANCIENT GREECE", "STOP AGING FOREVER". NOT the spoken hook
repeated. NOT an academic summary. The headline is a BADGE the viewer reads
in the first half-second — it must be instantly scannable and create curiosity
on its own. No punctuation.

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

    model = (os.environ.get("STORY_GEMINI_MODEL", "").strip()
             or scene_vision.DEFAULT_MODEL)
    say(f"   ✨ writing script with {model}")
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
