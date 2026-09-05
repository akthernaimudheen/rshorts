"""Local, non-provider A/B samples. Never creates jobs or changes credits."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))


def main():
    if os.environ.get("APP_ENV") != "private_preview":
        raise RuntimeError("Use an explicit private_preview environment")
    import faceless_local as pipeline
    import subtitles
    import transcribe_backends

    destination = Path(sys.argv[1]).resolve()
    destination.mkdir(parents=True, exist_ok=False)
    beats = [pipeline._Beat(narration=line, visual_query="clouds") for line in (
        "Have you ever seen a cloud that looks like a mountain?",
        "Your brain connects familiar shapes, even when the details are different.",
    )]
    summary = {}
    for delivery in ("standard", "calm"):
        work = destination / delivery
        work.mkdir()
        voice, durations = pipeline.synth_voice(beats, "amy", str(work), delivery=delivery)
        shutil.copy2(voice, destination / f"amy-{delivery}.wav")
        summary[delivery] = {"duration": sum(durations), "commercialStatus": "unverified"}
        if delivery != "calm":
            continue
        # Real word timing from the rendered speech. No fabricated alignment.
        transcript = transcribe_backends.transcribe_media(voice)
        preset = pipeline.FACELESS_CAPTION_STYLE
        ass = work / "captions.ass"
        if not subtitles.generate_ass(transcript, 0, sum(durations) + 1, str(ass),
            max_chars=preset["max_chars"], max_duration=preset["max_duration"],
            alignment=preset["alignment"], fontsize=preset["font_size"],
            font_name=preset["font_name"], border_width=preset["border_width"],
            highlight_color=preset["highlight_color"], effect=preset["effect"],
            uppercase=preset["uppercase"]):
            raise RuntimeError("Sample caption timing failed")
        # Reuse only the upper area of the user's supplied clouds footage so the
        # old burned-in captions are excluded. The original file stays intact.
        source = "/mnt/c/Users/akthe/Downloads/When Clouds Mirror Earth.mp4"
        base = work / "base.mp4"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", source,
            "-i", voice, "-t", str(sum(durations)), "-map", "0:v:0", "-map", "1:a:0",
            "-vf", "crop=1080:1200:0:0,scale=1080:1920", "-c:v", "libx264",
            "-preset", "fast", "-crf", "20", "-threads", "2",
            *pipeline.faceless_audio_args(), "-movflags", "+faststart", str(base)], check=True)
        subtitles.burn_subtitles(str(base), str(ass), str(destination / "caption-and-voice-preview.mp4"))
    (destination / "sample-info.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
