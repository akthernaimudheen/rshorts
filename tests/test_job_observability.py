"""You cannot tune what you cannot see, and you cannot afford what you cannot count.

FIRST-PARTY TEST.

The first production render with scene verification enabled came back with
seven of eight shots flagged. Two things made that undiagnosable and both are
covered here: the child process's output was thrown away because the render
SUCCEEDED, and nothing bounded the sum of the per-shot vision budgets.
"""

import json
import os

import pytest

import faceless_local
import job_budget
import job_logs
import render_trace
import scene_vision
import stock_media


# --------------------------------------------------------------------------- #
# logs survive success
# --------------------------------------------------------------------------- #

@pytest.fixture()
def logdir(tmp_path, monkeypatch):
    monkeypatch.setenv("JOB_LOG_DIR", str(tmp_path))
    monkeypatch.setenv("JOB_LOGS_ENABLED", "true")
    monkeypatch.delenv("JOB_LOG_MAX_FILES", raising=False)
    monkeypatch.delenv("JOB_LOG_MAX_AGE_DAYS", raising=False)
    return tmp_path


def test_a_successful_render_keeps_its_log(logdir):
    """The whole point. A failure is usually reproducible; a success that came
    out wrong is the one nobody can reconstruct afterwards."""
    job_logs.write("job-1", kind="faceless", stdout="picked a skateboarder",
                   stderr="", returncode=0, seconds=382.0)
    stored = job_logs.read("job-1")
    assert "picked a skateboarder" in stored
    assert "exit 0" in stored


def test_the_log_records_which_job_and_how_long(logdir):
    job_logs.write("job-2", kind="ranking", stdout="x", stderr="",
                   returncode=0, seconds=12.5)
    stored = job_logs.read("job-2")
    assert "job job-2" in stored and "kind ranking" in stored
    assert "seconds 12.5" in stored


@pytest.mark.parametrize("leak,secret", [
    # Pixabay is called as "?key=…" and the stock search prints that URL on
    # every request. Nothing redacted it: the key=value rule required the word
    # "api" in front, so this went straight into the persisted log.
    ("GET https://pixabay.com/api/?key=51234567-abcdef&q=bridge",
     "51234567-abcdef"),
    # OpenAI's real format is hyphenated; the pattern only matched "sk_".
    ("provider said: invalid key sk-proj-AbCdEfGhIjKlMn", "sk-proj-AbCdEfGhIjKlMn"),
    ("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9", "eyJhbGciOiJIUzI1NiJ9"),
    ("https://example.com/v1?api_key=deadbeefdeadbeef", "deadbeefdeadbeef"),
])
def test_credentials_are_stripped_before_anything_is_written(logdir, leak, secret):
    job_logs.write("job-3", kind="faceless", stdout=leak,
                   stderr="", returncode=0, seconds=1.0)
    assert secret not in job_logs.read("job-3")


def test_redaction_leaves_the_surrounding_line_readable(logdir):
    """A log that redacts the whole line is no more use than no log."""
    job_logs.write("job-3b", kind="faceless",
                   stdout="GET https://pixabay.com/api/?key=51234567-ab&q=bridge",
                   stderr="", returncode=0, seconds=1.0)
    stored = job_logs.read("job-3b")
    assert "pixabay.com" in stored and "q=bridge" in stored


def test_a_job_id_cannot_escape_the_log_directory(logdir):
    job_logs.write("../../etc/passwd", kind="faceless", stdout="x",
                   stderr="", returncode=0, seconds=1.0)
    written = [n for n in os.listdir(logdir) if n.endswith(".log")]
    assert written and all("/" not in n and ".." not in n for n in written)


def test_a_logging_failure_never_fails_a_render(monkeypatch, logdir):
    """The job already produced a video the creator paid for."""
    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(job_logs.os, "makedirs", boom)
    assert job_logs.write("job-4", kind="faceless", stdout="x", stderr="",
                          returncode=0, seconds=1.0) is None


