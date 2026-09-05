"""Supervised, password-gated demo. No existing accounts or media are exposed.

Run with the repository's Python. Runtime secrets stay outside the repository.
This single-API/single-worker SQLite profile is for temporary demonstrations,
not the Postgres production deployment. It closes itself after eight hours.
"""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import subprocess
import sys
import time

REPO = Path(__file__).resolve().parents[1]
ROOT = Path('/root/.local/share/rshorts-demo')
CURRENT = ROOT / 'current.json'
API_PORT = 8090
GATE_PORT = 8091
TTL = 8 * 3600
EMAIL = 'creator@example.com'


def save_json(path, value):
    with path.open('w', encoding='utf-8') as handle:
        json.dump(value, handle, indent=2)
    path.chmod(0o600)


def config_text():
    brand = {'productName': 'rshorts', 'tagline': 'Supervised demo: upload a video you own.',
             'operator': 'Private demonstration', 'domain': '', 'supportEmail': ''}
    config = {'brand': brand, 'beta': True, 'signedIn': False,
              'urlIngestionEnabled': False, 'youtubeIngestionEnabled': False,
              'uploadOnly': True, 'billingActive': False, 'maxUploadBytes': 50 * 1024**2,
              'maxSourceSeconds': 300, 'retentionHours': 24, 'acceptingJobs': True,
              'disabledFeatures': ['faceless', 'ranking']}
    unavailable = {'available': False, 'reason': 'demo', 'voices': [],
                   'commercialBlocker': 'This demo supports uploaded video clips only.'}
    # Caddy's config contains only a password hash supplied through its environment.
    # The gate strips Basic credentials before forwarding to the cookie-auth API.
    return '''{
    admin off
    auto_https off
}
http://127.0.0.1:8091 {
    bind 127.0.0.1
    header {
        X-Robots-Tag "noindex, nofollow"
        Cache-Control "no-store"
        X-Content-Type-Options "nosniff"
        X-Frame-Options "DENY"
        Referrer-Policy "no-referrer"
    }
    route {
        basic_auth {
            demo {$DEMO_GATE_HASH}
        }
        @large expression `{http.request.content_length} > 54525952`
        respond @large "Upload limit is 50 MB." 413
        request_body {
            max_size 52MiB
        }
        header /api/config Content-Type application/json
        respond /api/config `''' + json.dumps(config) + '''` 200
        @capabilities path /api/faceless/capability /api/ranking/capability
        header @capabilities Content-Type application/json
        respond @capabilities `''' + json.dumps(unavailable) + '''` 200
        @allowed path / /assets/* /ui-licenses.txt /api/auth/login /api/auth/logout /api/auth/me /api/auth/csrf /api/entitlements /api/uploads /api/uploads/* /api/process /api/jobs /api/jobs/* /api/status/* /api/clips /api/clips/*
        reverse_proxy @allowed 127.0.0.1:8090 {
            header_up -Authorization
            header_up -X-Forwarded-For
            header_up X-Forwarded-Proto https
        }
        respond "Not available in this supervised demo." 404
    }
}
'''


