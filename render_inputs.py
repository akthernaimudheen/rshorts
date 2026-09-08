"""render_inputs.py — keep what a re-render needs, and only that.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

Replacing a bad scene means rebuilding the video, and the render directory is
deleted the moment a job finishes. Without something retained, "replace this
shot" can only edit a record - the operator would release the same wrong clip
with a note attached, which is worse than not offering the feature.

WHAT IS KEPT, AND WHY IT IS SMALL
---------------------------------
The narration wav, the script, the per-beat durations and the shot list. Not
the footage: real clips already live in the content-addressed stock cache and
are still there by their own paths, so a rebuild re-reads them for free. Only
gradient cards are render-directory files, and those are regenerated. A
five-beat job costs a couple of megabytes.

The narration is the expensive part and the reason this exists at all. It is a
paid synthesis; re-rendering by re-synthesising would charge the customer
again for words that have not changed, and would produce a subtly different
read of the same script.

ONLY FOR EXPORTS THAT NEED IT
-----------------------------
Written when the export is held. A clean render is deliverable immediately and
will never be re-rendered, so keeping its narration would be storing customer
audio for nothing. Removed when the export is decided.

This is operator working state on the machine that rendered it, not an asset:
nothing serves it, nothing links to it, and it is bounded by age and count the
same way the job logs are.
"""

from __future__ import annotations

import json
import os
import shutil
import time

MAX_JOBS = 60
MAX_AGE_DAYS = 7


def _int(name: str, default: int, maximum: int) -> int:
    try:
        value = int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default
    return max(1, min(value, maximum))


def enabled() -> bool:
    return (os.environ.get("RENDER_INPUTS_ENABLED", "true").strip().lower()
            in {"1", "true", "yes", "on"})


def root() -> str:
    configured = os.environ.get("RENDER_INPUTS_DIR", "").strip()
    if configured:
        return configured
    return os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "output", "_render_inputs")


def directory(job_id: str) -> str:
    safe = "".join(c for c in str(job_id) if c.isalnum() or c in "-_")[:64]
    return os.path.join(root(), safe or "unknown")


def available(job_id: str) -> bool:
    place = directory(job_id)
    return (os.path.isfile(os.path.join(place, "inputs.json"))
            and os.path.isfile(os.path.join(place, "vo.wav")))


def save(job_id: str, *, workdir: str, script, durations, shots,
         log=None) -> str | None:
    """Retain one render's inputs. Never raises.

    A failure here must not fail a render that has already produced a video
    the customer paid for; it only costs the ability to re-render later, which
    the operator surface reports rather than discovering at the click.
    """
    say = log or (lambda message: None)
    if not enabled():
        return None
    place = directory(job_id)
    try:
        shutil.rmtree(place, ignore_errors=True)
        os.makedirs(place, exist_ok=True)
        source = os.path.join(workdir, "vo.wav")
        if not os.path.isfile(source):
            return None
        shutil.copy2(source, os.path.join(place, "vo.wav"))
        payload = {
            "jobId": job_id,
            "savedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "script": script.model_dump() if hasattr(script, "model_dump")
                      else script,
            "durations": [float(value) for value in durations],
            # Paths included as recorded. Real footage points into the stock
            # cache and survives; a gradient card points into a directory that
            # is about to be deleted, and is rebuilt on demand.
            "shots": [{"path": shot.get("path"),
                       "seconds": float(shot.get("seconds") or 0.0),
                       "start": float(shot.get("start") or 0.0),
                       "provenance": shot.get("provenance") or {}}
                      for shot in shots],
        }
        with open(os.path.join(place, "inputs.json"), "w",
                  encoding="utf-8") as handle:
            json.dump(payload, handle)
        prune()
        say(f"retained render inputs for a re-render ({len(shots)} shots)")
        return place
    except (OSError, ValueError, TypeError) as exc:
        say(f"could not retain render inputs: {type(exc).__name__}")
        shutil.rmtree(place, ignore_errors=True)
        return None


def load(job_id: str) -> dict | None:
    try:
        with open(os.path.join(directory(job_id), "inputs.json"),
                  encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, ValueError):
        return None
    payload["voWav"] = os.path.join(directory(job_id), "vo.wav")
    if not os.path.isfile(payload["voWav"]):
        return None
    return payload


def discard(job_id: str) -> None:
    """Once an export is decided there is nothing left to re-render."""
    shutil.rmtree(directory(job_id), ignore_errors=True)


def prune() -> int:
    """Bounded by age and by count, like the job logs. The failure mode of a
    retained-state directory is filling the disk the next render needs."""
    removed = 0
    try:
        names = os.listdir(root())
    except OSError:
        return 0
    cutoff = time.time() - _int("RENDER_INPUTS_MAX_AGE_DAYS",
                                MAX_AGE_DAYS, 90) * 86400
    kept = []
    for name in names:
        full = os.path.join(root(), name)
        if not os.path.isdir(full):
            continue
        try:
            modified = os.path.getmtime(full)
        except OSError:
            continue
        if modified < cutoff:
            shutil.rmtree(full, ignore_errors=True)
            removed += 1
            continue
        kept.append((modified, full))
    kept.sort()
    for _, full in kept[:max(0, len(kept) - _int("RENDER_INPUTS_MAX_JOBS",
                                                 MAX_JOBS, 5000))]:
        shutil.rmtree(full, ignore_errors=True)
        removed += 1
    return removed