def test_old_logs_are_pruned(logdir, monkeypatch):
    for index in range(6):
        job_logs.write(f"job-{index}", kind="faceless", stdout="x",
                       stderr="", returncode=0, seconds=1.0)
    monkeypatch.setenv("JOB_LOG_MAX_FILES", "2")
    job_logs.prune()
    assert len([n for n in os.listdir(logdir) if n.endswith(".log")]) == 2


def test_the_child_process_configures_logging(capsys):
    """The deeper cause, and the one that made every other fix useless: the
    child never called basicConfig, so the root logger had no handler and
    everything the pipeline logged below WARNING was dropped. The parent was
    faithfully capturing an empty stream."""
    import logging

    import tool_runner
    tool_runner.configure_logging()
    logging.getLogger("faceless").info("picked a skateboarder")
    assert "picked a skateboarder" in capsys.readouterr().out


def test_the_child_logs_progress_to_stdout_not_stderr(capsys):
    """stderr is what the parent quotes back in a failure message. Routine
    progress arriving there would turn every render into a wall of text on
    the one line a user sees."""
    import logging

    import tool_runner
    tool_runner.configure_logging()
    logging.getLogger("faceless").info("beat 1 selected")
    captured = capsys.readouterr()
    assert "beat 1 selected" in captured.out
    assert "beat 1 selected" not in captured.err


def test_the_entry_point_configures_logging_before_running():
    import inspect

    import tool_runner
    source = inspect.getsource(tool_runner)
    entry = source.split('if __name__ == "__main__":', 1)[-1]
    assert entry.index("configure_logging()") < entry.index("run(")


def test_the_worker_keeps_tool_output_whether_or_not_it_worked():
    """A source check: the discard happened because the persist call sat on
    the failure branch."""
    import inspect

    import worker
    source = inspect.getsource(worker.run_tool_pipeline)
    persist = source.index("job_logs.write")
    failure = source.index("if proc.returncode:")
    assert persist < failure, "the log must be kept before the failure branch"
    assert "echo_output=True" in source


# --------------------------------------------------------------------------- #
# the job-level ceiling
# --------------------------------------------------------------------------- #

def test_per_shot_limits_compose_into_no_limit_without_this():
    """Eight shots at six candidates is forty-eight vision calls with every
    individual bound respected. That is the hole this closes."""
    budget = job_budget.JobBudget(max_vision_calls=10)
    for _ in range(10):
        assert budget.can_inspect()
        budget.note_vision()
    assert not budget.can_inspect()
    assert budget.exhausted() == "vision_calls"


def test_a_spent_ceiling_stops_inspection_not_the_render():
    """Failing a job over a budget throws away everything already paid for."""
    budget = job_budget.JobBudget(max_vision_calls=1)
    budget.note_vision()
    assert budget.exhausted() == "vision_calls"
    assert budget.snapshot()["stoppedBy"] == "vision_calls"


def test_rewrites_are_counted_apart_from_vision_calls():
    """Different provider, different quota, different question."""
    budget = job_budget.JobBudget()
    budget.note_vision(seconds=2.0)
    budget.note_rewrite()
    snapshot = budget.snapshot()
    assert snapshot["visionCalls"] == 1 and snapshot["rewrites"] == 1
    assert snapshot["visionSeconds"] == 2.0


def test_rewriting_stops_when_there_is_no_vision_left_to_judge_it():
    """A rewrite with no inspections remaining spends a model call to produce
    queries nobody can check."""
    budget = job_budget.JobBudget(max_vision_calls=1, max_rewrites=50)
    budget.note_vision()
    assert not budget.can_rewrite()


def test_every_ceiling_is_capped_in_code(monkeypatch):
    monkeypatch.setenv("JOB_MAX_VISION_CALLS", "999999")
    monkeypatch.setenv("JOB_MAX_REWRITES", "999999")
    budget = job_budget.JobBudget.from_env()
    assert budget.max_vision_calls <= 500
    assert budget.max_rewrites <= 200


