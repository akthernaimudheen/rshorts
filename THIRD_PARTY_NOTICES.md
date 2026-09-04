# Third-party notices

Every third-party dependency, model, font and media source retained in this
build, with its licence and where that licence claim came from.

**This file is an engineering inventory, not legal advice and not a clearance.**
Licence strings below were read from installed package metadata on the build
machine (`importlib.metadata`) or from the upstream project. Items marked
**⚠ NEEDS APPROVAL** have not been cleared for commercial use and are listed
again in the handoff. Nothing here should be treated as sign-off.

Last verified: package metadata read at commit time on Python 3.11.16.

---

## 1. Code provenance — three distinct categories

Keeping these separate is deliberate; do not blur them.

### 1a. Reused upstream code (MIT)

The video-processing pipeline is a fork of **OpenShorts**
(<https://github.com/mutonby/openshorts>), MIT licensed. Copyright and licence
notice are retained in [`LICENSE`](LICENSE).

Files substantially or wholly upstream: `main.py`, `reframe_v2.py`,
`subtitles.py`, `transcribe_backends.py`, `clip_selection.py`, `scene_detection.py`,
`layout_picker.py`, `layout_ranges.py`, `split_layout.py`, `screencast_layout.py`,
`camera_inset.py`, `punch_in.py`, `active_speaker.py`, `panel_layout.py`,
`ffmpeg_utils.py`, `editor.py`, `recut.py`, `hooks.py`, `thumbnail.py`,
`translate.py`, `llm_backend.py`, `gemini_worker.py`, `saasshorts.py`,
`mcp_server.py`, `s3_uploader.py`, and most of `dashboard/src/`.

We do **not** claim exclusive ownership of this code.

### 1b. Removed upstream code — not reused

The upstream `cloud/` directory (billing, hosted auth, managed keys, metering)
was distributed under a **separate commercial licence**, not MIT. It has been
deleted from the working tree along with its compiled bytecode, and its
functionality is **not** restored, copied, translated or derived from anywhere
in this fork. The beta's accounts, entitlements, storage and job persistence
are independent first-party implementations (§1c).

### 1c. New first-party code

Written for this product. Not derived from upstream or from `cloud/`:

`product_config.py`, `beta_gate.py`, `db.py`, `accounts.py`, `entitlements.py`,
`storage.py`, `jobqueue.py`, `person_detect.py`, and the tests
`tests/test_beta_scope_gate.py`, `tests/test_entitlements_credits.py`,
`tests/test_accounts_auth.py`, `tests/test_storage_private.py`,
`tests/test_jobqueue_durability.py`.

---

## 2. Removed for licence incompatibility

| Component | Licence | Why removed | Replacement |
|---|---|---|---|
| **Ultralytics / YOLOv8** | AGPL-3.0 | A closed hosted service cannot satisfy AGPL's network-use source obligation | `person_detect.py` on MediaPipe Pose (Apache-2.0) |
| **`yolov8n.pt` weights** | AGPL-3.0 | Same terms as the library | — (deleted) |
| **Piper TTS** (`piper-tts`) | **GPL-3.0-or-later** | Copyleft; incompatible with closed distribution. Only used by the faceless-video mode, which is disabled in the beta | none — feature disabled |
| **Remotion** | Company/commercial licence, terms depend on team size and use | Commercial eligibility for this build is not documented | Removed from the production path; clip rendering uses FFmpeg |

---

## 3. Runtime dependencies (Python)

Licences read from installed metadata.

### Permissive — no known obstacle to commercial hosting

| Package | Version | Licence |
|---|---|---|
| fastapi | 0.136.1 | MIT |
| uvicorn | 0.46.0 | BSD-3-Clause |
| sqlalchemy | 2.0.52 | MIT |
| alembic | 1.19.1 | MIT |
| argon2-cffi | 25.1.0 | MIT |
| redis | 8.1.0 | MIT |
| itsdangerous | 2.2.0 | BSD-3-Clause |
| httpx | 0.28.1 | BSD-3-Clause |
| python-multipart | 0.0.27 | Apache-2.0 |
| email-validator | 2.3.0 | Unlicense |
| Pillow | 12.2.0 | MIT-CMU |
| numpy | 2.4.6 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| scipy | 1.17.1 | BSD-3-Clause |
| protobuf | 4.25.9 | BSD-3-Clause |
| torch | 2.11.0+cu126 | BSD-3-Clause |
| torchvision | 0.26.0+cu126 | BSD-3-Clause |
| faster-whisper | 1.2.1 | MIT |
| ctranslate2 | 4.8.2 | MIT |
| onnxruntime | 1.29.0 | MIT |
| mediapipe | 0.10.14 | Apache-2.0 (package — **models: see §5**) |
| opencv-python | 5.0.0.93 | Apache-2.0 |
| scenedetect | 0.7 | BSD-3-Clause |
| transnetv2-pytorch | 1.0.5 | MIT (package — **weights: see §5**) |
| py3langid | 0.3.0 | BSD |
| beautifulsoup4 | 4.14.3 | MIT |
| boto3 | 1.43.4 | Apache-2.0 |
| google-genai | 1.75.0 | Apache-2.0 |

### Weak copyleft — believed acceptable for a hosted service, confirm

| Package | Version | Licence | Note |
|---|---|---|---|
| psycopg | 3.3.5 | **LGPL-3.0-only** | ⚠ LGPL obligations attach to *distribution*. A hosted service that does not ship the binary to users is normally unaffected, but this should be confirmed, and it matters if you ever distribute a desktop or on-prem build. |
| tqdm | 4.67.3 | MPL-2.0 AND MIT | File-level copyleft; unmodified use in a service is normally fine. |

### Present but out of the beta path

| Package | Licence | Status |
|---|---|---|
| yt-dlp | Unlicense | Used by the owner-authorised YouTube source path. The application restricts input to canonical YouTube video pages; the operator must review YouTube's terms before public launch. |

---

## 4. System binaries

| Component | Licence | Note |
|---|---|---|
| **FFmpeg** | LGPL-2.1+ **or** GPL-2.0+ depending on build flags | ⚠ **NEEDS APPROVAL.** The Ubuntu `ffmpeg` package used in development is commonly a **GPL** build (it enables GPL-only components such as x264 and x265). Invoking a GPL binary as a separate process is widely considered not to create a derivative work, but this is exactly the kind of assumption to confirm rather than inherit. Production images should pin a **known, documented FFmpeg build** and record its configure flags. If an LGPL-only build is required, encoder choices change (libx264 is GPL). |
| **libx264** | GPL-2.0+ | Used via FFmpeg `-c:v libx264`, currently the default encoder. Same question as above. |
| NVIDIA NVENC (optional) | NVIDIA SDK terms | Not used in the current default (`FFMPEG_ENCODER=x264`). If enabled, NVIDIA's SDK terms apply. |

---

## 5. Models and weights — ⚠ NEEDS APPROVAL

A package licence does **not** automatically cover the model files it downloads
or bundles. Each of these needs separate confirmation.

| Asset | Source | Stated licence | Status |
|---|---|---|---|
| MediaPipe Face Detection (BlazeFace) `.tflite` | bundled with `mediapipe` | Google states Apache-2.0 for MediaPipe solutions | ⚠ confirm the model files specifically, not just the package |
| MediaPipe Pose `pose_landmark_lite.tflite` | downloaded by `mediapipe` at first use | as above | ⚠ same; also note it is fetched at runtime — pre-bake it into the image so production does not depend on a Google endpoint |
| Faster-Whisper `base` (CTranslate2 conversion of OpenAI Whisper) | Hugging Face `Systran/faster-whisper-*` | Whisper weights: MIT (OpenAI); conversion: MIT | ⚠ confirm the specific repo you pin |
| TransNetV2 scene-detection weights | bundled with `transnetv2-pytorch` | original TransNetV2 research code is MIT | ⚠ confirm the weights, and whether the original release permits commercial use |
| Piper voices `en_US-amy-medium`, `en_US-hfc_male-medium` | Hugging Face `rhasspy/piper-voices` | **varies per voice**, commonly CC BY 4.0 or CC BY-SA 4.0 | Out of beta scope (faceless disabled). CC BY-SA would impose share-alike on derived audio — resolve before enabling. |

---

## 6. Fonts

| Font | Source | Licence | Status |
|---|---|---|---|
| **Anton** (`fonts/Anton-Regular.ttf`) | Google Fonts | SIL Open Font License 1.1 | Permits commercial use, including embedding in rendered video. OFL requires the licence accompany the font file itself — keep `fonts/OFL.txt` alongside it. ⚠ **`fonts/OFL.txt` is currently missing and must be added.** |
| **Noto Serif Bold** (`fonts/NotoSerif-Bold.ttf`) | Google Fonts | SIL Open Font License 1.1 | Same. |
| Liberation Sans / Serif | referenced by `fonts/openshorts-fontmap.conf` as substitutes | SIL OFL 1.1 | Only aliases; the files are not bundled. |

---

## 7. External services (network calls at runtime)

| Service | Used for | Terms to review |
|---|---|---|
| **Groq** (OpenAI-compatible API) | selecting clip-worthy moments from the transcript | ⚠ Commercial-use terms, data-retention and training policy. Transcript text leaves the machine — this must be disclosed in the privacy notice. |
| **Google Gemini** | per-scene layout selection (optional) | ⚠ Same questions. Free-tier terms frequently differ from paid terms on training and retention. |
| Pexels / Pixabay | stock footage for faceless mode | Out of beta scope. Both permit commercial use with conditions; review before enabling. |

**Note for the privacy notice:** user transcript content is sent to a third-party
LLM provider. Uploaded video is not. Any customer-facing privacy statement must
say this accurately.

---

## 8. Outstanding items before commercial launch

1. Confirm the FFmpeg build and its licence, and record configure flags (§4).
2. Confirm each model/weight licence individually (§5).
3. Add `fonts/OFL.txt` next to the bundled fonts (§6).
4. Confirm LLM provider commercial terms and write the data-flow disclosure (§7).
5. Confirm LGPL position for `psycopg` if any non-hosted distribution is planned (§3).
6. Review the enabled, owner-authorised YouTube ingestion path and `yt-dlp`
   operational requirements, including YouTube's current platform terms, rather than relying on
   the route gate alone (§3).
7. Replace the `[LEGAL_OPERATOR_NAME]` placeholder in `LICENSE` and
   `product_config.py` once the operating entity exists.
