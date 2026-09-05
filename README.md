# shortsmith

Turn long videos into short-form clips — and turn a topic into a faceless
narrated short — **entirely on your own machine, for free.**

A fork of [OpenShorts](https://github.com/mutonby/openshorts), re-worked to run
without Docker, without a GPU cluster, and without a single paid API — on a
6 GB-RAM Windows laptop with a 4 GB GPU. Only the text transcript ever leaves
the machine (to a free-tier LLM for the "which moments are worth clipping"
decision); the video never does.

> Personal-use project. Downloading videos you don't own may violate a
> platform's terms, and re-posting other people's content can draw copyright
> strikes — that's on you. This tool is for your own footage and for
> experimentation.

---

## What it does

### 1. Clip Generator — long video → vertical clips
Paste a URL or upload a file. It transcribes locally (faster-whisper on GPU),
asks a free-tier LLM which stretches are worth clipping, cuts them, reframes to
9:16 with face tracking / blurred-pad layouts, and burns in word-level karaoke
captions. Out come ready-to-post 1080×1920 MP4s with AI titles and hooks.

### 2. Faceless Video — topic → narrated short
Type a topic. It writes a beat-by-beat script, voices it with a local TTS
(Piper), pulls matching stock footage from Pexels / Pixabay, adds a slow Ken
Burns move and the same karaoke captions, and muxes it all together. No camera,
no cost.

---

## Stack

| Piece | What |
|---|---|
| Transcription | `faster-whisper` (CTranslate2), CUDA or CPU |
| Moment picking / script / layout | any OpenAI-compatible LLM via `LLM_BASE_URL` (Groq free tier), or Gemini free tier |
| Reframing | YOLOv8 + MediaPipe + ffmpeg |
| Voiceover | Piper (bundled CPU voices) |
| Stock footage | Pexels + Pixabay free APIs |
| Encode | ffmpeg — libx264 or NVENC |
| Backend / UI | FastAPI + React (Vite) |

---

## Run it (native, no Docker)

Built and tested on **Windows 11 + WSL2 (Ubuntu)**. See
[`docs/local-setup.md`](docs/local-setup.md) for the full walk-through; the short
version:

```bash
# in WSL2 Ubuntu, with ffmpeg + uv + Node 20 installed
git clone <your-fork-url> shortsmith && cd shortsmith
uv venv --python 3.11 .venv && uv pip install -r requirements.txt
(cd dashboard && npm install) && (cd render-service && npm install)

cp .env.example .env      # then fill in the keys below

bash local/run-backend.sh      # :8000
bash local/run-dashboard.sh    # :5175
```

Open <http://localhost:5175>.

### Keys (all free, no card)

| Env var | Where | Needed for |
|---|---|---|
| `LLM_API_KEY` (+ `LLM_BASE_URL`, `LLM_MODEL`) | [console.groq.com](https://console.groq.com) | moment picking, scripts |
| `GEMINI_API_KEY` | [aistudio.google.com/apikey](https://aistudio.google.com/apikey) | per-scene layout picking (optional) |
| `PEXELS_API_KEY` | [pexels.com/api](https://www.pexels.com/api/) | faceless-video stock footage |
| `PIXABAY_API_KEY` | [pixabay.com/api/docs](https://pixabay.com/api/docs/) | faceless-video stock (fallback) |
| `STOCK_OPENVERSE_ENABLED=true` | [Openverse API](https://docs.openverse.org/api/reference/index.html) | licensed still-image fallback |
| `STOCK_WIKIMEDIA_ENABLED=true` | [Wikimedia API](https://www.mediawiki.org/wiki/API:Imageinfo) | Commons image/video fallback |

Every faceless export stores owner-visible visual credits. New keyless sources
are off until the operator reviews [the stock-media terms and assumptions](docs/STOCK_MEDIA_TERMS.md).

Piper voice models aren't in the repo (63 MB each). Download the
`en_US-amy-medium` and `en_US-hfc_male-medium` `.onnx` + `.onnx.json` pairs from
[huggingface.co/rhasspy/piper-voices](https://huggingface.co/rhasspy/piper-voices)
into `assets/piper_voices/`.

---

## Low-spec notes

- `WHISPER_MODEL=base`, `WHISPER_DEVICE=cuda` — a GTX 1650 handles `base`/`small`.
- `FFMPEG_ENCODER=x264` — NVENC on a 4 GB card OOMs while YOLO is resident.
- `MAX_CONCURRENT_JOBS=1` — one job at a time.
- `~/.wslconfig`: `memory=4GB`, `swap=8GB`.
- Source videos up to ~30 min are comfortable; longer needs more RAM.

A 16 GB RAM upgrade lets you drop the cloud LLM and run a local 7–8B model +
`large-v3` Whisper fully offline — it's a config flip, not a rewrite.

---

## Roadmap

- [x] Clip generator, local + free
- [x] Faceless AI videos
- [x] Viral ranking videos (rank N clips against a criterion → countdown short)
- [ ] Manual timeline editor (reorder / trim / re-style before export)

---

## Credit

Built on [OpenShorts](https://github.com/mutonby/openshorts) by mutonby (MIT).
This fork removes the upstream `cloud/` billing layer and adds the local-only
profile, the low-spec fixes, and the faceless-video pipeline. MIT licensed —
see [`LICENSE`](LICENSE).
