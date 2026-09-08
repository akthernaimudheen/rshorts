"""sfx.py — punctuation, not texture.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

A cue on every scene change stops being punctuation and becomes a layer of
noise the viewer tunes out. The timeline decides where an effect is earned -
the hook, an escalation, the pivot, the closing line - and this module is only
asked for those. If removing the effects makes a video feel flatter, they are
working; if noticing them is the first thing anyone says, they are not.

WHY THEY ARE SYNTHESISED
------------------------
A whoosh and a sub-hit are a filter sweep and a decaying sine. Generating them
means no licence question, no download, no cache, and exact control over
length and level - which matters, because the whole design depends on an
effect sitting UNDER the narration rather than competing with it. A library of
mp3s would give better character and worse control; character is not what
these are for.

Levels are deliberately low. Every cue is mixed well below speech and none of
them is allowed to be the loudest thing in its second.
"""

from __future__ import annotations

import os
import subprocess

# Peak level per cue, as a linear gain applied after generation. These are the
# numbers that keep an effect from becoming the point.
CUES = {
    "soft_whoosh": {"seconds": 0.9, "gain": 0.16,
                    "why": "opens the video without announcing it"},
    "transition": {"seconds": 0.6, "gain": 0.13,
                   "why": "a seam between two ideas"},
    "low_pulse": {"seconds": 1.2, "gain": 0.18,
                  "why": "something is building"},
    "riser": {"seconds": 1.8, "gain": 0.20,
              "why": "the layer under the mechanism is about to open"},
    "deep_impact": {"seconds": 1.6, "gain": 0.26,
                    "why": "the reveal lands"},
    "shimmer": {"seconds": 1.6, "gain": 0.14,
                "why": "the closing line, and the air after it"},
}


def enabled() -> bool:
    return (os.environ.get("STORY_SFX_ENABLED", "true").strip().lower()
            in {"1", "true", "yes", "on"})


def _filter_for(cue: str, seconds: float) -> tuple:
    """(input spec, filter chain) for one cue.

    Noise-based for movement, tone-based for weight. Nothing here is clever;
    the value is in the envelope and the level, not the synthesis.
    """
    if cue == "deep_impact":
        # A sub sine that decays fast, plus a short noise transient so it has
        # an edge on a phone speaker where the sub is inaudible.
        return (f"sine=frequency=48:duration={seconds:.3f}",
                f"volume='exp(-4*t)':eval=frame,"
                f"lowpass=f=180,afade=t=out:st={seconds - 0.2:.3f}:d=0.2")
    if cue == "low_pulse":
        return (f"sine=frequency=70:duration={seconds:.3f}",
                f"volume='0.6*exp(-2.2*t)':eval=frame,lowpass=f=200")
    if cue == "shimmer":
        return (f"sine=frequency=2400:duration={seconds:.3f}",
                f"volume='exp(-2.4*t)':eval=frame,"
                f"highpass=f=1200,aecho=0.8:0.9:60:0.3")
    if cue == "riser":
        # A chirp, not a swept filter: `highpass` takes no `eval` option in
        # this ffmpeg, so its cutoff cannot move over time and the obvious
        # construction silently fails to open the output at all. Generating
        # the sweep in the source instead - frequency rising quadratically -
        # gives the same tension lift and one fewer thing to be wrong about.
        return (f"aevalsrc='sin(2*PI*(260*t+1100*t*t/{seconds:.3f}))'"
                f":d={seconds:.3f}:s=48000",
                f"volume='min(1,t/{seconds:.3f})':eval=frame,"
                f"afade=t=out:st={seconds - 0.25:.3f}:d=0.25")
    if cue == "transition":
        return (f"anoisesrc=color=white:duration={seconds:.3f}",
                f"highpass=f=900,lowpass=f=6000,"
                f"volume='sin(PI*t/{seconds:.3f})':eval=frame")
    # soft_whoosh, and the default for anything unknown.
    return (f"anoisesrc=color=pink:duration={seconds:.3f}",
            f"highpass=f=400,lowpass=f=5000,"
            f"volume='sin(PI*t/{seconds:.3f})':eval=frame")


def render(cue: str, out_path: str, *, intensity: float = 1.0,
           log=None) -> str | None:
    """One effect as a mono wav, or None. Never raises.

    A missing effect is a slightly less cinematic video; a raising one is a
    failed render, and the trade is not close.
    """
    say = log or (lambda message: None)
    spec = CUES.get(cue)
    if spec is None:
        return None
    seconds = float(spec["seconds"])
    source, chain = _filter_for(cue, seconds)
    # Intensity scales the cue within a narrow band: the quietest version of
    # an effect is still audible, and the loudest is still under the speech.
    gain = float(spec["gain"]) * (0.75 + 0.25 * max(0.0, min(1.0, intensity)))
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", source,
             "-af", f"{chain},volume={gain:.4f}",
             "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", out_path],
            check=True, capture_output=True, timeout=60)
    except (subprocess.SubprocessError, OSError) as exc:
        say(f"sfx '{cue}' unavailable: {type(exc).__name__}")
        return None
    return out_path


def build(events: list, out_dir: str, log=None) -> list:
    """Render the timeline's cues. Returns [{at, path, cue}] for the mixer."""
    if not enabled() or not events:
        return []
    os.makedirs(out_dir, exist_ok=True)
    built = []
    for index, event in enumerate(events):
        cue = str(event.get("cue") or "")
        path = render(cue, os.path.join(out_dir, f"sfx_{index:02d}.wav"),
                      intensity=float(event.get("intensity") or 1.0), log=log)
        if path:
            built.append({"at": float(event.get("at") or 0.0), "path": path,
                          "cue": cue, "role": event.get("role", "")})
    return built
