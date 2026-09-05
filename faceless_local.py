"""faceless_local.py — a topic becomes a faceless vertical short, fully local + free.

No camera, no paid API. The pipeline:

  1. Script   — llm_backend (Groq/Gemini free tier) turns the topic into N beats,
                each { narration, visual_query }.
  2. Voice    — Piper TTS (CPU, bundled voices in assets/piper_voices/) renders
                one wav per beat; we measure each and concat into one vo.wav.
  3. Timings  — transcribe_backends.transcribe_media() runs faster-whisper on the
                vo.wav to get word-level timings for the captions.
  4. B-roll   — Pexels (then Pixabay) portrait stock video per visual_query,
                cached under assets/stock_cache/. No key -> generated gradient
                cards, so the pipeline still produces a video.
  5. Assemble — ffmpeg: each beat's footage is filled to 1080x1920 with a slow
                Ken Burns push, cut to its narration length, concatenated; vo.wav
                is muxed, an optional music bed is ducked under it, and the
                karaoke captions from subtitles.py are burned in.

Public entry point: generate_faceless_short().
"""

import glob
import hashlib
import json
import math
import os
import subprocess
import time
import urllib.parse
import urllib.request

from pydantic import BaseModel, Field

import llm_backend
import subtitles as _subs
import transcribe_backends
from ffmpeg_utils import (METADATA_SCRUB, QUALITY, audio_encode_args,
                          escape_filter_value, video_encode_args)

REPO_DIR = os.path.dirname(os.path.abspath(__file__))
VOICES_DIR = os.path.join(REPO_DIR, "assets", "piper_voices")
STOCK_CACHE = os.path.join(REPO_DIR, "assets", "stock_cache")
MUSIC_DIR = os.path.join(REPO_DIR, "assets", "music")

FPS = 30
W, H = 1080, 1920

# Faceless narration needs a quiet caption treatment. Keep the clip generator's
# animated preset unchanged; only colour changes within a faceless phrase.
FACELESS_CAPTION_STYLE = {
    **_subs.AUTO_CAPTION_STYLE,
    "font_name": "DejaVu Sans",
    "font_size": 18,
    "border_width": 1,
    "highlight_color": "#F4D77A",
    "effect": "none",
    "uppercase": False,
    "max_chars": 30,
    "max_duration": 2.4,
}

# The new delivery is opt-in until the creator approves a sample. Ranking keeps
# the existing timing contract, including its minimum video-slot durations.
VOICE_DELIVERIES = {
    "standard": {"length_scale": 1.0, "sentence_silence": 0.2, "pause": 0.35},
    "calm": {"length_scale": 1.06, "sentence_silence": 0.16, "pause": 0.18},
}


def faceless_audio_args():
    """Use one explicit delivery format after loudness normalisation."""
    return [*audio_encode_args(), "-ar", "48000", "-b:a", "128k"]

# Bundled Piper voices (name -> onnx filename). Add more by dropping the
# <voice>.onnx + <voice>.onnx.json pair into assets/piper_voices/.
VOICES = {
    "amy": "en_US-amy-medium.onnx",       # warm female narrator
    "hfc_male": "en_US-hfc_male-medium.onnx",  # neutral male narrator
}


# --------------------------------------------------------------------------- #
# 1. Script
# --------------------------------------------------------------------------- #

class _Beat(BaseModel):
    narration: str = Field(description="One or two spoken sentences for this beat.")
    visual_query: str = Field(
        description="2-4 word stock-footage search, concrete and filmable "
                    "(e.g. 'city traffic timelapse', 'hands typing laptop').")


class _Script(BaseModel):
    title: str
    hook: str = Field(description="A 3-6 word on-screen hook for the first frame.")
    beats: list[_Beat]


def write_script(topic: str, beats: int, log=print) -> _Script:
    log(f"📝 Scripting '{topic}' ({beats} beats)...")
    prompt = f"""You write tight, punchy faceless short-form video scripts (TikTok / YT Shorts / Reels).

TOPIC: {topic}

Write EXACTLY {beats} beats. Rules:
- Beat 1 is the hook: open a curiosity gap in one sentence, no throat-clearing.
- Each narration is 1-2 sentences, plain spoken English, ~12-28 words.
- The last beat lands a payoff or a takeaway. No "like and subscribe".
- visual_query must be a literal thing a stock library would have footage of.
  Prefer motion (timelapse, aerial, slow motion) and avoid text/logos/charts.
- Do not number the beats or add stage directions inside narration.
"""
    data, _cost = llm_backend.generate_json(prompt, _Script)
    script = _Script.model_validate(data)
    # Guard against the model over/under-shooting the beat count.
    script.beats = script.beats[:beats]
    for i, b in enumerate(script.beats, 1):
        log(f"   {i}. {b.narration[:70]}  [{b.visual_query}]")
    return script


