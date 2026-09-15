"""_tools.py — running ffmpeg and ffprobe. PRIVATE to pshots.

argv lists only, never a shell. Every child gets its own process group, so a
cancel or a deadline kills the whole tree, and `PSHOTS_STAGE` names the step it
belongs to (a documented diagnostic hook: a wrapper toolchain can read it).
"""

import os
import shutil
import signal
import subprocess
import time

from .errors import EngineError

POLL_SECONDS = 0.2


def resolve(toolchain) -> tuple:
    found = []
    for name in ("ffmpeg", "ffprobe"):
        value = getattr(toolchain, name)
        path = value if os.sep in value else shutil.which(value)
        if not path or not os.path.isfile(path) or not os.access(path, os.X_OK):
            raise EngineError("environment", f"{name} is not available ({value!r})")
        found.append(path)
    return tuple(found)


def _kill(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        proc.kill()
    try:
        proc.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        pass


def run(argv, *, control, stage: str, cwd=None, extra_env=None):
    """Run one tool to completion. Returns (returncode, stdout bytes, stderr bytes)."""
    if control is not None and control.cancelled and control.cancelled():
        raise EngineError("cancelled", f"cancelled before {stage}")
    if control is not None and control.deadline is not None and time.monotonic() > control.deadline:
        raise EngineError("deadline_exceeded", f"deadline passed before {stage}")
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    env["PSHOTS_STAGE"] = stage
    env.update(extra_env or {})
    try:
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                start_new_session=True)
    except (FileNotFoundError, PermissionError) as exc:
        raise EngineError("environment", f"cannot start {argv[0]}: {exc}") from None
    while True:
        try:
            stdout, stderr = proc.communicate(timeout=POLL_SECONDS)
            return proc.returncode, stdout, stderr
        except subprocess.TimeoutExpired:
            if control is not None and control.cancelled and control.cancelled():
                _kill(proc)
                raise EngineError("cancelled", f"cancelled during {stage}") from None
            if control is not None and control.deadline is not None \
                    and time.monotonic() > control.deadline:
                _kill(proc)
                raise EngineError("deadline_exceeded", f"deadline passed during {stage}") from None


def version(binary: str, control) -> str:
    code, stdout, _stderr = run([binary, "-version"], control=control, stage="version")
    if code != 0:
        raise EngineError("environment", f"{binary} -version failed")
    first = stdout.decode("utf-8", "replace").splitlines()[:1]
    return first[0].strip() if first else "unknown"


def tail(data: bytes, limit: int = 800) -> str:
    return data.decode("utf-8", "replace")[-limit:].strip()
