"""Known false positives must stay rejected - and open ones must stay visible.

FIRST-PARTY TEST. Each entry in tests/fixtures/vision_regression is a real
stock clip that some checker run marked renderable although a human reviewer
judged it visually wrong for its scene (review frames are kept beside it).

For every recorded version-4 answer:
- if the entry is not listed as open for that run, today's judge must reject it;
- if it IS listed as open, the test is a strict expected failure: it keeps a
  known false positive on the books, and the moment a change starts rejecting
  it the suite says so, so the entry can be closed rather than silently drift.

The model side is re-measured with evals/vision/run_eval.py; this file guards
the deterministic judge and keeps the evidence.
"""

import glob
import json
import os

import pytest

import scene_vision as sv

HERE = os.path.dirname(os.path.abspath(__file__))
CORPUS = os.path.join(HERE, "fixtures", "vision_regression")
ENTRIES = sorted(glob.glob(os.path.join(CORPUS, "*.json")))
FRAMES = [(1.0, b"a"), (5.0, b"b")]


def _must_show(entry):
    ms = dict(entry["requirement"]["must_show"])
    ms["forbidden"] = tuple(ms.get("forbidden") or ())
    return sv.MustShow(**ms)


def _cases():
    for path in ENTRIES:
        entry = json.load(open(path))
        for run, record in entry["runs"].items():
            raw = record.get("raw") or {}
            if raw.get("_schema") != sv.SCHEMA_V4:
                continue
            marks = ([pytest.mark.xfail(strict=True, reason=f"known open false positive under {run}")]
                     if run in entry["open_under"] else [])
            yield pytest.param(path, run, marks=marks,
                               id=f"{os.path.basename(path)[:-5]}@{run}")


def test_the_corpus_holds_the_known_false_positives():
    assert len(ENTRIES) >= 2
    for path in ENTRIES:
        entry = json.load(open(path))
        assert entry["human"]["usable"] is False
        for frame in entry["frames"]:
            assert os.path.exists(os.path.join(CORPUS, frame)), frame


@pytest.mark.parametrize("path,run", list(_cases()))
def test_a_recorded_answer_for_a_known_false_positive_is_rejected(path, run):
    entry = json.load(open(path))
    raw = entry["runs"][run]["raw"]
    assert not sv._judge(raw, FRAMES, _must_show(entry)).usable()
