# Running rshorts as services

Four units. The API and the worker are long-running; the other two are timers
that keep the queue and the asset store honest.

| Unit | What it does | Cadence |
|---|---|---|
| `rshorts-api.service` | FastAPI on `127.0.0.1:8000` | always |
| `rshorts-worker.service` | claims and renders jobs | always |
| `rshorts-recover-stale.timer` | requeues jobs whose worker died | every 5 min |
| `rshorts-retention.timer` | deletes expired assets | hourly |

`cloudflared` is **not** here. It already runs as a Windows service, which
means Windows supervises it and starts it at boot. Leave it there.

## Install

```bash
sudo bash local/systemd/install.sh
```

That links the units from the repo into `/etc/systemd/system`, so editing a
file here and running `systemctl daemon-reload` is enough — no copy to forget.

## The WSL problem, which is the whole problem

`systemctl enable` makes a unit start when **the distribution boots**. It does
not make the distribution boot. Windows starts WSL on demand and stops it once
nothing is using it, so on a fresh Windows boot with nobody logged into a
terminal, nothing above is running and the site is down.

Two things are needed on the Windows side, and neither is optional if you want
the beta to survive a reboot.

**1. Stop WSL shutting itself down when idle.** In `%UserProfile%\.wslconfig`:

```ini
[wsl2]
vmIdleTimeout = -1
```

**2. Start the distribution at boot.** A Scheduled Task, triggered *At startup*,
set to *Run whether user is logged on or not*:

```
Program:   C:\Windows\System32\wsl.exe
Arguments: -d Ubuntu -u root /bin/true
```

Booting the distro is enough — systemd starts, and the enabled units come up
with it.

Until both are in place, treat "enabled at boot" as meaning "enabled when
someone opens a WSL terminal".

## Operating

```bash
systemctl status rshorts-api rshorts-worker
journalctl -u rshorts-worker -f          # follow a render
systemctl list-timers 'rshorts-*'        # when the sweeps next run
systemctl restart rshorts-api            # after a code change
```

Run a timer's work immediately without waiting for its schedule:

```bash
systemctl start rshorts-retention.service
```

## Two settings worth knowing about

**The worker is capped at 3.3 GB.** The host has 4.8 GiB and the API shares it.
Whisper and ffmpeg can both consume everything on a long source, and when the
OOM killer steps in it does not necessarily kill the process that caused the
problem — losing the API to a bad render is the failure this prevents. A render
that hits the cap fails as a job; the site stays up.

**The API restart limit is 10 in 2 minutes.** Past that systemd gives up and
leaves the unit failed. That is deliberate: if the API cannot start, it is
because of something a restart will not fix — a bad migration, a missing
environment variable — and a restart loop hides that in the journal instead of
showing it in `systemctl status`.

## Deploying a change

```bash
cd /root/projects/shortsmith
git pull                                  # or edit in place
.venv/bin/python -m pytest -q             # 1069 pass, 3 skip
.venv/bin/alembic upgrade head            # if migrations changed
(cd dashboard && npm run build)           # if the UI changed
systemctl restart rshorts-api rshorts-worker
```

If it goes wrong, `git checkout prod-2026-09-07` is the last tag known to match
a working production deployment.
