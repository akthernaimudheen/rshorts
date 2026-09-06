#!/usr/bin/env bash
# Explicit local-only Amy preview. No commercial clearance or public listener.
set -euo pipefail
umask 077
source "$(dirname "$0")/env.sh"
cd "$REPO_DIR"
export APP_ENV=private_preview
export PRODUCT_NAME=rshorts
export DATABASE_URL="sqlite+pysqlite:///$REPO_DIR/preview.sqlite3"
export STORAGE_BACKEND=local
export STORAGE_ROOT="$REPO_DIR/preview_storage"
export PIPER_ENABLED=true
export PIPER_DEFAULT_VOICE=amy
export VOICE_COMMERCIAL_CLEARANCE=false
export PYTHONIOENCODING=utf-8
# Keep this low-spec local preview responsive without reducing render quality.
export CLIP_WORKERS="${CLIP_WORKERS:-1}"
# Licensed-media adapters for this authenticated private beta. General defaults
# remain opt-in; the source policy is recorded in docs/STOCK_MEDIA_TERMS.md.
export STOCK_OPENVERSE_ENABLED="${STOCK_OPENVERSE_ENABLED:-true}"
export STOCK_WIKIMEDIA_ENABLED="${STOCK_WIKIMEDIA_ENABLED:-true}"
export STOCK_USER_AGENT="${STOCK_USER_AGENT:-rshorts/1.0 (+https://github.com/akthernaimudheen/rshorts)}"

if [ ! -f preview.sqlite3 ]; then
  echo "Preview database missing. Initialise and seed a private test account first."
  exit 1
fi
python -c 'import voice_config; voice_config.assert_startup_safe(); print(voice_config.describe("amy"))'
if [ "${1:-}" != "--no-build" ]; then
  (cd dashboard && npm run build)
fi

worker_pid=""
api_pid=""
cleanup() {
  trap - EXIT INT TERM
  if [ -n "$api_pid" ]; then kill -TERM "$api_pid" 2>/dev/null || true; fi
  if [ -n "$worker_pid" ]; then kill -TERM "$worker_pid" 2>/dev/null || true; fi
  wait 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
mkdir -p logs
# Keep worker diagnostics separate from frequent API polling/access messages.
python -u worker.py >> logs/private-worker.log 2>&1 &
worker_pid=$!
python -m uvicorn app:app --host 127.0.0.1 --port "${PREVIEW_PORT:-8000}" &
api_pid=$!
echo "Private preview and worker started on localhost:${PREVIEW_PORT:-8000}."
# Stop both if either exits, so the UI cannot appear healthy without a worker.
wait -n "$worker_pid" "$api_pid"
