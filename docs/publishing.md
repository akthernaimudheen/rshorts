# Publishing shortsmith

This fork is on branch `local-free-lowspec`. Everything below assumes you're in
`~/projects/shortsmith` inside WSL2.

## 0. Before you push — the checklist

- [ ] **No secrets are tracked.** `.env` is gitignored; confirm:
  `git ls-files | grep -E '\.env$|piper_voices/.*\.onnx$'` should print nothing.
  If you ever committed a key by accident, rotate it and scrub history with
  `git filter-repo` before making the repo public.
- [ ] **Your name in `LICENSE`.** Replace `[Your Name]` on line 4.
- [ ] **Pick the project name.** It's `shortsmith` in the README and the WSL
  directory. Don't use "Viblo" or "OpenShorts" as the product name — keep the
  "fork of OpenShorts" credit, but the name is yours.
- [ ] **The `cloud/` billing layer is already removed** (commit `275158d`).
- [ ] Optional: a demo GIF/MP4 in `screenshots/` and a line linking it in the
  README. The upstream README's `screenshots/split-before-after.gif` still
  exists — replace or remove it.

## 1. Make it your own repo

```bash
# rename the upstream remote so you can still pull fixes later
git remote rename origin upstream

# create an empty repo on GitHub (github.com/new), then:
git remote add origin https://github.com/<you>/shortsmith.git

# publish the branch as your main
git push -u origin local-free-lowspec:main
```

On GitHub → repo **Settings → General → Default branch** → set to `main`.

## 2. Repo hygiene

- **About / description:** "Local, free fork of OpenShorts — long videos to
  clips, topics to faceless shorts. Runs on a 6 GB laptop."
- **Topics:** `video-editing`, `ffmpeg`, `whisper`, `shorts`, `faceless-video`,
  `self-hosted`, `fastapi`, `react`.
- **License** shows as MIT automatically once `LICENSE` is at the root (it is).
- The upstream CI (`.github/workflows/ci.yml`) still references billing test
  deps that no longer exist — either delete the `backend-tests` job or trim its
  `pip install` line to `pytest pillow httpx pydantic numpy
  opencv-python-headless python-dotenv fastapi python-multipart`.

## 3. What to say it is (portfolio framing)

Honest and specific reads better than "I built Viblo":

> A fork of the open-source OpenShorts clip generator, re-engineered to run
> **entirely locally and for free** on a low-spec Windows laptop (6 GB RAM,
> 4 GB GPU). I removed the hosted-billing layer, swapped every paid API for a
> free-tier or local equivalent (Groq / Gemini free tiers for the LLM steps,
> Piper for TTS, Pexels/Pixabay for stock), fixed the GPU/encoder issues that
> broke on consumer hardware, and added two new pipelines: **faceless topic
> videos** and **ranked countdown videos**.

Link the specific commits (`6135fc4`, `f46787b`, `95475b3`) — they show your
actual work versus the fork base.

## 4. The two publishing questions people will ask

**"Can you legally publish this?"** Yes. OpenShorts is MIT; MIT permits
modifying and redistributing as long as the copyright + license notice stay
(they do, in `LICENSE`). The one non-MIT piece was `cloud/`, which is deleted.

**"Can you publish videos made with it?"** Separate question, and it's on you.
The tool is fine to publish. Clips cut from *other people's* YouTube videos can
draw copyright strikes if you re-post them — use your own footage, or
properly licensed sources, for anything public. Faceless media is filtered and
credited per asset, but that is not a legal clearance service. Review
[`STOCK_MEDIA_TERMS.md`](STOCK_MEDIA_TERMS.md) before enabling a provider.

## 5. Keeping up with upstream (optional)

```bash
git fetch upstream
git log --oneline upstream/main ^HEAD   # what's new upstream
git cherry-pick <sha>                   # take a specific fix
```

Don't blind-merge — upstream keeps adding to `cloud/` and the billing paths you
removed.

## 6. Nice-to-haves before you call it done

- `docs/local-setup.md` is written; sanity-check it on a clean clone.
- Add 3-4 example output MP4s to a `examples/` folder or a README gallery.
- A 60-second screen recording of the dashboard doing all three modes.
- Pin exact model names in `.env.example` comments as they drift
  (`gpt-oss-120b`, `gemini-2.5-flash` were current as of this writing).
