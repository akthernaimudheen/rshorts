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

**Read this before anything else. It decides whether the site is up.**

`systemctl enable` makes a unit start when the distribution boots. It does not
keep the distribution running. Windows shuts the WSL2 VM down once no
Windows-side process holds a handle to it — and systemd services do not count,
because they live *inside* the VM. cloudflared does not count either: it runs
as a Windows service, and a refused connection is not a handle.

This was measured on 2026-09-07, not inferred:

```
no wsl.exe handle held       502 502 502 502 502 502
one `wsl -d Ubuntu -- sleep` 200 200 200 200 200 200
```

It is easy to miss because it does not look like this problem. The site works
perfectly while you are working on it — every `wsl` command you run boots the
VM — and then dies a minute after you stop. Before these units existed, the
backend ran in a terminal window, and *that terminal* was the handle keeping
everything alive. Moving to systemd removed it.

### Fix it, one of two ways

**Option A — Scheduled Task (no restart, survives reboots).** Run in
PowerShell as your own user:

```powershell
schtasks /Create /TN "WSL Keepalive" /F /SC ONLOGON /RL HIGHEST ^
  /TR "C:\Windows\System32\wsl.exe -d Ubuntu -u root -- sleep infinity"
schtasks /Run /TN "WSL Keepalive"
```

**Option B — stop the idle shutdown.** In `%UserProfile%\.wslconfig`:

```ini
[wsl2]
vmIdleTimeout = -1
```

Then `wsl --shutdown` and start the distro again. This costs a deliberate
outage of a minute or two, because `.wslconfig` is only read when the VM boots.

Option A is the one to reach for first: no downtime, and it also solves
starting the VM after a Windows reboot, which Option B on its own does not.

### The limitation neither option removes

WSL distributions are per-user, so the keep-alive has to run in **your** user
context — a task running as SYSTEM would boot a different, empty WSL instance.
That means the site is up only while you are logged into Windows.

For a 40-person invited beta that is survivable if you know it. For a public
launch it is not, and no amount of configuration here fixes it: it is the
reason the launch plan has "move rendering off the laptop" as a phase of its
own.

### Checking

```powershell
Get-Process wsl -ErrorAction SilentlyContinue   # at least one = handle held
```

```bash
wsl -e bash -lc 'uptime -p'    # "up 0 minutes" on repeated calls means the
                               # VM is being torn down and rebooted each time
```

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
