#!/usr/bin/env bash
# Remotion render service — http://localhost:3100
# Optional: the core clip pipeline (main.py) renders with ffmpeg directly.
# Only needed for the timeline-editor / EDL render path (Phase 4).
set -euo pipefail
source "$(dirname "$0")/env.sh"
cd "$REPO_DIR/render-service"
export PORT=3100
export OUTPUT_DIR="$REPO_DIR/output"
export REMOTION_BUNDLE_PATH="$REPO_DIR/remotion"
exec npm run dev