# --------------------------------------------------------------------------- #
# a cache hit is not a provider call
# --------------------------------------------------------------------------- #

def test_a_cached_verdict_says_it_was_cached(tmp_path, monkeypatch):
    """Conflating the two makes a warm second run look like a cheaper
    algorithm: it inspects just as many candidates for none of the cost."""
    monkeypatch.setenv("SCENE_VISION_ENABLED", "true")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    need = scene_vision.MustShow(subject="a bridge", action="swaying")
    fresh = scene_vision.Verdict(state=scene_vision.VERIFIED, confidence=0.9)
    assert fresh.cached is False

    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"not really a video")
    key = scene_vision.cache_key(str(clip), need)
    scene_vision._store(str(tmp_path), key, fresh)
    served = scene_vision.verify(str(clip), need, str(tmp_path), duration=3.0)
    assert served.state == scene_vision.VERIFIED
    assert served.cached is True


# --------------------------------------------------------------------------- #
# one flat status, so a forced fallback cannot read as approval
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("verdict,expected", [
    (scene_vision.Verdict(state=scene_vision.VERIFIED), "verified"),
    (scene_vision.Verdict(state=scene_vision.REJECTED,
                          reason=scene_vision.CONTENT_MISMATCH), "rejected"),
    (scene_vision.uninspected(scene_vision.BUDGET_EXHAUSTED),
     "unverified_budget_exhausted"),
    (scene_vision.uninspected(scene_vision.PROVIDER_FAILURE),
     "unverified_provider_failure"),
    (None, "unverified_not_inspected"),
])
def test_the_flat_status_names_the_case(verdict, expected):
    assert scene_vision.status(verdict) == expected


def test_a_budget_fallback_is_never_the_same_token_as_verified():
    """The distinction the whole state machine exists to preserve, in the one
    field a careless consumer will read."""
    forced = scene_vision.status(
        scene_vision.uninspected(scene_vision.BUDGET_EXHAUSTED))
    assert forced != "verified"
    assert forced.startswith("unverified_")


def test_provenance_carries_the_flat_status():
    stamped = stock_media._with_verdict(
        {"query": "bridge deck vibrating"},
        scene_vision.uninspected(scene_vision.BUDGET_EXHAUSTED))
    assert stamped["verificationStatus"] == "unverified_budget_exhausted"
    assert stamped["needsReview"] is True


# --------------------------------------------------------------------------- #
# the trace
# --------------------------------------------------------------------------- #

def test_a_shot_record_is_one_greppable_json_line():
    trace = render_trace.ShotTrace(beat=2, shot=1, initial_query="bridge deck")
    line = trace.line()
    assert line.startswith(render_trace.SHOT_MARKER + " ")
    assert "\n" not in line
    parsed = json.loads(line[len(render_trace.SHOT_MARKER) + 1:])
    assert parsed["beat"] == 2 and parsed["initial_query"] == "bridge deck"


def test_the_record_carries_every_field_the_next_decision_needs():
    fields = set(vars(render_trace.ShotTrace()))
    for needed in ("initial_candidates", "vision_attempts", "rejections",
                   "rewrite_triggered", "rewrite_query", "rewrite_candidates",
                   "accepted_candidate", "fallback_reason", "gemini_calls",
                   "elapsed_ms"):
        assert needed in fields


def test_the_summary_counts_what_an_operator_asks_about():
    traces = [
        render_trace.ShotTrace(verification_status="verified"),
        render_trace.ShotTrace(verification_status="unverified_budget_exhausted",
                               rewrite_triggered=True, gemini_calls=4),
        render_trace.ShotTrace(verification_status="verified",
                               rewrite_triggered=True, rewrite_accepted=True,
                               gemini_calls=2),
    ]
    budget = job_budget.JobBudget()
    budget.note_vision(count=6, seconds=41.0)
    summary = render_trace.summarise(traces, budget)
    assert summary.shots == 3
    assert summary.verified == 2
    assert summary.budget_exhausted == 1
    assert summary.fallbacks == 1
    assert summary.gemini_calls == 6
    assert summary.rewrites_triggered == 2 and summary.rewrites_accepted == 1
    assert summary.rewrite_success_rate == 0.5
    assert summary.vision_seconds == 41.0