# --------------------------------------------------------------------------- #
# 2. Voice (Piper)
# --------------------------------------------------------------------------- #

def _probe_duration(path: str) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", path],
        capture_output=True, text=True).stdout.strip()
    try:
        return float(out)
    except ValueError:
        return 0.0


def synth_voice(beats: list[_Beat], voice: str, out_dir: str, log=print,
                *, minimum_durations: list[float] | None = None,
                delivery: str = "standard"):
    """One Piper wav per beat + a concatenated vo.wav. Returns (vo_path, per_beat_seconds)."""
    import voice_config
    if delivery not in VOICE_DELIVERIES:
        raise ValueError("Unknown narration delivery")
    settings = VOICE_DELIVERIES[delivery]
    refusal = voice_config.voice_refusal(voice)
    if refusal:
        raise RuntimeError(f"Narration unavailable: {refusal}")
    model, config = voice_config.model_files(voice)

    use_cuda = os.environ.get("PIPER_CUDA", "").strip() == "1"
    wavs, durations = [], []
    for i, beat in enumerate(beats):
        wav = os.path.join(out_dir, f"vo_{i:02d}.wav")
        cmd = [voice_config.executable(), "-m", model, "--config", config, "-f", wav]
        if delivery != "standard":
            cmd += ["--length-scale", str(settings["length_scale"]),
                    "--sentence-silence", str(settings["sentence_silence"])]
        if use_cuda:
            cmd.append("--cuda")
        proc = subprocess.run(cmd, input=beat.narration, text=True,
                              capture_output=True, timeout=180)
        if proc.returncode != 0 or not os.path.isfile(wav):
            raise RuntimeError(f"Piper failed on beat {i}: {proc.stderr[:300]}")
        spoken_duration = _probe_duration(wav)
        if spoken_duration <= 0:
            raise RuntimeError("Piper failed: narration produced no audio")
        # A hair of breathing room after each beat so cuts don't clip the tail.
        pad = os.path.join(out_dir, f"vo_{i:02d}_p.wav")
        minimum = minimum_durations[i] if minimum_durations is not None else 0
        padding = max(settings["pause"], minimum - spoken_duration)
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", wav,
             "-af", f"apad=pad_dur={padding:.4f}", pad], check=True)
        wavs.append(pad)
        durations.append(_probe_duration(pad))
        log(f"   🎙️ beat {i+1}: {durations[-1]:.1f}s")

    # concat resolves `file` paths relative to the LIST file's dir, not cwd —
    # so basenames (all siblings in out_dir) are the portable form.
    concat_list = os.path.join(out_dir, "vo_concat.txt")
    with open(concat_list, "w") as fh:
        for w in wavs:
            fh.write(f"file '{os.path.basename(w)}'\n")
    vo = os.path.join(out_dir, "vo.wav")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
         "-i", concat_list, "-c", "copy", vo], check=True)
    log(f"   🔊 voiceover total: {sum(durations):.1f}s")
    return vo, durations


# --------------------------------------------------------------------------- #
# 3. B-roll (Pexels -> Pixabay -> generated card)
# --------------------------------------------------------------------------- #

def _http_json(url: str, headers: dict) -> dict:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def _download(url: str, dest: str):
    req = urllib.request.Request(url, headers={"User-Agent": "shortsmith/1.0"})
    with urllib.request.urlopen(req, timeout=90) as resp, open(dest, "wb") as fh:
        while chunk := resp.read(1 << 16):
            fh.write(chunk)


def _pexels_clip(query: str, dest: str) -> bool:
    key = os.environ.get("PEXELS_API_KEY", "").strip()
    if not key:
        return False
    try:
        url = ("https://api.pexels.com/videos/search?per_page=5&orientation=portrait"
               f"&query={urllib.parse.quote(query)}")
        data = _http_json(url, {"Authorization": key})
        for video in data.get("videos", []):
            files = sorted(
                (f for f in video.get("video_files", []) if f.get("height")),
                key=lambda f: abs((f.get("height") or 0) - H))
            for f in files:
                if f.get("link"):
                    _download(f["link"], dest)
                    return os.path.getsize(dest) > 0
    except Exception as e:  # network / quota / shape drift -> next source
        print(f"   ⚠️ Pexels '{query}': {e}")
    return False


