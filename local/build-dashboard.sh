#!/usr/bin/env bash
# Build the dashboard with the LINUX node, not the Windows one on the interop
# PATH. WSL puts /mnt/c/Program Files/nodejs ahead of nvm, so a bare `npm`
# launches cmd.exe, which then cannot read the UNC working directory and fails
# with "UNC paths are not supported".
set -euo pipefail
export PATH="/root/.nvm/versions/node/v20.20.2/bin:$PATH"
cd "$(dirname "$(readlink -f "$0")")/../dashboard"
echo "node $(node --version), npm $(npm --version)"
npm run build
