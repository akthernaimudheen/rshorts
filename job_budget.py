"""job_budget.py — one ceiling for a whole render, not just per beat.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

Every limit in the pipeline until now was per beat or per candidate: three
inspections here, eight megabytes there. None of them compose. A five-beat job
with three shots each and three candidates per shot can legitimately make
forty-five vision calls and download a gigabyte while every individual bound
is respected, and the only thing that would stop it is the worker's ninety
minute timeout.

So this counts across the job. It is deliberately dumb - four counters, a
clock and a hard stop - because a budget nobody can reason about is one nobody
trusts.

WHAT HAPPENS AT THE CEILING
---------------------------
Work stops; the render does not fail. A job that has spent its allowance still
has narration, still has whatever footage it already found, and still produces
a playable draft - the remaining scenes are simply unverified, and the scene
review that already exists says so. Failing a render outright because a budget
ran out would throw away everything that had been paid for.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field


def _int(name: str, default: int, maximum: int) -> int:
    try:
        value = int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default
    return max(1, min(value, maximum))


def _float(name: str, default: float, maximum: float) -> float:
    try:
        value = float(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default
    return max(1.0, min(value, maximum))


class Exceeded(Exception):
    """Raised only where a caller has said it wants to stop hard."""


@dataclass
class JobBudget:
    """Counts what one render is allowed to spend in total.

    Construct with `JobBudget.from_env()` at the start of a job and pass it
    down. A `None` budget means unbounded, which is what every existing caller
    gets by default - this is additive, and nothing changes for a caller that
    does not opt in.
    """

    max_vision_calls: int = 40
    max_downloads: int = 60
    max_bytes: int = 1_500_000_000
    max_retries: int = 20
    max_rewrites: int = 12
    max_seconds: float = 1800.0
    max_ai_shots_per_job: int = 8

    vision_calls: int = 0
    ai_shots_count: int = 0
    ai_generation_calls: int = 0
    cached_vision_verdicts: int = 0
    ai_shots_succeeded: int = 0
    ai_shots_verified: int = 0
    ai_shots_failed: int = 0
    downloads: int = 0
    downloaded_bytes: int = 0
    retries: int = 0
    # A rewrite is a TEXT-model call, not a vision one. Counted separately
    # because it is a different provider on a different quota, and because
    # "this job made 48 vision calls" and "this job asked for 8 rewrites" are
    # answers to different questions.
    rewrites: int = 0
    # Wall clock spent inside the verifier. The largest single slice of a
    # faceless render once vision is on, and the number that decides whether
    # concurrency is worth doing.
    vision_seconds: float = 0.0
    started: float = field(default_factory=time.monotonic)
    # Named so a report can say WHICH ceiling stopped the job rather than
    # leaving an operator to infer it from timings.
    stopped_by: str | None = None
    # Shots may spend concurrently (see fetch_broll), so counter updates are
    # serialised. The check-then-spend pattern across threads can still
    # overshoot a ceiling by at most the number of in-flight shots, which the
    # ceilings absorb by design.
    _counters_lock: threading.Lock = field(default_factory=threading.Lock,
                                           repr=False, compare=False)

    @classmethod
    def from_env(cls) -> "JobBudget":
        return cls(
            max_vision_calls=_int("JOB_MAX_VISION_CALLS", 60 if (os.environ.get("VISUAL_FALLBACK_ENGINE", "").lower() == "true" or os.environ.get("MULTI_QUERY_ENSEMBLE", "").lower() == "true") else 40, 500),
            max_downloads=_int("JOB_MAX_DOWNLOADS", 60, 500),
            max_bytes=_int("JOB_MAX_BYTES", 1_500_000_000, 20_000_000_000),
            max_retries=_int("JOB_MAX_RETRIES", 20, 200),
            max_rewrites=_int("JOB_MAX_REWRITES", 12, 200),
            max_seconds=_float("JOB_MAX_SECONDS", 1800.0, 21600.0),
            max_ai_shots_per_job=_int("VISUAL_AI_MAX_SHOTS_PER_JOB", 8, 30),
        )

    # -- queries ----------------------------------------------------------- #

    def elapsed(self) -> float:
        return time.monotonic() - self.started

    def remaining_seconds(self) -> float:
        return max(0.0, self.max_seconds - self.elapsed())

    def exhausted(self) -> str | None:
        """The name of the ceiling that has been reached, or None.

        Checked before spending rather than after, so the job stops at the
        limit instead of one expensive operation past it.
        """
        if self.elapsed() >= self.max_seconds:
            return "time"
        if self.vision_calls >= self.max_vision_calls:
            return "vision_calls"
        if self.downloads >= self.max_downloads:
            return "downloads"
        if self.downloaded_bytes >= self.max_bytes:
            return "bytes"
        if self.retries >= self.max_retries:
            return "retries"
        return None

    def can_inspect(self) -> bool:
        with self._counters_lock:
            return (self.exhausted() is None
                    and self.vision_calls < self.max_vision_calls)

    def claim_vision_call(self) -> bool:
        """Atomically test and reserve a vision call slot."""
        with self._counters_lock:
            if self.exhausted() is not None or self.vision_calls >= self.max_vision_calls:
                return False
            self.vision_calls += 1
            self._mark()
            return True

    @property
    def dispatched_vision_calls(self) -> int:
        return self.vision_calls

    @property
    def ai_shots_dispatched(self) -> int:
        return self.ai_shots_count

    def release_vision_call(self, cached: bool = False, seconds: float = 0.0) -> None:
        """Release or refund a claimed vision call if cached, and record duration."""
        with self._counters_lock:
            if cached:
                if self.vision_calls > 0:
                    self.vision_calls -= 1
                self.cached_vision_verdicts += 1
            self.vision_seconds += max(0.0, seconds)
            self._mark()

    def claim_ai_shot(self) -> bool:
        """Atomically test and reserve an AI shot slot."""
        with self._counters_lock:
            if not (self.exhausted() is None and self.vision_calls < self.max_vision_calls):
                return False
            if self.ai_shots_count >= self.max_ai_shots_per_job:
                return False
            self.ai_shots_count += 1
            return True

    def can_generate_ai(self) -> bool:
        """AI generation requires vision budget remaining to inspect the result,
        and must be within the job-level AI shots ceiling."""
        return (self.can_inspect() and self.ai_shots_count < self.max_ai_shots_per_job)

    def note_ai_generation(self, count: int = 1) -> None:
        with self._counters_lock:
            self.ai_generation_calls += count

    def note_ai_shot(self, count: int = 1) -> None:
        with self._counters_lock:
            self.ai_shots_count += count

    def note_ai_failure(self, count: int = 1) -> None:
        with self._counters_lock:
            self.ai_shots_failed += count

    def note_ai_success(self, count: int = 1) -> None:
        with self._counters_lock:
            self.ai_shots_succeeded += count

    def can_rewrite(self) -> bool:
        """A rewrite is only worth allowing if there is vision left to judge
        what it finds. Rewriting with no inspections remaining spends a model
        call to produce queries nobody can verify."""
        return self.can_inspect() and self.rewrites < self.max_rewrites

    def can_download(self, expected_bytes: int = 0) -> bool:
        if self.exhausted() is not None:
            return False
        if self.downloads >= self.max_downloads:
            return False
        return self.downloaded_bytes + max(0, expected_bytes) <= self.max_bytes

    # -- spending ----------------------------------------------------------- #

    def note_vision(self, count: int = 1, seconds: float = 0.0) -> None:
        with self._counters_lock:
            self.vision_calls = min(self.max_vision_calls, self.vision_calls + count)
            self.vision_seconds += max(0.0, seconds)
            self._mark()

    def note_rewrite(self, count: int = 1) -> None:
        self.rewrites += count
        self._mark()

    def note_download(self, size_bytes: int = 0) -> None:
        self.downloads += 1
        self.downloaded_bytes += max(0, int(size_bytes or 0))
        self._mark()

    def note_retry(self, count: int = 1) -> None:
        self.retries += count
        self._mark()

    def _mark(self) -> None:
        if self.stopped_by is None:
            self.stopped_by = self.exhausted()

    # -- reporting ---------------------------------------------------------- #

    def snapshot(self) -> dict:
        """What was spent, for the job record and the operator."""
        return {
            "visionCalls": self.vision_calls,
            "maxVisionCalls": self.max_vision_calls,
            "dispatchedVisionCalls": self.vision_calls,
            "cachedVisionVerdicts": getattr(self, "cached_vision_verdicts", 0),
            "aiShotsCount": self.ai_shots_count,
            "maxAiShotsPerJob": self.max_ai_shots_per_job,
            "aiShotsDispatched": self.ai_shots_count,
            "aiShotsSucceeded": getattr(self, "ai_shots_succeeded", 0),
            "aiShotsVerified": getattr(self, "ai_shots_verified", 0),
            "aiShotsFailed": getattr(self, "ai_shots_failed", 0),
            "aiGenerationCalls": self.ai_generation_calls,
            "downloads": self.downloads,
            "maxDownloads": self.max_downloads,
            "downloadedBytes": self.downloaded_bytes,
            "maxBytes": self.max_bytes,
            "retries": self.retries,
            "maxRetries": self.max_retries,
            "rewrites": self.rewrites,
            "maxRewrites": self.max_rewrites,
            "visionSeconds": round(self.vision_seconds, 1),
            "elapsedSeconds": round(self.elapsed(), 1),
            "maxSeconds": self.max_seconds,
            "stoppedBy": self.stopped_by or self.exhausted(),
        }
