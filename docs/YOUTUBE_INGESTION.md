# YouTube source path

The beta accepts one finished YouTube video when the signed-in user confirms
they own it or have permission to process it.

## Request path

1. `POST /api/sources/youtube` validates and canonicalises the link.
2. The API creates an owner-scoped private source record. It downloads no media.
3. `POST /api/process` creates the durable job and holds one credit.
4. The worker reads YouTube metadata, rejects live or over-limit sources, and
   resizes the held credits to one credit per started source minute.
5. The worker runs the retained clip pipeline and stores outputs through the
   same private artifact path used for uploads.

## Accepted input

- HTTPS YouTube watch, Shorts, live-recording, embed, and `youtu.be` links that
  resolve to one 11-character video id.
- Finished videos only. Live streams, playlists and channels are rejected.
- No arbitrary remote media URLs. Exact hostname matching blocks deceptive
  hosts such as `youtube.com.example.org`.

## Launch note

`yt-dlp` is Unlicense-licensed, but its licence does not grant rights to source
videos or override YouTube's terms. Keep the permission confirmation in the UI
and have the operator review current YouTube terms before a public launch.
