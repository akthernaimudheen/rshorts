"""music_catalog.py — licensed beds, described well enough to choose between.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

`assets/music/` was read by filename and picked from at random. That is enough
for "some music plays" and not enough for anything else: a story that builds
to a reveal needs a bed whose own energy can be placed against it, and a
filename says nothing about where a track opens up.

So a track is a record - mood, tempo, the range of intensity it can carry,
where it builds, where it peaks, and its licence. The chooser matches those
against the story timeline rather than shuffling.

LICENSING IS PART OF THE RECORD, NOT A README
---------------------------------------------
`license`, `commercial_use` and `attribution_required` sit on the track and
travel into the export's provenance, because the question "may this video be
monetised" has to be answerable from the video itself. A track missing its
licence is not eligible; silence is recoverable and an unlicensed bed in a
published short is not.

THE FALLBACK IS DEVELOPMENT-GRADE AND SAYS SO
---------------------------------------------
With no catalogue, a synthesised bed is generated so the mix, the ducking and
the timeline can be exercised end to end. It is a sine drone with a filtered
pulse. It is NOT production music, it is labelled `synthetic` everywhere it
appears, and `production_ready()` returns False while it is what is playing -
so an operator can tell the difference between "the music system works" and
"this video has music worth publishing".
"""

from __future__ import annotations

import json
import math
import os
import subprocess

REPO_DIR = os.path.dirname(os.path.abspath(__file__))
MUSIC_DIR = os.path.join(REPO_DIR, "assets", "music")
CATALOG_PATH = os.path.join(MUSIC_DIR, "music_catalog.json")

SYNTHETIC = "synthetic"

# Moods a style can ask for. Kept small on purpose: a vocabulary nobody can
# hold in their head stops being a vocabulary.
MOODS = ("dark_cinematic", "mysterious_documentary", "futuristic_ambient",
         "cosmic_ambient", "tension_documentary", "emotional_cinematic",
         "dark_minimal")


def enabled() -> bool:
    return (os.environ.get("STORY_MUSIC_ENABLED", "true").strip().lower()
            in {"1", "true", "yes", "on"})


def allow_synthetic() -> bool:
    """Whether a development bed may stand in for a licensed track."""
    return (os.environ.get("STORY_MUSIC_ALLOW_SYNTHETIC", "true").strip().lower()
            in {"1", "true", "yes", "on"})


# --------------------------------------------------------------------------- #
# the catalogue
# --------------------------------------------------------------------------- #

def _record(entry: dict) -> dict | None:
    """One catalogue row, or None if it is not usable.

    A row without a playable file or without a licence is dropped rather than
    repaired. Guessing either one is how an unlicensed track reaches a
    published video.
    """
    name = str(entry.get("file") or "").strip()
    if not name or "/" in name or "\\" in name:
        return None
    path = os.path.join(MUSIC_DIR, name)
    if not os.path.isfile(path):
        return None
    licence = str(entry.get("license") or "").strip()
    if not licence:
        return None
    return {
        "id": str(entry.get("id") or os.path.splitext(name)[0]),
        "path": path,
        "file": name,
        "mood": str(entry.get("mood") or "").strip().lower(),
        "genre": str(entry.get("genre") or "").strip(),
        "bpm": entry.get("bpm"),
        "duration": float(entry.get("duration") or 0.0),
        "intensity_range": tuple(entry.get("intensity_range") or (0.0, 1.0)),
        "energy_curve": list(entry.get("energy_curve") or []),
        # Seconds into the track where it starts to lift and where it peaks.
        # These are what let a bed be aligned to a story rather than started
        # at zero and hoped over.
        "build_point": float(entry.get("build_point") or 0.0),
        "peak_point": float(entry.get("peak_point") or 0.0),
        "license": licence,
        "license_url": str(entry.get("license_url") or ""),
        "author": str(entry.get("author") or ""),
        "source_url": str(entry.get("source_url") or ""),
        "commercial_use": bool(entry.get("commercial_use", False)),
        "attribution_required": bool(entry.get("attribution_required", True)),
        "synthetic": False,
    }


def catalogue() -> list:
    try:
        with open(CATALOG_PATH, encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, ValueError):
        return []
    rows = raw.get("tracks") if isinstance(raw, dict) else raw
    return [row for row in (_record(entry) for entry in (rows or []))
            if row is not None]


def production_ready() -> bool:
    """Whether there is a real licensed bed to use at all."""
    return bool(catalogue())


def choose(mood: str, seconds: float, peak_intensity: float = 0.9) -> dict | None:
    """The best licensed track for this story, or None.

    Preference order is deliberate: a track must be long enough to cover the
    video without looping into itself, must permit commercial use, and should
    reach the intensity the reveal needs. Mood is a strong preference rather
    than a filter, because refusing to score a video at all is worse than
    scoring it with an adjacent mood.
    """
    rows = [row for row in catalogue() if row["commercial_use"]]
    if not rows:
        return None
    long_enough = [row for row in rows
                   if not row["duration"] or row["duration"] >= seconds]
    pool = long_enough or rows

    def rank(row):
        mood_hit = 0 if row["mood"] == str(mood or "").lower() else 1
        low, high = row["intensity_range"]
        reach = 0 if high >= peak_intensity else (peak_intensity - high)
        return (mood_hit, reach, -(row["duration"] or 0))

    return sorted(pool, key=rank)[0]


# --------------------------------------------------------------------------- #
# the development bed
# --------------------------------------------------------------------------- #

