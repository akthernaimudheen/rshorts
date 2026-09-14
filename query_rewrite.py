"""query_rewrite.py — when a precise search finds nothing, search differently.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

Raising the candidate budget from three to six moved the unresolved-shot rate
from 5-in-8 to 4-in-7 and doubled the vision spend to do it. That is the shape
of a wrong fix: the remaining failures were not clips the ranking had buried,
they were queries with almost no matching stock in existence. "triage board
with coloured stickers" returns whiteboards and calendars however deep you
look, because the thing itself is not in the libraries. Looking harder cannot
find footage that is not there; asking for something else that is there can.

WHAT THIS IS ALLOWED TO CHANGE
------------------------------
The SEARCH, and only the search. This module takes a requirement and returns
search phrases. It cannot return narration, and it is never given a way to
write any: the beat's words are passed in as read-only context so the rewrite
knows what the picture has to support, and the only thing that comes back is a
list of queries. Rewriting a claim to fit the footage would be inventing facts
to suit a stock library, which is the one failure worse than an unillustrated
scene.

The requirement is likewise fixed. Subject, action, setting and the forbidden
substitutions are handed to the rewriter as constraints it must satisfy, and
every returned query is checked against them before use. A rewrite that
proposes a forbidden substitution is discarded, not obeyed - otherwise this
becomes an elaborate way of loosening verification, and the airport comes
back.

IT DOES NOT BUY MORE LOOKING
----------------------------
The caller splits its existing per-shot candidate budget between the first
search and the rewritten one. Total inspections per shot are unchanged. The
claim being tested is that the same budget spent on a better query beats the
same budget spent on a worse one - which is only a real test if the budget is
actually the same.

WHEN NOTHING LITERAL EXISTS
---------------------------
Two honest ways out, both of which the rewriter may choose and both of which
are labelled:

  sequence      several concrete shots that together carry an idea no single
                clip depicts. A board of coloured stickers becomes hands
                moving notes, a wall of notes, a close-up of one being placed.

  illustration  a diagram, animation or graphic standing in for something
                unfilmable. Legitimate, but it is not documentary footage of
                the thing, so it is recorded as an illustration and says so.

Anything still unresolved after that stays marked "Needs scene review". A
rewrite is another attempt, not a lower bar.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import List

from pydantic import BaseModel, Field

import scene_vision

DIRECT = "direct"
SEQUENCE = "sequence"
ILLUSTRATION = "illustration"
STRATEGIES = (DIRECT, SEQUENCE, ILLUSTRATION)

# One per shot. A second rewrite would be guessing against the same evidence,
# and the cost is a model call on every shot that fails - which, on a bad
# topic, is every shot.
MAX_REWRITES_PER_SHOT = 1


def _int(name: str, default: int, maximum: int) -> int:
    try:
        value = int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default
    return max(1, min(value, maximum))


def enabled() -> bool:
    """Off unless an operator turns it on.

    This changes which footage ships, and a default of on would have changed
    production the moment it merged. Measured in an isolated preview first;
    the switch flips when the videos have been looked at, not when the code
    lands. With it off, `_one_shot` reserves no budget and the search behaves
    exactly as it did before this module existed.
    """
    return (os.environ.get("QUERY_REWRITE_ENABLED", "false").strip().lower()
            in {"1", "true", "yes", "on"})


def max_queries() -> int:
    """How many replacement phrases one rewrite may return.

    Three, matching the ladder `fetch` already accepts - it truncates to three
    anyway, so a larger number would only mean paying for tokens that get
    dropped.
    """
    return _int("QUERY_REWRITE_MAX_QUERIES", 3, 5)


# --------------------------------------------------------------------------- #
# evidence
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Rejection:
    """One candidate that was looked at and turned down.

    `detail` is the useful part: the verifier already wrote down what it
    actually saw - "an empty hospital corridor", "a busy airport concourse" -
    and that is evidence about what this query RETURNS, which is exactly what
    a better query has to avoid. It costs nothing extra; the pipeline was
    already collecting it and throwing it away.
    """
    query: str = ""
    reason: str = ""
    detail: str = ""

    def describe(self) -> str:
        label = scene_vision._LABELS.get(self.reason, self.reason or "rejected")
        seen = (self.detail or "").strip()
        line = f'"{self.query}" -> {label}'
        if seen:
            line += f"; the clip showed: {seen[:160]}"
        return line


@dataclass
class Rewrite:
    """The result of one rewrite. Queries only - never narration."""
    queries: List[str] = field(default_factory=list)
    strategy: str = DIRECT
    note: str = ""

    def __bool__(self) -> bool:
        return bool(self.queries)

    def is_illustration(self) -> bool:
        return self.strategy == ILLUSTRATION


NOTHING = Rewrite()


# --------------------------------------------------------------------------- #
# the ask
# --------------------------------------------------------------------------- #

class _Reply(BaseModel):
    queries: List[str] = Field(default_factory=list)
    strategy: str = DIRECT
    note: str = ""


PROMPT_VERSION = "1"

PROMPT = """A stock-footage search failed and needs different search terms.

THE LINE THE PICTURE HAS TO SUPPORT (read-only - you are not rewriting it):
{narration}

WHAT THE FOOTAGE MUST SHOW (these are fixed and cannot be relaxed):
{requirement}

SEARCHES ALREADY TRIED, AND WHAT THEY ACTUALLY RETURNED:
{evidence}

Write up to {count} NEW stock-library search phrases likely to find footage
that satisfies the requirement above.

Rules:
- Each phrase is 2 to 6 plain words, the kind of thing indexed by a stock
  library: concrete, visual, no punctuation, no quotes, no boolean operators.