def _pixabay_clip(query: str, dest: str) -> bool:
    key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if not key:
        return False
    try:
        url = (f"https://pixabay.com/api/videos/?key={key}"
               f"&q={urllib.parse.quote(query)}&per_page=5")
        data = _http_json(url, {"User-Agent": "shortsmith/1.0"})
        for hit in data.get("hits", []):
            streams = hit.get("videos", {})
            for size in ("large", "medium", "small"):
                link = streams.get(size, {}).get("url")
                if link:
                    _download(link, dest)
                    return os.path.getsize(dest) > 0
    except Exception as e:
        print(f"   ⚠️ Pixabay '{query}': {e}")
    return False


_CARD_COLORS = ["0x1e293b", "0x0f172a", "0x312e81", "0x134e4a", "0x3b0764",
                "0x7c2d12", "0x1e3a8a", "0x064e3b"]


def _gradient_card(query: str, dest: str, seconds: float, idx: int):
    """No stock key (or nothing matched): a drifting gradient with the query as a
    quiet caption. Keeps the render valid and still reads as a 'faceless' video."""
    c1 = _CARD_COLORS[idx % len(_CARD_COLORS)]
    c2 = _CARD_COLORS[(idx + 3) % len(_CARD_COLORS)]
    label = escape_filter_value(query.upper())
    dur = max(1, math.ceil(seconds))
    # gradients is a lavfi SOURCE (0 inputs); it must be the -i, not a -vf stage.
    src = (f"gradients=s={W}x{H}:c0={c1}:c1={c2}:x0=0:y0=0:x1={W}:y1={H}"
           f":d={dur}:r={FPS}:speed=0.008")
    vf = (f"drawtext=text='{label}':fontcolor=white@0.25:fontsize=58:"
          f"x=(w-text_w)/2:y=(h-text_h)/2")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", src,
         "-vf", vf, "-an", "-t", f"{dur}", dest], check=True)


def fetch_broll(beats: list[_Beat], durations: list[float], out_dir: str, log=print):
    os.makedirs(STOCK_CACHE, exist_ok=True)
    paths = []
    for i, (beat, dur) in enumerate(zip(beats, durations)):
        h = hashlib.sha1(beat.visual_query.lower().encode()).hexdigest()[:12]
        cached = os.path.join(STOCK_CACHE, f"{h}.mp4")
        if not os.path.isfile(cached) or os.path.getsize(cached) == 0:
            if _pexels_clip(beat.visual_query, cached) or \
               _pixabay_clip(beat.visual_query, cached):
                log(f"   🎞️ beat {i+1}: stock '{beat.visual_query}'")
            else:
                card = os.path.join(out_dir, f"card_{i:02d}.mp4")
                _gradient_card(beat.visual_query, card, dur, i)
                log(f"   🎨 beat {i+1}: gradient card (no stock match)")
                paths.append(card)
                continue
        paths.append(cached)
    return paths


# --------------------------------------------------------------------------- #
# 4. Assemble
# --------------------------------------------------------------------------- #

def _segment(src: str, seconds: float, out: str, push_in: bool):
    """Fill src to 1080x1920 for `seconds`, looping if short, with a slow Ken
    Burns move (alternating push in / pull out)."""
    frames = max(1, round(seconds * FPS))
    z_expr = ("min(1+0.0009*on,1.18)" if push_in
              else "if(lte(on,1),1.18,max(1.18-0.0009*on,1))")
    vf = (
        f"scale={W*2}:{H*2}:force_original_aspect_ratio=increase,"
        f"crop={W*2}:{H*2},"
        f"zoompan=z='{z_expr}':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        f":s={W}x{H}:fps={FPS},"
        f"trim=end_frame={frames},setpts=PTS-STARTPTS,setsar=1,format=yuv420p"
    )
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error",
         "-stream_loop", "-1", "-i", src, "-t", f"{seconds + 0.2:.3f}",
         "-vf", vf, "-an", "-r", str(FPS),
         *video_encode_args(QUALITY), out],
        check=True)


def _music_bed(out_dir: str, total: float) -> str | None:
    tracks = sorted(glob.glob(os.path.join(MUSIC_DIR, "*.mp3")) +
                    glob.glob(os.path.join(MUSIC_DIR, "*.m4a")) +
                    glob.glob(os.path.join(MUSIC_DIR, "*.wav")))
    if not tracks:
        return None
    bed = os.path.join(out_dir, "bed.wav")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-stream_loop", "-1",
         "-i", tracks[0], "-t", f"{total:.3f}",
         "-af", "volume=0.12,afade=t=out:st=%.2f:d=1.5" % max(0, total - 1.5),
         bed], check=True)
    return bed


