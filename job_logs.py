"""job_logs.py — keep what the render actually said, including when it worked.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

Faceless and ranking renders run as a child process, and the worker kept its
output only when the child FAILED. On success everything the pipeline said -
which queries it tried, what the verifier saw, whether a rewrite fired - was
thrown away. So the first production job with scene verification enabled
finished with seven of eight shots flagged and no way to find out why: the
evidence had existed for six minutes and then been discarded.

Failures are the case you can usually reproduce. Successes that came out
wrong are the ones you cannot, because nothing about them looked worth
keeping at the time.

WHY A FILE AND NOT ONLY THE JOURNAL
-----------------------------------
The output is echoed to the journal too, which is where an operator watching
a render looks. But the journal is system-wide, rotates on total size, and a
week of renders will push out the one job somebody is asking about. A file per
job is addressable - a support question names a job id - and prunes on its own
terms.

WHAT IS NOT IN HERE
-------------------
Everything is redacted through `job_errors.redact` before it is written, the
same as the operator-facing error text, because pipeline output carries
provider URLs and occasionally an argv with a key in it. These files are for
diagnosis, not for customers: nothing here is served to a browser.
"""

from __future__ import annotations

import os
import time

import job_errors

# Bounded on three axes, because the failure mode of a log directory is
# silently filling a disk that a render then cannot write its output to.
MAX_BYTES_PER_JOB = 2_000_000
MAX_FILES = 400
MAX_AGE_DAYS = 14


def _int(name: str, default: int, maximum: int) -> int:
    try:
        value = int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default
    return max(1, min(value, maximum))


def enabled() -> bool:
    return (os.environ.get("JOB_LOGS_ENABLED", "true").strip().lower()
            in {"1", "true", "yes", "on"})


def directory() -> str:
    configured = os.environ.get("JOB_LOG_DIR", "").strip()
    if configured:
        return configured
    return os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "output", "_joblogs")


def path_for(job_id: str) -> str:
    # Job ids are UUIDs from our own database, but this builds a filesystem
    # path, so it is not the place to trust that.
    safe = "".join(c for c in str(job_id) if c.isalnum() or c in "-_")[:64]
    return os.path.join(directory(), f"{safe or 'unknown'}.log")


def max_bytes() -> int:
    return _int("JOB_LOG_MAX_BYTES", MAX_BYTES_PER_JOB, 50_000_000)


def max_files() -> int:
    return _int("JOB_LOG_MAX_FILES", MAX_FILES, 20_000)


def max_age_days() -> int:
    return _int("JOB_LOG_MAX_AGE_DAYS", MAX_AGE_DAYS, 365)


def write(job_id: str, *, kind: str, stdout: str, stderr: str,
          returncode: int, seconds: float, log=None) -> str | None:
    """Persist one render's output. Never raises.

    A logging failure must not fail a render that otherwise succeeded, which
    is the whole reason this returns None instead of propagating: the job has
    already produced a video the creator paid for.
    """
    if not enabled():
        return None
    say = log or (lambda message: None)
    try:
        os.makedirs(directory(), exist_ok=True)
        destination = path_for(job_id)
        header = (f"job {job_id}\nkind {kind}\n"
                  f"exit {returncode}\nseconds {seconds:.1f}\n"
                  f"written {time.strftime('%Y-%m-%dT%H:%M:%S%z')}\n"
                  + "-" * 70 + "\n")
        limit = max_bytes()
        body = job_errors.redact(stdout or "", limit=limit) or ""
        errors = job_errors.redact(stderr or "", limit=limit // 4) or ""
        with open(destination, "w", encoding="utf-8", errors="replace") as handle:
            handle.write(header)
            handle.write(body)
            if errors.strip():
                handle.write("\n" + "-" * 30 + " stderr " + "-" * 30 + "\n")
                handle.write(errors)
        prune(log=say)
        return destination
    except OSError as exc:
        say(f"could not persist the job log: {type(exc).__name__}")
        return None


def prune(log=None) -> int:
    """Drop logs that are too old, then the oldest beyond the file cap."""
    say = log or (lambda message: None)
    removed = 0
    try:
        root = directory()
        names = [n for n in os.listdir(root) if n.endswith(".log")]
    except OSError:
        return 0
    cutoff = time.time() - max_age_days() * 86400
    entries = []
    for name in names:
        full = os.path.join(root, name)
        try:
            modified = os.path.getmtime(full)
        except OSError:
            continue
        if modified < cutoff:
            try:
                os.unlink(full)
                removed += 1
            except OSError:
                pass
            continue
        entries.append((modified, full))
    # Oldest first, so the ones dropped for the count cap are the least
    # likely to be the subject of a live question.
    entries.sort()
    excess = len(entries) - max_files()
    for _, full in entries[:max(0, excess)]:
        try:
            os.unlink(full)
            removed += 1
        except OSError:
            pass
    if removed:
        say(f"pruned {removed} old job logs")
    return removed


def read(job_id: str, limit: int = 200_000) -> str | None:
    """The stored log for one job, for an operator asking about it."""
    try:
        with open(path_for(job_id), encoding="utf-8", errors="replace") as handle:
            return handle.read(limit)
    except OSError:
        return None
