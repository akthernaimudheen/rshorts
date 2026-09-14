"""story_overlay.py — the frame around the picture.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

`script.hook` was written into the export's metadata and never drawn. The one
sentence written to make somebody stop scrolling existed only in a JSON field.

This draws it, and does so by making room rather than by covering the shot.
The picture is scaled into a centre band with the headline above it and the
retention line below, so text sits on background instead of on a face. The
alternative - overlaying on full-bleed video - is what produces the familiar
result of a caption landing across the subject of every third clip.

The band is a style choice, not a law. `layout="full"` keeps the old
full-frame render exactly as it was, which is what every existing video used
and what a style without a headline should still get.

WHY THE TEXT IS DRAWN WITH drawtext AND NOT ASS
-----------------------------------------------
Captions are already an ASS subtitle track burned in a later pass, and they
move. The headline does not: it is one string, on screen for the entire video,
positioned in a band whose geometry this module owns. Expressing it as a
subtitle would mean two systems computing the same safe area and eventually
disagreeing about it.
"""

from __future__ import annotations

import os
import subprocess

from ffmpeg_utils import QUALITY, escape_filter_value, video_encode_args

W, H = 1080, 1920

# Yellow reads as "annotation" rather than "part of the picture", which is
# what a persistent frame should read as. High contrast on the black band and
# legible at thumbnail size.
HEADLINE_COLOUR = "#FFD84D"
RETENTION_COLOUR = "#FFD84D"


_REPO_FONTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")


