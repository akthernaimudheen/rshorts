#!/usr/bin/env bash
# install.sh — link the rshorts units into systemd and enable them.
#
# Symlinks rather than copies, so editing a unit in the repo and reloading is
# enough. A copied unit is a unit that silently drifts from the one in Git.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
UNIT_DIR=/etc/systemd/system

if [ "$(id -u)" -ne 0 ]; then
  echo "Run as root: sudo bash local/systemd/install.sh" >&2
  exit 1
fi

if ! pidof systemd >/dev/null 2>&1; then
  echo "systemd is not running. Add the following to /etc/wsl.conf and run" >&2
  echo "'wsl --shutdown' from Windows:" >&2
  printf '\n  [boot]\n  systemd=true\n\n' >&2
  exit 1
fi

chmod +x "$HERE/service-exec.sh"

UNITS=(
  rshorts-api.service
  rshorts-worker.service
  rshorts-recover-stale.service
  rshorts-recover-stale.timer
  rshorts-retention.service
  rshorts-retention.timer
)

for unit in "${UNITS[@]}"; do
  ln -sfn "$HERE/$unit" "$UNIT_DIR/$unit"
  echo "linked  $unit"
done

systemctl daemon-reload

# Only the long-running services and the timers get enabled. The oneshot
# .service files are started by their timers and must not be enabled
# themselves, or they run once at every boot for no reason.
systemctl enable rshorts-api.service rshorts-worker.service \
                 rshorts-recover-stale.timer rshorts-retention.timer

cat <<'EOF'

Linked and enabled. Nothing has been started yet — start when you are ready:

    systemctl start rshorts-api.service
    systemctl start rshorts-recover-stale.timer rshorts-retention.timer

The worker will claim and render queued jobs as soon as it starts, so start it
only when you intend generation to be live:

    systemctl start rshorts-worker.service

Surviving a Windows reboot needs two things on the Windows side as well.
See local/systemd/README.md, "The WSL problem".
EOF
