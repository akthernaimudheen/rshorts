#!/usr/bin/env bash
# FastAPI backend (app.py) — http://localhost:8000
set -euo pipefail
source "$(dirname "$0")/env.sh"
cd "$REPO_DIR"
python -c "import torch,ctranslate2" 2>/dev/null && echo "✓ torch+ctranslate2 import ok"

# Build the dashboard once so http://localhost:8000 serves the UI directly.
# (For live-reload dev, run local/run-dashboard.sh on :5175 as well.)
if [ ! -f dashboard/dist/index.html ]; then
  echo "→ building dashboard (first run)…"
  (cd dashboard && npm run build)
fi

exec python -m uvicorn app:app --host 0.0.0.0 --port 8000 "$@"
