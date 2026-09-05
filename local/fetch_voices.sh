#!/usr/bin/env bash
# fetch_voices.sh — download Piper voice models for LOCAL / PRIVATE testing.
#
# The models are not in Git and must not be. They are third-party artefacts
# with their own dataset licences, and the commercial status of
# en_US-amy-medium is UNVERIFIED. Downloading it here is for development and
# private-beta testing; it is not a grant of commercial rights.
#
#   Model card:
#   https://huggingface.co/rhasspy/piper-voices/blob/main/en/en_US/amy/medium/MODEL_CARD
#
# Piper itself is GPL-3.0-or-later and is invoked as a separate command-line
# process. Do not import or link it into the application.

set -euo pipefail
umask 077

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST="${PIPER_VOICES_DIR:-$REPO_DIR/assets/piper_voices}"
BASE="https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US"

# name:path-under-en_US
VOICES=(
  "en_US-amy-medium:amy/medium"
)

mkdir -p "$DEST"

for entry in "${VOICES[@]}"; do
  name="${entry%%:*}"
  path="${entry#*:}"
  for ext in onnx onnx.json; do
    target="$DEST/$name.$ext"
    if [ -s "$target" ]; then
      echo "have    $name.$ext"
      continue
    fi
    echo "fetch   $name.$ext"
    curl -fsSL --retry 3 -o "$target.part" "$BASE/$path/$name.$ext?download=true"
    # Only move into place once the whole file arrived, so an interrupted
    # download cannot leave a truncated model that fails deep inside Piper.
    mv "$target.part" "$target"
  done
done

echo
echo "Voices in $DEST:"
ls -1sh "$DEST"/*.onnx 2>/dev/null || echo "  (none)"
echo
echo "Set PIPER_ENABLED=true in .env to use them. Development, test and"
echo "private-preview environments only — production refuses an unverified"
echo "voice regardless of this flag."