- Do not repeat a search already tried, and do not simply reword one that
  returned the wrong thing - the evidence says what those return.
- The requirement is not negotiable. Do not propose anything on the forbidden
  list, and do not propose something that satisfies the words while losing the
  subject, the action or the setting.
- Prefer what stock libraries actually hold: everyday, filmable moments with concrete actions.
  Prefer action-oriented queries (e.g. 'person opening shop door', 'employee entering spreadsheet data').
  Never propose abstract emotions, 3D animations, cartoons, or metaphors.
  Abstract, branded, or rarely-filmed specifics do not exist as footage no
  matter how they are phrased.

Then choose a strategy:
- "direct": one of your phrases should find the required shot.
- "sequence": no single clip shows this, but the phrases together form a
  coherent run of related shots that carries the idea.
- "illustration": this cannot be filmed, so the phrases look for a diagram,
  animation or graphic instead. Only choose this when real footage genuinely
  does not exist - it will be labelled as an illustration to the viewer.

"note" is one short sentence on why the earlier searches failed.

Return JSON: {{"queries": [...], "strategy": "...", "note": "..."}}"""


def _evidence_block(rejections, tried) -> str:
    lines = [r.describe() for r in rejections if r.query or r.detail]
    seen = {r.query.strip().lower() for r in rejections}
    for query in tried:
        if str(query).strip().lower() not in seen:
            lines.append(f'"{query}" -> nothing usable came back')
    return "\n".join(f"- {line}" for line in lines) or "- (no candidates at all)"


# --------------------------------------------------------------------------- #
# validation: the rewrite is a suggestion, not an instruction
# --------------------------------------------------------------------------- #

_WORD = re.compile(r"[a-z0-9]+")


def _words(text: str) -> set:
    return set(_WORD.findall(str(text or "").lower()))


def acceptable(query: str, must_show, tried) -> tuple:
    """Whether one proposed query may be used, and why not if it may not.

    The model is asked to respect the requirement; this is what makes it so.
    Without a check here a rewrite is just a channel for relaxing the contract
    one phrasing at a time.
    """
    text = " ".join(str(query or "").split())
    if not text:
        return False, "empty"
    if len(text) > 100:
        return False, "too long for a stock query"
    tokens = _WORD.findall(text.lower())
    if len(tokens) < 2:
        return False, "not a search phrase"
    if len(tokens) > 8:
        return False, "reads as a sentence, not a query"
    if text.lower() in {str(q).strip().lower() for q in (tried or [])}:
        return False, "already tried"
    for banned in (getattr(must_show, "forbidden", ()) or ()):
        banned_words = _words(banned)
        if banned_words and banned_words <= set(tokens):
            return False, f"proposes the forbidden substitution {banned!r}"
    return True, ""


def _clean(reply, must_show, tried, log) -> Rewrite:
    strategy = str(getattr(reply, "strategy", "") or "").strip().lower()
    if strategy not in STRATEGIES:
        strategy = DIRECT
    kept = []
    for candidate in (getattr(reply, "queries", None) or []):
        text = " ".join(str(candidate or "").split())
        ok, why = acceptable(text, must_show, list(tried) + kept)
        if not ok:
            if why != "empty":
                log(f"   rewrite discarded {text!r}: {why}")
            continue
        kept.append(text)
        if len(kept) >= max_queries():
            break
    note = " ".join(str(getattr(reply, "note", "") or "").split())[:200]
    return Rewrite(queries=kept, strategy=strategy, note=note)


def rewrite(must_show, tried, rejections, narration: str = "",
            log=print, memo=None) -> Rewrite:
    """Fresh search phrases for a requirement the tried queries did not meet.

    Returns `NOTHING` on any failure - no key, a model error, a reply that
    survives no validation. A rewrite is an optimisation; a shot that cannot
    get one falls back to exactly the behaviour that existed before.

    `memo` is an optional per-job dict. Every shot inside one beat shares that
    beat's requirement, so without it a three-shot beat pays for three rewrites
    and gets three near-identical answers back - which a real run did, on the
    beat that needed rewriting most. The shots still end up with different
    footage because the caller already excludes assets used elsewhere.
    """
    say = log or (lambda message: None)
    if not enabled():
        return NOTHING
    if must_show is None or must_show.is_empty():
        # Nothing to preserve means nothing to rewrite towards, and a rewrite
        # with no constraints is just a second guess.
        return NOTHING

    if memo is not None:
        cached = memo.get(must_show.identity())
        if cached is not None:
            if cached:
                say(f"   reusing this beat's rewritten search: "
                    f"{', '.join(repr(q) for q in cached.queries)}")
            return cached

    import llm_backend
    if not llm_backend.active():
        return NOTHING

    prompt = PROMPT.format(
        narration=" ".join(str(narration or "").split())[:400] or "(not given)",
        requirement=must_show.describe(),
        evidence=_evidence_block(rejections or [], tried or []),
        count=max_queries())
    try:
        parsed, _cost = llm_backend.generate_json(prompt, _Reply)
        reply = _Reply.model_validate(parsed)
    except Exception as exc:
        say(f"   query rewrite unavailable: {type(exc).__name__}")
        return NOTHING

    result = _clean(reply, must_show, tried or [], say)
    # Remembered even when it is empty: a requirement the model had nothing
    # useful for will have nothing useful for the next shot of the same beat
    # either, and asking again just spends another call to be told so.
    if memo is not None:
        memo[must_show.identity()] = result
    if not result:
        say("   query rewrite produced nothing usable")
        return NOTHING
    say(f"   rewrote the search ({result.strategy}): "
        f"{', '.join(repr(q) for q in result.queries)}")
    if result.note:
        say(f"   why the first search failed: {result.note}")
    return result