def demo_environment(run):
    # Do not inherit arbitrary provider credentials or another app's database.
    env = {k: os.environ[k] for k in ('HOME', 'LANG', 'LD_LIBRARY_PATH') if k in os.environ}
    env.update({
        'PATH': f'{REPO}/.venv/bin:/root/.nvm/versions/node/v20.20.2/bin:/usr/local/bin:/usr/bin:/bin',
        'PYTHONPATH': str(REPO), 'PYTHONIOENCODING': 'utf-8',
        'PYTHON_DOTENV_DISABLED': '1', 'APP_ENV': 'production', 'PRODUCT_NAME': 'rshorts',
        'BETA_SCOPE_ENFORCED': 'true', 'BILLING_ENABLED': '0',
        'DATABASE_URL': f'sqlite+pysqlite:///{run}/demo.sqlite3',
        'STORAGE_BACKEND': 'local', 'STORAGE_ROOT': str(run / 'storage'),
        'TMPDIR': str(run / 'tmp'), 'COOKIE_SECURE': 'true', 'COOKIE_SAMESITE': 'strict',
        'TRUST_PROXY_HEADERS': 'false', 'ALLOWED_ORIGINS': '',
        'PIPER_ENABLED': 'false', 'VOICE_COMMERCIAL_CLEARANCE': 'false',
        'DEEPGRAM_API_KEY': '', 'BETA_MAX_CONCURRENT_JOBS': '1',
        'BETA_MAX_UPLOAD_BYTES': str(50 * 1024**2), 'BETA_MAX_SOURCE_SECONDS': '300',
        'BETA_MAX_STORAGE_BYTES': str(300 * 1024**2), 'BETA_RETENTION_HOURS': '24',
        'WORKER_JOB_TIMEOUT': '1200', 'WORKER_POLL_SECONDS': '2', 'CLIP_WORKERS': '1',
        'OMP_NUM_THREADS': '2', 'RL_JOB': '5', 'RL_UPLOAD': '10',
        'RL_REGISTER': '0', 'RL_RESET': '0', 'RL_LOGIN': '10',
        'SESSION_TTL_DAYS': '1', 'DOWNLOAD_SIGNING_KEY': secrets.token_urlsafe(32),
        'IP_HASH_KEY': secrets.token_urlsafe(32),
    })
    # Existing moment-selection providers only. No new paid provider or exposed key.
    from dotenv import dotenv_values
    local = dotenv_values(REPO / '.env')
    for name in ('LLM_PROVIDER', 'LLM_BASE_URL', 'LLM_MODEL', 'LLM_API_KEY',
                 'GEMINI_API_KEY', 'GEMINI_MODEL', 'WHISPER_MODEL', 'WHISPER_DEVICE',
                 'WHISPER_COMPUTE_TYPE', 'VIDEO_ENCODER'):
        if local.get(name):
            env[name] = local[name]
    return env


def seed(run, password):
    from db import SessionLocal
    import accounts
    with SessionLocal() as db:
        for email, pwd, credits in ((EMAIL, password, 15),
                                    ('isolation-check@example.com', secrets.token_urlsafe(24), 0)):
            _, code = accounts.create_invitation(db, email=email, initial_credits=credits)
            _, token = accounts.register(db, email=email, password=pwd, invitation_code=code)
            accounts.verify_email(db, token=token)
        db.commit()


def port_is_open(port):
    with socket.socket() as sock:
        sock.settimeout(1)
        return sock.connect_ex(('127.0.0.1', port)) == 0