def _font_file() -> str:
    """A font ffmpeg can definitely load.

    drawtext takes a FILE, not a fontconfig name, and a missing one fails the
    whole render rather than falling back - so this checks rather than hopes.
    Anton first: it is a condensed display face and a headline held for sixty
    seconds wants to be read at thumbnail size, which a body font is not
    designed for.
    """
    for candidate in (
        os.path.join(_REPO_FONTS, "Anton-Regular.ttf"),
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if os.path.isfile(candidate):
            return candidate
    return ""


def wrap(text: str, per_line: int = 26, lines: int = 2) -> list:
    """Break a headline into at most `lines`, losing no words.

    The obvious greedy version drops whatever does not fit, which silently
    changes what the headline says - "One tiny molecule can temporarily change
    your brain" became "…temporarily change your", which promises something
    else entirely. So the line width grows until every word fits instead.
    """
    words = str(text or "").split()
    if not words:
        return []
    longest = max(len(word) for word in words)
    # Wide enough that the text can always be laid out; never narrower than
    # the longest single word, which cannot be broken.
    width = max(per_line, longest, -(-len(" ".join(words)) // max(1, lines)))

    while True:
        out, current = [], ""
        for word in words:
            candidate = f"{current} {word}".strip()
            if len(candidate) > width and current:
                out.append(current)
                current = word
            else:
                current = candidate
        if current:
            out.append(current)
        if len(out) <= lines:
            return out
        width += 2


def band_geometry(style) -> dict:
    """Where the picture sits, and how much room the text gets.

    Returned as one dict so the scaler, the headline and the captions are all
    reading the same numbers. Two places computing a safe area independently
    is how text ends up half a band out of position.
    """
    top = max(0.0, min(0.3, float(getattr(style, "band_top", 0.14))))
    bottom = max(0.0, min(0.3, float(getattr(style, "band_bottom", 0.12))))
    top_px = int(H * top)
    bottom_px = int(H * bottom)
    return {
        "top": top_px,
        "bottom": bottom_px,
        "video_height": H - top_px - bottom_px,
        "video_y": top_px,
    }


def banded(style) -> bool:
    return str(getattr(style, "layout", "full")).lower() == "banded"


def _apply_floating_headline(source: str, out_path: str, headline: str,
                              log=None) -> str:
    """Draw a floating headline pill on a full-screen video. Never raises.

    For full-screen (non-banded) styles like VIRAL_WHAT_IF: no letterbox bars,
    the headline sits as a translucent rounded badge near the top of the frame
    so the viewer reads it in the first half-second without it covering the
    subject.
    """
    say = log or (lambda message: None)
    lines = wrap(headline, per_line=22, lines=2)
    if not lines:
        return source
    font = _font_file()
    if not font:
        say("   no usable font for the floating headline; skipping")
        return source

    filters = []
    # Semi-transparent dark rounded-rect backing behind the headline text.
    # Drawn as a filled rectangle with padding; true rounded corners would
    # require libass or a complex mask, and a straight box with shadow is
    # the look the reference channels actually use.
    size = 46 if len(lines) < 2 else 40
    block_height = int(size * 1.3 * len(lines) + 28)
    box_y = 60  # pixels from top
    filters.append(
        f"drawbox=x=60:y={box_y}:w=iw-120:h={block_height}:"
        f"color=black@0.55:t=fill")
    for index, line in enumerate(lines):
        text_y = box_y + 14 + int(index * size * 1.3)
        filters.append(
            f"drawtext=fontfile={font}:text=\'{escape_filter_value(line)}\':"
            f"fontcolor=white:fontsize={size}:"
            f"x=(w-text_w)/2:y={text_y}:"
            f"shadowcolor=black@0.7:shadowx=1:shadowy=1")
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", source,
             "-vf", ",".join(filters), "-c:a", "copy",
             *video_encode_args(QUALITY), out_path],
            check=True, capture_output=True, timeout=900)
    except (subprocess.SubprocessError, OSError) as exc:
        detail = getattr(exc, "stderr", b"") or b""
        say(f"   floating headline failed ({type(exc).__name__}); "
            f"keeping plain frame: {str(detail)[:160]}")
        return source
    say(f"   🏷️ headline (floating): {' / '.join(lines)}")
    return out_path


def apply(source: str, out_path: str, *, style, headline: str = "",
          retention: str = "", log=None) -> str:
    """Letterbox into the band and draw the persistent text. Never raises.

    Returns the source path unchanged on any failure: a video without its
    headline is a video, and a render that dies at the overlay stage has
    thrown away the narration, the footage and the vision spend that produced
    it.

    For full-screen styles (layout != banded), draws a floating translucent
    headline pill without any letterboxing.
    """
    say = log or (lambda message: None)
    if not banded(style):
        # Full-screen layout: draw a floating headline pill for viral styles.
        # Classic and unbanded legacy styles return source unchanged.
        if getattr(style, "name", "") == "viral_what_if" and headline and headline.strip():
            if not os.path.isfile(source):
                return source
            return _apply_floating_headline(source, out_path, headline, log=say)
        return source
    lines = wrap(headline, per_line=26, lines=2)
    retention_line = " ".join(str(retention or "").split())[:60]
    if not lines and not retention_line:
        return source

    font = _font_file()
    if not font:
        say("   no usable font for the headline; rendering without it")
        return source

    geometry = band_geometry(style)
    filters = [
        # Scale the picture into the band, then pad back to frame on black.
        f"scale={W}:{geometry['video_height']}:force_original_aspect_ratio="
        f"increase,crop={W}:{geometry['video_height']},"
        f"pad={W}:{H}:0:{geometry['video_y']}:black",
    ]

    # Headline lines are drawn from the vertical centre of the top band so a
    # one-line and a two-line headline both sit correctly rather than one of
    # them hugging an edge.
    size = 54 if len(lines) < 2 else 48
    block = size * 1.25 * len(lines)
    first_y = geometry["video_y"] / 2 - block / 2
    for index, line in enumerate(lines):
        filters.append(
            f"drawtext=fontfile={font}:text='{escape_filter_value(line)}':"
            f"fontcolor={HEADLINE_COLOUR}:fontsize={size}:"
            f"x=(w-text_w)/2:y={int(first_y + index * size * 1.25)}:"
            f"shadowcolor=black@0.85:shadowx=2:shadowy=2")

    if retention_line:
        filters.append(
            f"drawtext=fontfile={font}:"
            f"text='{escape_filter_value(retention_line)}':"
            f"fontcolor={RETENTION_COLOUR}:fontsize=34:"
            f"x=(w-text_w)/2:y=h-{int(geometry['bottom'] / 2) + 20}:"
            f"shadowcolor=black@0.85:shadowx=2:shadowy=2")

    try:
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", source,
             "-vf", ",".join(filters), "-c:a", "copy",
             *video_encode_args(QUALITY), out_path],
            check=True, capture_output=True, timeout=900)
    except (subprocess.SubprocessError, OSError) as exc:
        detail = getattr(exc, "stderr", b"") or b""
        say(f"   headline overlay failed ({type(exc).__name__}); "
            f"keeping the plain frame: {str(detail)[:160]}")
        return source
    say(f"   🏷️ headline: {' / '.join(lines) or '(none)'}"
        + (f" · bottom: {retention_line}" if retention_line else ""))
    return out_path


# The ASS renderer works in a virtual 288-high space, not in pixels. Getting
# this wrong is invisible until you look at a frame: a margin of 270 - correct
# in pixels - is clamped to 200 here, which is 69% of the way up the frame,
# and the captions land on top of the headline.
ASS_PLAY_RES_Y = 288


def caption_margin(style) -> int:
    """How far up from the bottom captions must sit, in ASS units.

    Derived from the same `band_geometry` the headline uses, so the two cannot
    disagree about where the safe area is - then converted, because the
    caption renderer does not think in pixels.
    """
    if not banded(style):
        return 0
    fraction = band_geometry(style)["bottom"] / H
    # The band, plus a clear gap so a descender never touches the retention
    # line below it.
    return int(ASS_PLAY_RES_Y * (fraction + 0.05))
