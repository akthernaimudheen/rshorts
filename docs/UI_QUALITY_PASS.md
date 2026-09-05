# Studio and faceless quality handoff

Date: 2026-09-05. Branch: commercial-beta-foundation. Local/private preview only.

## Completed in this pass

- Reworked the beta studio into a compact SaaS layout: direct tool navigation, responsive cards, project filters, plain labels, and no decorative section numbers. Useful credits, durations, and progress remain.
- Added Radix dialog, tab, and slot components, with shadcn-style button composition and UI license notices. Reference: https://21st.dev/@shadcn/components/tabs/with-card . Runtime code and notices are in dashboard/src/beta/UIControls.jsx and dashboard/public/ui-licenses.txt.
- Preserved protected API requests, ownership checks, consent, credits, and private voice gating. No disabled tool was bypassed to make the interface look complete.
- Added a faceless-only fixed caption preset in faceless_local.py. Word highlighting changes colour, not glyph scale or position. Clip and ranking caption defaults remain unchanged.
- Set faceless final audio to 48 kHz / 128 kbps. This avoids the previous encoding choice; it does not create new detail in the source voice.
- Added an opt-in calm Piper delivery for auditioning. Standard delivery remains the default; Amy remains commercially unverified.
- Added tests/test_faceless_quality.py and local/preview-faceless-quality.py. The original user video was not modified.

## Verification

- Focused backend tests: 150 passed, 1 skipped across faceless quality, voice config, ranking audio, subtitles, faceless/ranking services, and worker processing.
- Targeted frontend lint, production build, Python compilation, and git diff whitespace checks passed.
- Checked desktop and 390px mobile layouts, keyboard source tabs, navigation dialog, and owner-only clip preview in Chrome.
- Local HTTP preview returned 200. Existing worker/user jobs were not restarted or cancelled by this pass.
- Full repository test suite was not rerun in this pass.
- Aikido scan could not run without account sign-in; no security clearance is claimed. npm audit reported 10 dependency advisories (7 high, 1 moderate, 2 low); major build-tool upgrades were not bundled into this design change.

## Private audition files

Windows output directory:
C:\Users\akthe\Documents\Codex\2026-09-04\referenced-chatgpt-conversation-this-is-an\outputs\faceless-quality-preview

- amy-standard.wav
- amy-calm.wav
- caption-and-voice-preview.mp4 (about 8 seconds)
- caption-frame.jpg

These are private Amy tests, not commercially cleared exports. Listen before changing the default delivery. The calmer setting changes pacing; it is not a different voice model.

## Proposed voice/provider direction - not implemented

Use Deepgram Aura-2 for approved beta narration, with Kokoro as a separately evaluated local option. No Deepgram secret was saved and no Deepgram credit was spent in this pass. Rotate the secret disclosed in chat; provision its replacement server-side outside version control, never in a browser bundle or pasted message.

- Deepgram's published Aura-2 PAYG rate is $0.030 per 1,000 characters. At that base rate $200 corresponds to about 6.67 million characters, excluding other usage, retries, taxes, and any account/privacy pricing differences. The user's credit balance was not independently verified. Source: https://deepgram.com/pricing
- Deepgram permits integration into an application with material independent functionality. Its terms restrict use of output for competitive model training; do not generate a voice-training dataset from this credit. Output access does not transfer model ownership. Source: https://deepgram.com/terms (sections 2.4 and 3).
- Opt out of model improvement for customer requests with the documented parameter, and confirm its billing impact before setting budget estimates. Source: https://developers.deepgram.com/docs/the-deepgram-model-improvement-partnership-program
- Kokoro-82M has Apache-2.0 weights, but preserve notices and review the selected voice files, runtime dependencies, and provenance. Self-hosting does not confer exclusive ownership or eliminate compute cost. Source: https://huggingface.co/hexgrad/Kokoro-82M
- Edge-TTS is an online-service wrapper, not a local voice model. Its maintainer advises against commercial dependence because service availability and limits are not guaranteed. Source: https://github.com/rany2/edge-tts/discussions/261

Suggested internal credit allocation: $10 for approved voice auditions and integration checks, $150 for beta customer exports, $20 for bounded retries and fixes, $20 reserve. This is a proposal, not spending authorization or configured enforcement. Keep local Whisper for ordinary caption timing. Add server-side character accounting, per-user quotas, explicit provider selection, bounded retries, tenant-scoped caching with retention, and a global spend cutoff before enabling paid narration. Do not silently substitute a different voice.

## Proposed footage direction - not implemented

First improve the existing Pexels/Pixabay searches: scene-specific queries, duplicate avoidance, subject-aware portrait framing, and pacing. Store provider, asset ID, author, source URL, license evidence, and retrieval date with each selected asset. Next add approved still images with restrained pan/zoom, then optional budgeted image generation. Flag missing footage instead of silently presenting gradient cards as matched stock.

The supplied provider list is useful for discovery, not license approval:

- Pollinations now documents API keys and Pollen billing; do not rely on the pasted unlimited-free/no-key claim. https://github.com/pollinations/pollinations
- Unsplash's API adds hotlinking, download tracking, attribution, and non-automated-use requirements. Seek clarification for automated video export before integrating. https://help.unsplash.com/en/articles/2511245-unsplash-api-guidelines
- Coverr production API access requires a subscription, and its API documentation raises commercial-use restrictions. Confirm the proposed SaaS use with Coverr first. https://api.coverr.co/docs/start/ and https://api.coverr.co/docs
- Mixkit lists separate free and restricted video licenses. Curate only approved assets; do not assume a downloadable asset or an entire catalog is commercially cleared. https://mixkit.co/license/
- Defer Videvo, Openverse/Wikimedia, Imagen, fal, and Together integrations until exact asset/model terms and API access are checked. Do not copy the pasted prices, speed claims, or blanket licensing assurances into product promises.

These provider choices do not resolve upstream application licensing or grant a blanket commercial clearance for ShortSmith. No keys from additional providers are needed for this completed UI/quality pass.
