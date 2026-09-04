#!/usr/bin/env bash
# Vite dashboard dev server — http://localhost:5175
set -euo pipefail
source "$(dirname "$0")/env.sh"
cd "$REPO_DIR/dashboard"
export VITE_PROXY_TARGET="http://localhost:8000"
export VITE_RENDER_TARGET="http://localhost:3100"
exec npm run dev -- --port 5175 --host