def serve():
    os.umask(0o077)
    ROOT.mkdir(parents=True, exist_ok=True)
    if port_is_open(API_PORT) or port_is_open(GATE_PORT):
        raise RuntimeError('Demo ports are occupied; refusing to replace another process.')
    for binary in ('cloudflared', 'caddy'):
        if not (ROOT / 'bin' / binary).is_file():
            raise RuntimeError(f'Missing verified binary: {binary}')
    run = ROOT / ('run-' + time.strftime('%Y%m%d-%H%M%S') + '-' + secrets.token_hex(3))
    run.mkdir(mode=0o700)
    (run / 'tmp').mkdir()
    env = demo_environment(run)
    os.environ.clear()
    os.environ.update(env)
    sys.path.insert(0, str(REPO))
    subprocess.run([sys.executable, '-m', 'alembic', 'upgrade', 'head'],
                   cwd=REPO, env=env, check=True)
    password = secrets.token_urlsafe(18)
    seed(run, password)
    hashed = subprocess.run([str(ROOT / 'bin/caddy'), 'hash-password'],
                            input=password + '\n', text=True, capture_output=True,
                            env=env, check=True).stdout.strip()
    env['DEMO_GATE_HASH'] = hashed
    config = run / 'Caddyfile'
    config.write_text(config_text(), encoding='utf-8')
    subprocess.run([str(ROOT / 'bin/caddy'), 'validate', '--config', str(config)],
                   env=env, check=True)
    credentials = {'gateUsername': 'demo', 'email': EMAIL, 'password': password,
                   'note': 'Same password for browser gate and app login. Do not post publicly.'}
    save_json(run / 'credentials.json', credentials)
    expires = time.time() + TTL
    state = {'pid': os.getpid(), 'run': str(run), 'expiresAt': expires,
             'credentials': str(run / 'credentials.json'), 'status': 'starting'}
    save_json(CURRENT, state)
    processes, handles = [], []

    def launch(name, args):
        log = (run / f'{name}.log').open('w')
        handles.append(log)
        proc = subprocess.Popen(args, cwd=run, env=env, stdout=log, stderr=subprocess.STDOUT,
                                start_new_session=True)
        processes.append(proc)
        return proc

    def stop_signal(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop_signal)
    signal.signal(signal.SIGINT, stop_signal)
    try:
        launch('api', [sys.executable, '-m', 'uvicorn', 'app:app', '--host', '127.0.0.1',
                       '--port', str(API_PORT), '--workers', '1', '--no-proxy-headers'])
        launch('worker', [sys.executable, str(REPO / 'worker.py')])
        launch('gate', [str(ROOT / 'bin/caddy'), 'run', '--config', str(config)])
        for _ in range(60):
            if any(p.poll() is not None for p in processes):
                raise RuntimeError('A demo service exited. Inspect the private runtime logs.')
            if port_is_open(API_PORT) and port_is_open(GATE_PORT):
                break
            time.sleep(1)
        else:
            raise RuntimeError('Demo services did not become ready.')
        # Tunnel points ONLY to the authenticated gateway, never to localhost:8000.
        launch('tunnel', [str(ROOT / 'bin/cloudflared'), 'tunnel', '--no-autoupdate',
                          '--protocol', 'http2', '--url', f'http://127.0.0.1:{GATE_PORT}'])
        next_cleanup = time.monotonic() + 300
        while time.time() < expires:
            if any(p.poll() is not None for p in processes):
                raise RuntimeError('A demo service stopped; closing the public link.')
            if 'url' not in state:
                match = re.search(r'https://[a-z0-9-]+\.trycloudflare\.com',
                                  (run / 'tunnel.log').read_text())
                if match:
                    state.update(url=match.group(0), status='running')
                    save_json(CURRENT, state)
                    print(json.dumps(state), flush=True)
            if time.monotonic() >= next_cleanup:
                with (run / 'retention.log').open('a') as output:
                    subprocess.run([sys.executable, '-m', 'opsctl', 'retention', '--apply'],
                                   cwd=run, env=env, stdout=output, stderr=subprocess.STDOUT,
                                   timeout=60, check=True)
                next_cleanup = time.monotonic() + 300
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        # Close the tunnel first. Do not touch the existing local preview.
        for proc in reversed(processes):
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
        for proc in processes:
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
        for handle in handles:
            handle.close()
        state['status'] = 'stopped'
        save_json(CURRENT, state)


def stop():
    state = json.loads(CURRENT.read_text())
    pid = int(state['pid'])
    cmdline = Path(f'/proc/{pid}/cmdline')
    expected = [str(Path(__file__).resolve()).encode(), b'serve']
    if not cmdline.exists() or not all(value in cmdline.read_bytes().split(b'\0') for value in expected):
        raise RuntimeError('No matching demo supervisor; no process was stopped.')
    os.kill(pid, signal.SIGTERM)
    print('Requested shutdown of the demo only.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['serve', 'stop', 'status'])
    command = parser.parse_args().command
    if command == 'serve':
        serve()
    elif command == 'stop':
        stop()
    else:
        print(CURRENT.read_text() if CURRENT.exists() else 'No demo has been started.')
