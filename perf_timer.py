"""Lightweight stage timer used by the faceless pipeline (stdlib only).

The pipeline modules call:  perf_timer.start(label) ... perf_timer.end(label)
and optionally perf_timer.report(log_fn=...) once at the end. Timings
accumulate across repeated start/end pairs for the same label (e.g. the
"FFmpeg" label is used by several stages), and nested stages simply add up
alongside the enclosing one ("total" wraps everything).
"""

import time

_stages = {}  # label -> {"start": float | None, "elapsed": float}
_order = []   # first-seen order, so report() reads chronologically


def start(label):
    st = _stages.get(label)
    if st is None:
        _stages[label] = {"start": time.perf_counter(), "elapsed": 0.0}
        _order.append(label)
    else:
        st["start"] = time.perf_counter()


def end(label):
    st = _stages.get(label)
    if st is None:  # end without start: record a zero stage, never crash
        _stages[label] = {"start": None, "elapsed": 0.0}
        _order.append(label)
        return
    if st["start"] is not None:
        st["elapsed"] += time.perf_counter() - st["start"]
        st["start"] = None


def report(log_fn=None):
    """One-line summary of every recorded stage; returns the string too."""
    text = " | ".join(
        f"{label}: {_stages[label]['elapsed']:.2f}s" for label in _order
    )
    if not text:
        text = "no stages recorded"
    if log_fn is not None:
        try:
            log_fn(text)
        except Exception:
            pass
    return text