def test_a_summary_with_no_rewrites_does_not_divide_by_zero():
    assert render_trace.summarise([]).rewrite_success_rate == 0.0


def test_a_trace_line_survives_the_log_relay_intact(caplog):
    """It did not. The relay caps progress narration at 200 characters, which
    sliced every trace mid-object at exactly 201 - the records were written,
    persisted, and unparseable. Found by trying to read them back."""
    import logging

    import faceless_service
    trace = render_trace.ShotTrace(
        beat=1, shot=1, initial_query="a" * 90,
        rejection_reasons=["content_mismatch"] * 6,
        rewrite_query=["b" * 40, "c" * 40, "d" * 40])
    line = trace.line()
    assert len(line) > 250, "this test needs a line longer than the cap"

    with caplog.at_level(logging.INFO, logger="faceless"):
        faceless_service._relay(lambda _stage: None)(line)
    emitted = [r.getMessage() for r in caplog.records][-1]
    payload = emitted.split(render_trace.SHOT_MARKER + " ", 1)[1]
    assert json.loads(payload)["beat"] == 1


def test_ordinary_narration_is_still_capped(caplog):
    """The cap exists so a runaway line from deep in the pipeline cannot fill
    a log. Only structured records are exempt."""
    import logging

    import faceless_service
    with caplog.at_level(logging.INFO, logger="faceless"):
        faceless_service._relay(lambda _stage: None)("x" * 5000)
    assert len(caplog.records[-1].getMessage()) < 300


def test_the_worker_echo_does_not_slice_traces_either():
    import inspect

    import worker
    source = inspect.getsource(worker._drain)
    assert "TRACE_SHOT" in source and "[:400]" in source


# --------------------------------------------------------------------------- #
# an omitted voice means the server default
# --------------------------------------------------------------------------- #

@pytest.fixture()
def paid(monkeypatch):
    import narration_provider
    import provider_config
    monkeypatch.setattr(narration_provider, "configured", lambda: True)
    monkeypatch.setattr(provider_config, "feature_available", lambda name: True)
    monkeypatch.setenv("DEEPGRAM_DEFAULT_VOICE", "aries")


def test_omitting_the_voice_uses_the_server_default(paid):
    """A real API call was rejected with "Choose one of: Aries, Thalia, …"
    for not naming a voice, while the dashboard worked because it always sends
    one."""
    import faceless_service
    clean = faceless_service.validate_request(topic="bridges", beats=5, voice="")
    assert clean["providerVoice"] == "aries"
    assert clean["providerVoiceModel"] == "aura-2-aries-en"


def test_the_request_model_does_not_hard_code_a_local_voice():
    """It defaulted to "amy" - a Piper voice, never a valid answer once the
    paid provider is configured."""
    import api_beta
    assert api_beta.FacelessBody.model_fields["voice"].default == ""


def test_the_operator_default_is_honoured(paid, monkeypatch):
    import faceless_service
    monkeypatch.setenv("DEEPGRAM_DEFAULT_VOICE", "apollo")
    clean = faceless_service.validate_request(topic="bridges", beats=5, voice="")
    assert clean["providerVoice"] == "apollo"


def test_a_named_voice_still_wins_over_the_default(paid):
    import faceless_service
    clean = faceless_service.validate_request(topic="bridges", beats=5,
                                              voice="apollo")
    assert clean["providerVoice"] == "apollo"


def test_an_unknown_voice_is_still_refused(paid):
    """The default must not become a way to smuggle nonsense through."""
    import faceless_service
    with pytest.raises(faceless_service.FacelessError):
        faceless_service.validate_request(topic="bridges", beats=5,
                                          voice="not-a-voice")
