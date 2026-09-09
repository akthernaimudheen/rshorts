"""story_captions.py — captions that follow the story rather than the audio.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

The existing caption pass is a good karaoke renderer: word-level timing, a
moving highlight, a consistent look. What it is not is a storyteller. Every
word gets the same weight from the first second to the last, which means the
sentence the whole video was built to deliver looks exactly like the sentence
explaining what a molecule is.

This decides HOW the captions behave for a given story, and hands the existing
renderer its settings. It does not re-implement caption rendering, and it does
not touch word timing - that machinery works.

WHAT CHANGES WITH THE STORY
---------------------------
Three things, all read from the timeline:

  size        grows through the video, so the reveal is physically larger
  grouping    tightens as intensity rises - fewer words per card near the
              pivot, because short cards read as emphasis
  emphasis    the highlight colour strengthens where the beat says it should

And one thing read from the layout: when the picture sits in a band, captions
are lifted clear of the bottom strip so they never collide with the retention
line. Both numbers come from `story_overlay.band_geometry`, so the two cannot
drift apart.

WHY NOT PER-WORD STYLING
------------------------
Because the ASS renderer styles a whole file, and per-word overrides would
mean generating the subtitle track here instead - duplicating the one part of
this pipeline that has never given trouble. The style is chosen for the video
from its strongest moment; emphasis within a line is what the highlight already
does.
"""

from __future__ import annotations

import story_overlay


def emphasis_words(script) -> list:
    """Every word the script marked as carrying meaning.

    Collected across beats and de-duplicated. Consumed by the quality score
    and available to any renderer that can weight individual words; the ASS
    pass uses its own highlight, so this is currently evidence rather than
    instruction - which is why it is returned instead of applied.
    """
    seen, out = set(), []
    for beat in (getattr(script, "beats", None) or []):
        for word in (getattr(beat, "emphasis", None) or []):
            cleaned = str(word or "").strip()
            key = cleaned.lower().strip(".,!?;:")
            if cleaned and key and key not in seen:
                seen.add(key)
                out.append(cleaned)
    return out


def plan(base: dict, script, timeline=None, style=None) -> dict:
    """Caption settings for this video. Returns `base` unchanged without a style.

    The default is the existing preset, so every render that does not opt in
    looks exactly as it did.
    """
    settings = dict(base)
    if timeline is None or style is None:
        return settings

    beats = list(getattr(timeline, "beats", []) or [])
    if not beats:
        return settings

    peak = max((beat.caption_intensity for beat in beats), default=0.5)
    opening = beats[0].caption_intensity if beats else 0.5

    low, high = getattr(style, "caption_words", (2, 6))
    # Roughly five characters a word plus a space. Grouping by characters is
    # what the renderer already does, so this converts rather than replacing
    # its logic.
    settings["max_chars"] = max(12, int(high * 6))
    # Cards turn over faster when the story is intense, which is what makes a
    # reveal feel quicker without speeding the narrator up.
    settings["max_duration"] = round(
        max(1.1, base.get("max_duration", 2.4) * (1.35 - 0.45 * peak)), 2)
    # Larger, but bounded. The renderer works in a virtual 288-high space, so
    # a size is a PERCENTAGE of frame height, not points: 28 there is nearly
    # ten per cent of the frame and produced three lines of text covering the
    # picture. 22 is about seven and a half per cent, which reads at thumbnail
    # size without becoming the video.
    settings["font_size"] = min(22, int(base.get("font_size", 18) *
                                        (1.1 + 0.2 * peak)))
    settings["border_width"] = max(base.get("border_width", 1), 2)
    settings["uppercase"] = peak >= 0.85
    # A dimmed base with a bright active word is what makes the highlight
    # read as emphasis instead of as decoration.
    settings["base_opacity"] = round(max(0.45, 0.95 - 0.5 * peak), 2)
    settings["effect"] = "pop" if peak >= 0.9 else "none"

    margin = story_overlay.caption_margin(style)
    if margin:
        settings["margin_v"] = margin

    settings["_story"] = {
        "peakIntensity": round(peak, 3),
        "openingIntensity": round(opening, 3),
        "wordsPerCard": [low, high],
        "emphasis": emphasis_words(script),
    }
    return settings


def describe(settings: dict) -> str:
    story = settings.get("_story") or {}
    if not story:
        return "captions: default preset"
    return (f"captions: {settings['font_size']}px, "
            f"{settings['max_chars']} chars/card, "
            f"{settings['max_duration']}s max, "
            f"peak {story.get('peakIntensity')}, "
            f"{len(story.get('emphasis') or [])} emphasis words")
