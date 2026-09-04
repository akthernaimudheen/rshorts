#!/usr/bin/env bash
# Shared environment for running shortsmith (OpenShorts fork) natively in WSL2,
# no Docker. Sourced by the run-*.sh helpers.
#
# Why this file exists:
#  - faster-whisper / CTranslate2 dlopen libcublas.so.12 + libcudnn at runtime.
#    torch's cu126 wheels ship those as pip packages under site-packages/nvidia/*,
#    which are NOT on the loader path. We add them here so WHISPER_DEVICE=cuda works.
#  - uv-managed Python 3.11 and nvm-managed Node live in per-user dirs.

set -a  # export everything defined below

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export REPO_DIR

# --- toolchains ---
export PATH="$HOME/.local/bin:$PATH"                    # uv
export NVM_DIR="$HOME/.nvm"
[ -s "$NVM_DIR/nvm.sh" ] && . "$NVM_DIR/nvm.sh" >/dev/null 2>&1

VENV="$REPO_DIR/.venv"
export VIRTUAL_ENV="$VENV"
export PATH="$VENV/bin:$PATH"

# --- CUDA runtime libs from torch's nvidia-* wheels (for CTranslate2) ---
if [ -d "$VENV" ]; then
  NV="$("$VENV/bin/python" -c 'import nvidia,os;print(os.path.dirname(nvidia.__file__))' 2>/dev/null)"
  if [ -n "$NV" ]; then
    for sub in cublas cudnn cuda_runtime cuda_nvrtc cufft curand cusparse nccl; do
      [ -d "$NV/$sub/lib" ] && export LD_LIBRARY_PATH="$NV/$sub/lib:${LD_LIBRARY_PATH:-}"
    done
  fi
fi

set +a
