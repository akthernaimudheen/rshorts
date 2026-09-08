"""story_quality.py — is this script worth rendering?

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

A render costs several minutes, dozens of vision calls and a narration bill.
Finding out afterwards that the script was a competent list of facts is an
expensive way to learn it. This scores the script BEFORE any of that is spent.

THE SCORE HAS TO BE ABLE TO SAY NO
----------------------------------
A metric that returns eight out of ten for everything is decoration. Each
dimension here is computed from something structural and checkable - sentence
length variance, whether the closing line shares vocabulary with the opening,
whether the visual scales actually move - and every one of them has a way to
score badly. Two of them, `hookStrength` and `revealStrength`, routinely will:
a story that fails those is exactly the story not worth rendering.

WHAT IT DELIBERATELY CANNOT JUDGE
---------------------------------
Whether the topic is interesting, whether a claim is true, or whether the
footage will be any good - none of which is knowable from the script. It
measures SHAPE. A perfectly-shaped script about a boring subject scores well
and deserves to; that is a topic problem, and pretending a number can catch it
would make the number worse at the job it can do.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import story_engine
import story_style

# Words that carry no information but pad a sentence to sound complete. Their
# density is a decent proxy for prose written to be read rather than spoken.
_FILLER = {
    "basically", "essentially", "actually", "really", "very", "quite",
    "simply", "just", "literally", "certainly", "obviously", "clearly",
    "moreover", "furthermore", "additionally", "however", "therefore",
    "thus", "hence", "indeed", "notably", "importantly",
}

_STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "of", "to", "in", "on", "at", "for",
    "with", "is", "it", "its", "that", "this", "you", "your", "they", "them",
    "their", "as", "by", "from", "not", "no", "so", "if", "then", "than",
    "into", "out", "up", "down", "was", "were", "be", "been", "are", "will",
    "can", "could", "would", "should", "what", "when", "how", "why", "all",
}

# Question and withholding markers. A story that never opens a gap has no
# reason for a second beat.
_GAP_MARKERS = (
    "but", "until", "except", "yet", "still", "somehow", "something",
    "underneath", "beneath", "hidden", "actually", "turns out", "the catch",
    "here is why", "here's why", "the reason", "what nobody", "no one knows",
)


def _words(text: str) -> list:
    return re.findall(r"[a-z0-9']+", str(text or "").lower())


def _content_words(text: str) -> set:
    return {word for word in _words(text)
            if word not in _STOPWORDS and len(word) > 3}


def _clamp(value: float) -> float:
    return round(max(0.0, min(10.0, value)), 1)


@dataclass
class QualityReport:
    scores: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    overall: float = 0.0

    def weakest(self, count: int = 3) -> list:
        return sorted(self.scores.items(), key=lambda item: item[1])[:count]

    def as_dict(self) -> dict:
        return {"storyQualityScore": self.overall,
                "scores": dict(self.scores),
                "notes": list(self.notes),
                "weakest": [{"dimension": name, "score": score}
                            for name, score in self.weakest()]}

    def summary(self) -> str:
        worst = ", ".join(f"{name} {score}" for name, score in self.weakest())
        return f"story quality {self.overall}/10 (weakest: {worst})"


# --------------------------------------------------------------------------- #
# individual dimensions
# --------------------------------------------------------------------------- #

def _hook_strength(beats, notes) -> float:
    if not beats:
        return 0.0
    text = beats[0].narration
    words = _words(text)
    score = 7.0
    dead = story_engine.hook_is_dead(text)
    if dead:
        score -= 5.0
        notes.append(f"hook opens with the dead phrase '{dead}'")
    if len(words) > 24:
        score -= 2.0
        notes.append("hook is too long to land in five seconds")
    elif len(words) < 5:
        score -= 1.5
        notes.append("hook is too short to open anything")
    # A hook that states a complete fact has closed its own gap.
    if not any(marker in text.lower() for marker in
               ("?", "but", "something", "nobody", "never", "why", "how",
                "until", "actually", "hidden", "changes", "happens")):
        score -= 1.5
        notes.append("hook states a fact rather than opening a question")
    if any(word in _FILLER for word in words[:4]):
        score -= 0.5
    return _clamp(score)


def _curiosity_gap(beats, notes) -> float:
    """Does each beat leave something unresolved?"""
    if len(beats) < 2:
        return 0.0
    opened = 0
    for beat in beats[:-1]:
        lowered = beat.narration.lower()
        if "?" in lowered or any(m in lowered for m in _GAP_MARKERS):
            opened += 1
    ratio = opened / max(1, len(beats) - 1)
    if ratio < 0.4:
        notes.append("most beats resolve themselves; nothing pulls the "
                     "viewer forward")
    return _clamp(3.0 + 7.0 * ratio)


def _narrative_progression(beats, notes) -> float:
    """Do consecutive beats build, or restate?

    Measured as vocabulary movement: a beat that shares almost everything with
    the one before it is rephrasing, and one that shares nothing has changed
    the subject. Both are failures, in opposite directions.
    """
    if len(beats) < 2:
        return 0.0
    scores, repeated = [], 0
    for previous, current in zip(beats, beats[1:]):
        before = _content_words(previous.narration)
        after = _content_words(current.narration)
        if not before or not after:
            scores.append(0.5)
            continue
        overlap = len(before & after) / len(before | after)
        # Calibrated against real scripts rather than intuition. The first
        # version treated anything under 0.05 as a change of subject and
        # scored a well-written story BELOW one with two identical beats -
        # prose that advances genuinely does share very few content words
        # between consecutive sentences, so a low overlap is normal and only
        # a HIGH one is diagnostic.
        if overlap >= 0.75:
            scores.append(0.05)
            repeated += 1
        elif overlap > 0.55:
            scores.append(0.45)
        else:
            scores.append(1.0)
    value = sum(scores) / len(scores)
    if repeated:
        notes.append(f"{repeated} beat restates the one before it almost "
                     f"word for word")
    elif value < 0.7:
        notes.append("beats rephrase each other rather than advancing")
    return _clamp(10.0 * value)


def _information_density(beats, notes) -> float:
    words = [word for beat in beats for word in _words(beat.narration)]
    if not words:
        return 0.0
    filler = sum(1 for word in words if word in _FILLER) / len(words)
    if filler > 0.05:
        notes.append("padded with filler words")
    return _clamp(10.0 - filler * 90.0)


def _spoken_naturalness(beats, notes) -> float:
    text = " ".join(beat.narration for beat in beats)
    score = 8.5
    if re.search(r"[;()\[\]]", text):
        score -= 1.5
        notes.append("punctuation a narrator cannot speak")
    if re.search(r"\d", text):
        score -= 1.0
        notes.append("digits rather than words; the voice will read them oddly")
    formal = sum(1 for word in _words(text)
                 if word in {"moreover", "furthermore", "additionally", "thus",
                             "hence", "therefore"})
    if formal:
        score -= min(3.0, formal * 1.2)
        notes.append("written-register connectives sound wrong out loud")
    if text.count("?") > 1:
        score -= 1.0
        notes.append("more than one rhetorical question nags")
    return _clamp(score)


def _narration_rhythm(beats, notes) -> float:
    """Variance in sentence length. Uniform lengths drone."""
    lengths = [len(_words(beat.narration)) for beat in beats]
    if len(lengths) < 2:
        return 5.0
    mean = sum(lengths) / len(lengths)
    if mean <= 0:
        return 0.0
    spread = (sum((value - mean) ** 2 for value in lengths) / len(lengths)) ** 0.5
    ratio = spread / mean
    if ratio < 0.15:
        notes.append("every beat is the same length; the read will flatten")
    return _clamp(2.0 + 26.0 * min(ratio, 0.32))


def _visual_continuity(beats, notes) -> float:
    queries = [b.visual_query for b in beats if b.visual_query]
    if not queries:
        return 0.0
    unique = len({q.lower() for q in queries})
    if unique < len(queries):
        notes.append("a visual query is repeated across beats")
    # Abstractions that stock libraries cannot answer.
    abstract = sum(1 for query in queries
                   if not _content_words(query) or len(_words(query)) < 2)
    if abstract:
        notes.append(f"{abstract} query names an idea rather than a subject")
    return _clamp(10.0 - 3.0 * (len(queries) - unique) - 2.5 * abstract)


def _visual_alignment(beats, notes) -> float:
    """Does the query share meaning with the line it illustrates?"""
    scored = []
    for beat in beats:
        narration = _content_words(beat.narration)
        query = _content_words(beat.visual_query)
        contract = _content_words(
            f"{getattr(beat, 'must_show_subject', '')} "
            f"{getattr(beat, 'must_show_action', '')}")
        if not query:
            scored.append(0.0)
            continue
        # A conceptual shot is allowed to share nothing with the words - it is
        # visualising something the words only describe - so it is judged on
        # having a stated contract instead.
        if str(getattr(beat, "visual_mode", "")).lower() == "conceptual":
            scored.append(1.0 if contract else 0.55)
            continue
        hit = bool(query & (narration | contract))
        scored.append(1.0 if hit else 0.3)
    if not scored:
        return 0.0
    value = sum(scored) / len(scored)
    if value < 0.7:
        notes.append("visuals do not connect to what is being said")
    return _clamp(10.0 * value)


def _scale_progression(script, beats, notes) -> float:
    scales = [str(getattr(b, "visual_scale", "") or "").lower() for b in beats]
    stated = [s for s in scales if s]
    if not stated:
        notes.append("no visual scale progression; the picture will not grow")
        return 3.0
    ladder = [str(rung).lower()
              for rung in (getattr(script, "visual_scales", None) or [])]
    order = ladder or list(story_style.SCALES)
    positions = [order.index(s) for s in stated if s in order]
    if len(positions) < 2:
        return 4.0
    forward = sum(1 for a, b in zip(positions, positions[1:]) if b >= a)
    ratio = forward / max(1, len(positions) - 1)
    if ratio < 0.7:
        notes.append("the picture moves inwards and outwards at random")
    spread = (max(positions) - min(positions)) / max(1, len(order) - 1)
    if spread < 0.3:
        notes.append("every shot sits at the same scale")
    return _clamp(3.0 + 4.0 * ratio + 3.0 * spread)


def _reveal_strength(beats, roles, notes) -> float:
    """Is there a turn, and does it land late enough to be one?"""
    if story_style.REVEAL not in roles:
        return 5.0
    index = roles.index(story_style.REVEAL)
    position = index / max(1, len(beats) - 1)
    score = 5.0
    if position < 0.45:
        score -= 2.0
        notes.append("the reveal arrives too early to feel earned")
    else:
        score += 2.0
    text = beats[index].narration.lower() if index < len(beats) else ""
    if any(marker in text for marker in
           ("actually", "in fact", "the truth", "really", "instead", "not",
            "never", "opposite", "reason")):
        score += 2.0
    else:
        notes.append("the reveal beat does not read as a turn")
    if len(_words(text)) > 30:
        score -= 1.0
    return _clamp(score)


def _ending_payoff(script, beats, notes) -> float:
    """Does the last line reach back to the first?"""
    if len(beats) < 2:
        return 0.0
    opening = _content_words(beats[0].narration)
    closing_text = beats[-1].narration
    closing = _content_words(closing_text)
    score = 4.0
    shared = opening & closing
    if shared:
        score += 3.5
    else:
        notes.append("the closing line does not reconnect to the opening")
    lowered = closing_text.lower()
    if any(dead in lowered for dead in
           ("thanks for watching", "subscribe", "follow for more",
            "that's how it works", "in conclusion", "to sum up")):
        score -= 4.0
        notes.append("the ending is a sign-off, not a payoff")
    if len(_words(closing_text)) <= 18:
        score += 1.5
    else:
        notes.append("the final line is too long to be quotable")
    return _clamp(score)


def _caption_emphasis(beats, notes) -> float:
    marked = sum(1 for beat in beats
                 if (getattr(beat, "emphasis", None) or []))
    if not beats:
        return 0.0
    ratio = marked / len(beats)
    if ratio < 0.5:
        notes.append("few beats name the words that carry their meaning")
    # An emphasis word that is not in the narration cannot be emphasised.
    stray = 0
    for beat in beats:
        spoken = set(_words(beat.narration))
        for word in (getattr(beat, "emphasis", None) or []):
            if not (set(_words(word)) & spoken):
                stray += 1
    if stray:
        notes.append(f"{stray} emphasis word is not in its own narration")
    return _clamp(3.0 + 7.0 * ratio - 1.5 * stray)


def _headline(script, beats, notes, style) -> float:
    headline = str(getattr(script, "headline", "") or "").strip()
    if not headline:
        notes.append("no headline; nothing frames the video on screen")
        return 2.0
    words = _words(headline)
    low, high = getattr(style, "headline_words", (5, 10))
    score = 8.0
    if not low <= len(words) <= high:
        score -= 2.0
        notes.append(f"headline is {len(words)} words; wanted {low}-{high}")
    if beats and _content_words(headline) == _content_words(beats[0].narration):
        score -= 2.5
        notes.append("headline just repeats the spoken hook")
    return _clamp(score)


# --------------------------------------------------------------------------- #
# the report
# --------------------------------------------------------------------------- #

# Weighted towards the things that decide whether anyone watches to the end.
# A script can be tidy on every axis and still fail if the hook is flat.
_WEIGHTS = {
    "hookStrength": 2.0,
    "curiosityGap": 1.8,
    "narrativeProgression": 1.6,
    "revealStrength": 1.6,
    "endingPayoff": 1.4,
    "narrationRhythm": 1.0,
    "spokenNaturalness": 1.0,
    "visualNarrationAlignment": 1.2,
    "visualScaleProgression": 0.9,
    "visualContinuity": 0.8,
    "informationDensity": 0.7,
    "captionEmphasis": 0.6,
    "headlineQuality": 0.6,
}


def score(script, style=None) -> QualityReport:
    """Score one script. Never raises - a scorer that fails a render is worse
    than no scorer."""
    style = style or story_style.get(None)
    beats = list(getattr(script, "beats", []) or [])
    notes: list = []
    if not beats:
        return QualityReport(scores={}, notes=["no beats"], overall=0.0)

    roles = story_style.plan_roles(style, len(beats))
    scores = {
        "hookStrength": _hook_strength(beats, notes),
        "curiosityGap": _curiosity_gap(beats, notes),
        "narrativeProgression": _narrative_progression(beats, notes),
        "informationDensity": _information_density(beats, notes),
        "spokenNaturalness": _spoken_naturalness(beats, notes),
        "narrationRhythm": _narration_rhythm(beats, notes),
        "visualContinuity": _visual_continuity(beats, notes),
        "visualNarrationAlignment": _visual_alignment(beats, notes),
        "visualScaleProgression": _scale_progression(script, beats, notes),
        "revealStrength": _reveal_strength(beats, roles, notes),
        "endingPayoff": _ending_payoff(script, beats, notes),
        "captionEmphasis": _caption_emphasis(beats, notes),
        "headlineQuality": _headline(script, beats, notes, style),
    }
    total = sum(scores[name] * weight for name, weight in _WEIGHTS.items()
                if name in scores)
    divisor = sum(weight for name, weight in _WEIGHTS.items() if name in scores)
    overall = round(total / max(0.001, divisor), 1)
    return QualityReport(scores=scores, notes=notes, overall=overall)


def acceptable(report: QualityReport, floor: float = 5.5) -> bool:
    """Whether this is worth the spend.

    Deliberately a low bar and a separate decision from the score itself. The
    number exists to explain WHY a video is weak; refusing to render is a
    product choice on top of that, and the caller makes it.
    """
    return report.overall >= floor
