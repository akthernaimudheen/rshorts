import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import quality_critic as qc
import worker
try:
    from test_worker_processing import session, user, _job, _fake_render
except pytest.skip.Exception:
    # test_worker_processing skips whole-module when the heavy ML stack is
    # absent (main.py); these fixtures are its importers, so skip too.
    pytest.skip("requires the heavy ML stack via test_worker_processing",
                allow_module_level=True)
import db
import jobqueue
import entitlements


def candidate(score=95):
    feedback = {key: {"score": score, "problem": None,
                      "evidence": "Observed at 0–3s.", "confidence": 0.9} for key in qc.WEIGHTS}
    return {"quality_score": 1, "verdict": "APPROVE", "confidence": 0.9,
            "disqualifying_reasons": [], "critique": feedback,
            "required_revisions": {
                "adjusted_start": {"current": 0, "recommended": 0, "reason": "Complete opening."},
                "adjusted_end": {"current": 10, "recommended": 10, "reason": "Complete ending."},
                "silence_cuts": [], "modify_broll": [], "punch_in_changes": [], "caption_changes": []},
            "automatic_revision_allowed": True, "revision_priority": []}


def test_server_recomputes_weighted_score_and_never_edits():
    data = candidate()
    data["critique"]["hook_feedback"]["score"] = 75
    result, complete = qc.normalize(data, 10)
    assert complete and result["quality_score"] == 90
    assert result["verdict"] == "APPROVE"
    assert result["automatic_revision_allowed"] is False


def test_fatal_defect_overrides_high_score():
    data = candidate()
    data["disqualifying_reasons"] = ["Unrecoverable corrupt source."]
    assert qc.normalize(data, 10)[0]["verdict"] == "REJECT"


def test_missing_evidence_does_not_get_a_score_or_approval():
    data = candidate()
    data["critique"]["visual_feedback"]["score"] = None
    result, complete = qc.normalize(data, 10)
    assert not complete and result["quality_score"] is None
    assert result["verdict"] is None
    assert qc.normalize(candidate(), 10, has_audio=False)[0]["quality_score"] is None


@pytest.mark.parametrize("score,verdict", [(89, "REVISE"), (74, "REJECT")])
def test_thresholds(score, verdict):
    assert qc.normalize(candidate(score), 10)[0]["verdict"] == verdict


@pytest.mark.parametrize("value", [-1, 11, float("nan")])
def test_revisions_outside_clip_are_refused(value):
    data = candidate()
    data["required_revisions"]["adjusted_end"]["recommended"] = value
    with pytest.raises(ValueError):
        qc.normalize(data, 10)


def test_concrete_correction_blocks_approval():
    data = candidate()
    data["required_revisions"]["silence_cuts"] = [
        {"start": 1, "end": 2, "reason": "Dead air.", "confidence": 0.95}]
    assert qc.normalize(data, 10)[0]["verdict"] == "REVISE"


def test_disabled_or_unconfigured_never_contacts_provider(monkeypatch):
    monkeypatch.delenv("QUALITY_CRITIC_ENABLED", raising=False)
    monkeypatch.setattr(qc, "ask", lambda *a: pytest.fail("provider called"))
    assert qc.review_clip("missing.mp4", "/unused")["status"] == "disabled"
    monkeypatch.setenv("QUALITY_CRITIC_ENABLED", "true")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert qc.review_clip("missing.mp4", "/unused")["status"] == "unavailable"


@pytest.mark.parametrize("failure", ["timeout", "invalid_json"])
def test_review_failure_preserves_export_and_settles_once(session, user, tmp_path, monkeypatch, failure):
    monkeypatch.setenv("QUALITY_CRITIC_ENABLED", "true")
    job = _job(session, user)
    jobqueue.claim(session, worker="critic-test")
    clip = _fake_render(tmp_path)
    monkeypatch.setattr(worker, "dispatch_pipeline", lambda *a, **kw: [
        {"path": clip, "name": "test.mp4", "duration": 10}])
    def fail(*a, **kw):
        if failure == "timeout":
            raise subprocess.TimeoutExpired("critic", 180)
        Path(kw["cmd"][-1], "critic-result.json").write_text("{invalid")
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(worker, "run_command_with_heartbeat", fail)
    assert worker.process_job(session, job) == "succeeded"
    asset = session.query(db.Asset).filter_by(kind=db.AssetKind.clip).one()
    assert asset.meta["qualityReview"]["status"] == "error"
    assert entitlements.summary(session, user.id)["creditsUsed"] == 5


def test_review_cancellation_is_not_swallowed(session, user, tmp_path, monkeypatch):
    monkeypatch.setenv("QUALITY_CRITIC_ENABLED", "true")
    job = _job(session, user)
    jobqueue.claim(session, worker="critic-test")
    def cancel(*a, **kw):
        raise worker.Cancelled()
    monkeypatch.setattr(worker, "run_command_with_heartbeat", cancel)
    with pytest.raises(worker.Cancelled):
        worker.review_outputs(session, job, [{"path": "test.mp4"}], str(tmp_path))


def test_review_persists_and_is_exposed_without_internal_paths(session, user, tmp_path, monkeypatch):
    from api_beta import _clip_json
    report = {"version": "1", "status": "completed", "result": qc.normalize(candidate(), 10)[0]}
    asset = worker.attach_clip(session, job=_job(session, user), index=0,
                               source_path=_fake_render(tmp_path), display_name="test.mp4",
                               duration=10, meta={"qualityReview": report})
    assert _clip_json(asset)["qualityReview"] == report
    assert str(tmp_path) not in json.dumps(_clip_json(asset))
