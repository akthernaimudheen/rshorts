#!/usr/bin/env bash
# service-exec.sh — the bridge between systemd and local/env.sh.
#
# systemd starts processes with an almost empty environment. The runtime needs
# more than that: CTranslate2 dlopens libcublas and libcudnn at call time, and
# those live inside torch's pip-installed nvidia/* packages rather than on the
# system loader path. Without LD_LIBRARY_PATH set, GPU Whisper does not fail
# loudly — it silently falls back to CPU and every job gets slower.
#
# Rather than duplicate that logic into an EnvironmentFile that would drift
# from env.sh, the units call this wrapper:
#
#     ExecStart=/root/projects/shortsmith/local/systemd/service-exec.sh <cmd...>

set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck source=/dev/null
source "$REPO_DIR/local/env.sh"
cd "$REPO_DIR"

exec "$@"
