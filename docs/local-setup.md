# Local setup — native, no Docker

The target machine for this fork: **Windows 11, WSL2 (Ubuntu), ~6 GB RAM,
NVIDIA GTX 1650 (4 GB)**. Docker Desktop alone eats 1–2 GB, so everything runs
natively in WSL instead.

## 1. Prerequisites (inside WSL2 Ubuntu)

```bash
sudo apt update && sudo apt install -y ffmpeg fontconfig build-essential

# uv (Python manager) + Python 3.11 — the repo pins 3.11
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
uv python install 3.11

# Node 20 (nvm)
curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.1/install.sh | bash
. "$HOME/.nvm/nvm.sh" && nvm install 20
```

Check ffmpeg has NVENC (optional, we default to x264 anyway):
`ffmpeg -encoders | grep nvenc`

## 2. WSL memory

`C:\Users\<you>\.wslconfig`:

```ini
[wsl2]
memory=4GB
swap=10GB
processors=4
```

Then `wsl --shutdown` from PowerShell and reopen.

## 3. Project

```bash
git clone <your-fork-url> ~/projects/shortsmith
cd ~/projects/shortsmith
uv venv --python 3.11 .venv
uv pip install -r requirements.txt
(cd dashboard && npm install)
(cd render-service && npm install)   # only needed for the timeline editor path
```

### GPU torch

PyPI's `torch` wheel may be built for a newer CUDA than your WSL driver
(`nvidia-smi` shows the driver's CUDA version). If `python -c "import torch;
print(torch.cuda.is_available())"` prints `False` with a "driver too old"
warning, install a matching build, e.g. for a CUDA 12.5 driver:

```bash
uv pip install --index-url https://download.pytorch.org/whl/cu126 \
  "torch==2.11.0+cu126" "torchvision==0.26.0+cu126"
```

`local/env.sh` puts torch's bundled `nvidia-*` libraries on `LD_LIBRARY_PATH`
so CTranslate2 (faster-whisper) can find `libcublas` / `libcudnn` for GPU
transcription. The run scripts source it for you.

## 4. Piper voices

```bash
mkdir -p assets/piper_voices && cd assets/piper_voices
BASE=https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US
for v in amy/medium/en_US-amy-medium hfc_male/medium/en_US-hfc_male-medium; do
  n=$(basename $v)
  curl -sL -o "$n.onnx"      "$BASE/$v.onnx"
  curl -sL -o "$n.onnx.json" "$BASE/$v.onnx.json"
done
```

## 5. `.env`

```bash
cp .env.example .env
```

Then set at minimum:

```ini
LLM_BASE_URL=https://api.groq.com/openai/v1
LLM_MODEL=openai/gpt-oss-120b
LLM_API_KEY=gsk_...
LLM_SCORE_BATCH=6

WHISPER_MODEL=base
WHISPER_DEVICE=cuda
WHISPER_COMPUTE=int8_float16

FFMPEG_ENCODER=x264
MAX_CONCURRENT_JOBS=1

# optional but recommended
GEMINI_API_KEY=...
PEXELS_API_KEY=...
PIXABAY_API_KEY=...
STOCK_PEXELS_ENABLED=true
STOCK_PIXABAY_ENABLED=true
STOCK_OPENVERSE_ENABLED=false
STOCK_WIKIMEDIA_ENABLED=false
```

`.env` is gitignored — keep your keys there, never in a committed file.

## 6. Run

```bash
bash local/run-backend.sh      # http://localhost:8000  (API docs at /docs)
bash local/run-dashboard.sh    # http://localhost:5175
```

Both stay in the foreground; run them in separate terminals (or `tmux`).

## 7. Smoke test

- **Clip generator:** dashboard → paste a short YouTube URL you own → a few
  captioned 1080×1920 clips land in `output/<job-id>/`.
- **Faceless:** dashboard → Faceless Video → a topic → a ~30 s narrated short.

Timings vary with source duration, CPU/GPU, provider latency and cache state.
Faceless renders skip a redundant voice-transcription pass and reuse cached
stock assets; the first uncached render is expected to take longer.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `torch.cuda.is_available()` is False | install a `+cuXXX` build matching your driver (step 3) |
| `Library libcublas.so.12 is not found` | you didn't source `local/env.sh` — use the run scripts |
| `h264_nvenc ... out of memory` | `FFMPEG_ENCODER=x264` in `.env` |
| Groq `429` mid-job | raise `LLM_SCORE_BATCH`, or switch `LLM_MODEL` to `qwen/qwen3.8-27b` |
| Piper "voice missing" | download the `.onnx` + `.onnx.json` pair (step 4) |
| job dies when you close the terminal | keep the run scripts running; use `tmux` / `nohup` for detached |
