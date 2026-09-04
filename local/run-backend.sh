#!/usr/bin/env bash
# FastAPI backend (app.py) — http://localhost:8000
set -euo pipefail
source "$(dirname "$0")/env.sh"
cd "$REPO_DIR"
python -c "import torch,ctranslate2" 2>/dev/null && echo "✓ torch+ctranslate2 import ok"
exec python -m uvicorn app:app --host 0.0.0.0 --port 8000 "$@"
