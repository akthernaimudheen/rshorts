"""Turn a folder of downloaded tracks into the licensed music catalogue.

Drop the audio files into `assets/music/`, run this, then edit the licence
fields it could not know. It measures what a machine can measure - duration,
where the track lifts, where it peaks - and refuses to invent what it cannot.

    python local/build-music-catalog.py

WHY THE LICENCE IS NOT GUESSED
------------------------------
`music_catalog._record` drops any row without a licence rather than repairing
it, because guessing one is how an unlicensed track reaches a published video.
This writes `commercial_use: false` for every new row, so a track you have not
confirmed is present in the file but never chosen for a render. Set it to true
per track once you have checked the licence, and only then.

Pixabay's own library is the cleanest starting point: the Pixabay Content
Licence allows commercial use without attribution. Some CC0 tracks elsewhere
are registered with YouTube Content ID and can trigger a claim despite being
legally free, which is a different problem from licensing and is not something
this script can see.
"""

import json
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MUSIC_DIR = os.path.join(REPO, "assets", "music")
CATALOG = os.path.join(MUSIC_DIR, "music_catalog.json")
AUDIO = (".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac")


def duration(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", path],
        capture_output=True, text=True).stdout.strip()
    try:
        return round(float(out), 2)
    except ValueError:
        return 0.0


def shape(path, total):
    """Where the track lifts and where it peaks, in seconds.

    Measured from short-term loudness rather than assumed, because a bed is
    aligned to the story's reveal and a build point that is wrong by twenty
    seconds is worse than no bed at all.
    """
    report = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-af", "ebur128",
         "-f", "null", "-"], capture_output=True, text=True).stderr
    points = []
    for line in report.splitlines():
        if "t:" not in line or " S:" not in line:
            continue
        try:
            when = float(line.split("t:", 1)[1].split()[0])
            level = float(line.split(" S:", 1)[1].split()[0])
        except (IndexError, ValueError):
            continue
        if level > -70:
            points.append((when, level))
    if not points:
        return 0.0, round(total * 0.6, 2)
    peak_at, peak = max(points, key=lambda item: item[1])
    quiet = min(level for _when, level in points)
    # The build starts where the track first climbs past the halfway mark
    # between its quietest sustained moment and its peak.
    threshold = quiet + (peak - quiet) * 0.5
    build_at = next((when for when, level in points if level >= threshold), 0.0)
    return round(min(build_at, peak_at), 2), round(peak_at, 2)


def main():
    if not os.path.isdir(MUSIC_DIR):
        raise SystemExit(f"no {MUSIC_DIR}")
    existing = {}
    if os.path.exists(CATALOG):
        with open(CATALOG, encoding="utf-8") as handle:
            raw = json.load(handle)
        for row in (raw.get("tracks") if isinstance(raw, dict) else raw) or []:
            existing[row.get("file")] = row

    files = sorted(name for name in os.listdir(MUSIC_DIR)
                   if name.lower().endswith(AUDIO))
    if not files:
        raise SystemExit(f"no audio files in {MUSIC_DIR}")

    tracks, added = [], 0
    for name in files:
        if name in existing:
            # Never overwritten. The licence fields are hand-checked, and a
            # re-run must not quietly reset one to false or, worse, to true.
            tracks.append(existing[name])
            continue
        path = os.path.join(MUSIC_DIR, name)
        total = duration(path)
        build, peak = shape(path, total)
        tracks.append({
            "id": os.path.splitext(name)[0],
            "file": name,
            "mood": "",                    # dark, tense, wondrous, calm...
            "genre": "",
            "duration": total,
            "build_point": build,
            "peak_point": peak,
            "intensity_range": [0.0, 1.0],
            # --- you fill these in ---
            "license": "Pixabay Content License",
            "license_url": "https://pixabay.com/service/license-summary/",
            "author": "",
            "source_url": "",
            "attribution_required": False,
            # False until you have checked THIS track. A row that is present
            # but not cleared is visible to you and invisible to the renderer.
            "commercial_use": False,
        })
        added += 1
        print(f"  + {name}  {total:6.1f}s  build {build:5.1f}s  peak {peak:5.1f}s")

    with open(CATALOG, "w", encoding="utf-8") as handle:
        json.dump({"tracks": tracks}, handle, indent=2)
        handle.write("\n")

    cleared = sum(1 for row in tracks if row.get("commercial_use"))
    print(f"\n{len(tracks)} tracks in {CATALOG}")
    print(f"{added} added, {cleared} cleared for commercial use")
    if not cleared:
        print("\nNothing is cleared yet, so production_ready() is still false "
              "and renders keep the development bed.\nSet mood and "
              "commercial_use: true on each track you have checked.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
