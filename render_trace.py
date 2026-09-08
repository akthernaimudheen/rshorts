"""render_trace.py — what each shot actually cost, in a shape you can count.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

The first production render with scene verification on came back with seven of
eight shots flagged, and the only evidence available was the finished video and
a provenance blob per clip. From that you can see THAT a shot was unresolved.
You cannot see how many candidates it looked at before giving up, whether a
rewrite fired, what the rewrite asked for, or where the six minutes went.

So every shot emits one record and every job emits one summary, both as single
JSON lines in the pipeline log. A line, not a table, because the log is the
thing that survives: it is written per job and kept whether the render
succeeded or failed. Twenty cold-topic renders can then be answered with grep
instead of by watching twenty videos and guessing.

DELIBERATELY NOT A METRICS SYSTEM
---------------------------------
No counters process-wide, no aggregation, no storage. One line per shot with
the numbers already known at the point it is written. Anything that needs
totals reads the lines back, which keeps this from becoming a thing that has
its own failure modes and can take a render down with it.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field

# Grep for these. They are the reason the lines are machine-readable at all.
SHOT_MARKER = "TRACE_SHOT"
JOB_MARKER = "TRACE_JOB"


@dataclass
class ShotTrace:
    """One shot's search, from first query to whatever finally shipped."""

    beat: int = 0
    shot: int = 0
    seconds: float = 0.0

    # what was asked for
    initial_query: str = ""
    initial_candidates: int = 0        # candidate slots the first pass had
    narration_chars: int = 0

    # what looking at them cost
    vision_attempts: int = 0           # candidates inspected, cache hits included
    gemini_calls: int = 0              # of those, ones that reached the model
    rejections: int = 0
    rejection_reasons: list = field(default_factory=list)

    # the second try
    rewrite_triggered: bool = False
    rewrite_query: list = field(default_factory=list)
    rewrite_strategy: str = ""
    rewrite_candidates: int = 0        # candidate slots the rewrite pass had
    rewrite_accepted: bool = False     # did the rewrite produce what shipped

    # what shipped
    accepted_candidate: str = ""       # "<provider>:<asset_id>"
    accepted_query: str = ""
    verification_status: str = ""
    fallback_reason: str = ""          # empty when the shot verified

    elapsed_ms: int = 0

    def line(self) -> str:
        return f"{SHOT_MARKER} " + json.dumps(asdict(self), separators=(",", ":"),
                                              default=str)


@dataclass
class JobSummary:
    """The counts an operator needs before changing any allocation."""

    shots: int = 0
    verified: int = 0
    rejected: int = 0
    budget_exhausted: int = 0
    not_inspected: int = 0
    fallbacks: int = 0                 # shipped something nobody verified
    rewrites_triggered: int = 0
    rewrites_accepted: int = 0
    gemini_calls: int = 0
    vision_attempts: int = 0
    vision_seconds: float = 0.0
    downloads: int = 0
    downloaded_bytes: int = 0
    stopped_by: str = ""
    elapsed_seconds: float = 0.0

    @property
    def rewrite_success_rate(self) -> float:
        if not self.rewrites_triggered:
            return 0.0
        return round(self.rewrites_accepted / self.rewrites_triggered, 3)

    def line(self) -> str:
        data = asdict(self)
        data["rewriteSuccessRate"] = self.rewrite_success_rate
        return f"{JOB_MARKER} " + json.dumps(data, separators=(",", ":"),
                                             default=str)


def summarise(traces, budget=None) -> JobSummary:
    """Fold shot records, plus the job budget when there is one, into totals."""
    summary = JobSummary(shots=len(traces))
    for trace in traces:
        status = trace.verification_status or ""
        if status == "verified":
            summary.verified += 1
        elif status == "rejected":
            summary.rejected += 1
        elif status == "unverified_budget_exhausted":
            summary.budget_exhausted += 1
        else:
            summary.not_inspected += 1
        if status != "verified":
            summary.fallbacks += 1
        summary.rewrites_triggered += int(trace.rewrite_triggered)
        summary.rewrites_accepted += int(trace.rewrite_accepted)
        summary.gemini_calls += trace.gemini_calls
        summary.vision_attempts += trace.vision_attempts
    if budget is not None:
        summary.vision_seconds = round(getattr(budget, "vision_seconds", 0.0), 1)
        summary.downloads = getattr(budget, "downloads", 0)
        summary.downloaded_bytes = getattr(budget, "downloaded_bytes", 0)
        summary.stopped_by = getattr(budget, "stopped_by", None) or ""
        summary.elapsed_seconds = round(budget.elapsed(), 1)
    return summary


class Stopwatch:
    """Elapsed milliseconds, because a trace with no timings cannot answer
    the only question concurrency work depends on."""

    def __init__(self):
        self.started = time.monotonic()

    def ms(self) -> int:
        return int((time.monotonic() - self.started) * 1000)