def assemble(script: _Script, broll: list[str], durations: list[float],
             vo_wav: str, out_dir: str, log=print, music: bool = True) -> str:
    log("🎬 Assembling...")
    segs = []
    for i, (src, dur) in enumerate(zip(broll, durations)):
        seg = os.path.join(out_dir, f"seg_{i:02d}.mp4")
        _segment(src, dur, seg, push_in=(i % 2 == 0))
        segs.append(seg)

    concat_list = os.path.join(out_dir, "seg_concat.txt")
    with open(concat_list, "w") as fh:
        for s in segs:
            fh.write(f"file '{os.path.basename(s)}'\n")
    silent = os.path.join(out_dir, "silent.mp4")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
         "-i", concat_list, "-c", "copy", silent], check=True)

    total = _probe_duration(silent)
    bed = _music_bed(out_dir, total) if music else None

    voiced = os.path.join(out_dir, "voiced.mp4")
    if bed:
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", silent, "-i", vo_wav,
             "-i", bed, "-filter_complex",
             "[1:a]apad[vo];[2:a][vo]sidechaincompress=threshold=0.03:ratio=6:"
             "attack=20:release=300[duck];[vo][duck]amix=inputs=2:duration=first[a]",
             "-map", "0:v", "-map", "[a]", "-shortest",
             *faceless_audio_args(), "-c:v", "copy", voiced], check=True)
    else:
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", silent, "-i", vo_wav,
             "-map", "0:v", "-map", "1:a", "-shortest",
             *faceless_audio_args(), "-c:v", "copy", voiced], check=True)

    # Captions: whisper the finished voiceover, then reuse the clip pipeline's
    # karaoke ASS + burn.
    log("   💬 timing captions...")
    transcript = transcribe_backends.transcribe_media(vo_wav)
    style = FACELESS_CAPTION_STYLE
    ass = os.path.join(out_dir, "captions.ass")
    final = os.path.join(out_dir, f"{_slug(script.title)}.mp4")
    made = _subs.generate_ass(
        transcript, 0.0, total + 1, ass,
        max_chars=style["max_chars"], max_duration=style["max_duration"],
        alignment=style["alignment"], fontsize=style["font_size"],
        font_name=style["font_name"], font_color=style["font_color"],
        border_color=style["border_color"], border_width=style["border_width"],
        highlight_color=style["highlight_color"], effect=style["effect"],
        base_opacity=style["base_opacity"], uppercase=style["uppercase"])
    if made:
        _subs.burn_subtitles(
            voiced, ass, final,
            alignment=style["alignment"], fontsize=style["font_size"],
            font_name=style["font_name"], font_color=style["font_color"],
            border_color=style["border_color"], border_width=style["border_width"])
    else:
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", voiced,
             *video_encode_args(QUALITY), *faceless_audio_args(),
             *METADATA_SCRUB, "-movflags", "+faststart", final], check=True)
    log(f"✅ {final}")
    return final


def _slug(text: str) -> str:
    keep = "".join(c if c.isalnum() or c in " -_" else "" for c in text)
    return "_".join(keep.split())[:60] or "faceless_short"


# --------------------------------------------------------------------------- #
# entry point
# --------------------------------------------------------------------------- #

def generate_faceless_short(topic: str, out_dir: str, *, beats: int = 5,
                            voice: str = "amy", music: bool = True,
                            log=print) -> dict:
    """topic -> finished captioned vertical mp4. Returns a small result dict."""
    os.makedirs(out_dir, exist_ok=True)
    t0 = time.time()

    script = write_script(topic, beats, log)
    vo_wav, durations = synth_voice(script.beats, voice, out_dir, log)
    broll = fetch_broll(script.beats, durations, out_dir, log)
    final = assemble(script, broll, durations, vo_wav, out_dir, log, music)

    return {
        "video_path": final,
        "video_url": f"/videos/{os.path.basename(out_dir)}/{os.path.basename(final)}",
        "title": script.title,
        "hook": script.hook,
        "beats": [b.model_dump() for b in script.beats],
        "duration": round(_probe_duration(final), 1),
        "elapsed": round(time.time() - t0, 1),
    }


if __name__ == "__main__":
    import sys
    topic = sys.argv[1] if len(sys.argv) > 1 else "why the ocean is salty"
    out = os.path.join(REPO_DIR, "output", f"faceless_{int(time.time())}")
    print(json.dumps(generate_faceless_short(topic, out), indent=2))