def _tone_expression(frequency: float, seconds: float) -> str:
    return f"sine=frequency={frequency:.2f}:duration={seconds:.3f}"


def synthesise(out_path: str, seconds: float, *, reveal_at: float,
               mood: str = "dark_cinematic", log=None) -> dict | None:
    """A bed to develop against. Not production music, and labelled as such.

    Two low sines a fifth apart for the drone, a slow filtered pulse for
    movement, and a second harmonic that only enters at the reveal - enough
    structure that ducking, the intensity curve and the pivot can all be
    exercised and heard. It will not carry a published video and is not meant
    to.
    """
    say = log or (lambda message: None)
    seconds = max(2.0, float(seconds))
    reveal_at = min(max(0.0, float(reveal_at)), seconds - 0.5)
    root = 55.0 if mood in ("dark_cinematic", "dark_minimal") else 65.41

    # Drone: root plus a fifth, both very quiet, gently detuned so the pair
    # beats slowly instead of sitting as a dead tone.
    layers = [
        f"{_tone_expression(root, seconds)}[d0]",
        f"{_tone_expression(root * 1.5 * 1.003, seconds)}[d1]",
        # The pulse. Amplitude-shaped by a slow sine so it breathes.
        f"{_tone_expression(root * 2, seconds)}[p0]",
        # Reveal layer: an octave up, silent until the pivot.
        f"{_tone_expression(root * 4, seconds)}[r0]",
    ]
    filters = [
        "[d0]volume=0.28[a0]",
        "[d1]volume=0.16[a1]",
        f"[p0]volume='0.10*(0.55+0.45*sin(2*PI*t/6))':eval=frame,"
        f"lowpass=f={root * 6:.0f}[a2]",
        # Enters over two seconds at the reveal and stays.
        f"[r0]volume='0.11*between(t,{reveal_at:.2f},{seconds:.2f})"
        f"*min(1,(t-{reveal_at:.2f})/2)':eval=frame,"
        f"highpass=f=120[a3]",
        "[a0][a1][a2][a3]amix=inputs=4:normalize=0[mix]",
        # A slow overall rise so the bed itself grows with the story, then a
        # tail so it does not stop dead under the closing line.
        f"[mix]volume='0.55+0.45*min(1,t/{max(1.0, reveal_at):.2f})':eval=frame,"
        f"afade=t=in:st=0:d=1.5,"
        f"afade=t=out:st={max(0.0, seconds - 2.0):.2f}:d=2.0,"
        f"alimiter=limit=0.7[out]",
    ]
    command = ["ffmpeg", "-y", "-loglevel", "error"]
    for layer in layers:
        command += ["-f", "lavfi", "-i", layer.split("[")[0]]
    command += ["-filter_complex",
                ";".join([f"[{i}:a]anull{layer[layer.index('['):]}"
                          for i, layer in enumerate(layers)] + filters),
                "-map", "[out]", "-ac", "2", "-ar", "48000",
                "-c:a", "pcm_s16le", out_path]
    try:
        subprocess.run(command, check=True, capture_output=True, timeout=180)
    except (subprocess.SubprocessError, OSError) as exc:
        say(f"music bed could not be synthesised: {type(exc).__name__}")
        return None
    return {
        "id": SYNTHETIC,
        "path": out_path,
        "file": os.path.basename(out_path),
        "mood": mood,
        "genre": "ambient drone",
        "bpm": None,
        "duration": seconds,
        "intensity_range": (0.0, 0.8),
        "energy_curve": [],
        "build_point": round(reveal_at * 0.6, 2),
        "peak_point": round(reveal_at, 2),
        "license": "Generated locally by rshorts; no third-party rights",
        "license_url": "",
        "author": "rshorts",
        "source_url": "",
        "commercial_use": True,
        "attribution_required": False,
        # The flag every consumer checks before calling this a finished video.
        "synthetic": True,
    }


def bed_for(timeline, style, out_path: str, log=None) -> dict | None:
    """The track this story should be scored with, licensed or synthesised."""
    say = log or (lambda message: None)
    if not enabled() or not getattr(style, "music_mood", ""):
        return None
    seconds = max(2.0, float(getattr(timeline, "total", 0.0)))
    chosen = choose(style.music_mood, seconds)
    if chosen is not None:
        say(f"   🎵 bed: {chosen['id']} ({chosen['mood']}, {chosen['license']})")
        return chosen
    if not allow_synthetic():
        say("   🎵 no licensed bed matched and synthetic beds are off; "
            "rendering without music")
        return None
    say("   🎵 no licensed bed in the catalogue; using a DEVELOPMENT bed "
        "(not production music)")
    return synthesise(out_path, seconds,
                      reveal_at=float(timeline.reveal_at()),
                      mood=style.music_mood, log=say)


def credit(track: dict | None) -> dict | None:
    """What the export records about its music.

    Same shape as a visual credit, because the licence question is the same
    question and a viewer asking it should not have to look in two places.
    """
    if not track:
        return None
    return {
        "kind": "music",
        "id": track.get("id"),
        "author": track.get("author") or "",
        "license": track.get("license") or "",
        "license_url": track.get("license_url") or "",
        "source_url": track.get("source_url") or "",
        "attribution_required": bool(track.get("attribution_required")),
        "commercial_use": bool(track.get("commercial_use")),
        "synthetic": bool(track.get("synthetic")),
        "mood": track.get("mood") or "",
    }
