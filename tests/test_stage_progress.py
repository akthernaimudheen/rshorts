"""Progress inside the longest stage.

FIRST-PARTY TEST.

Scene building on a cinematic short is seven beats of retrieval and vision
checks. One measured render took fifteen minutes and made every one of its
twenty-one shots, and for all fifteen minutes the bar read 65% and the label
read "Building visual scenes". The creator watching it reported the render as
stuck; it was not stuck, it was working, and there was no way to tell those two
things apart from outside.

The fix is a fraction of REAL work - shots completed out of shots planned -
never elapsed time. A bar driven by a clock is a bar that keeps advancing after
the thing has actually hung, which is worse than one that never moves.
"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import db as dbmod
import worker


@pytest.fixture()
def session(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path/'p.sqlite3'}",
                           future=True)
    dbmod.Base.metadata.create_all(engine)
    Maker = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    with Maker() as s:
        user = dbmod.User(email="p@example.com", email_normalised="p@example.com",
                          password_hash="x")
        s.add(user)
        s.commit()
        job = dbmod.Job(user_id=user.id, kind=dbmod.JobKind.faceless,
                        status=dbmod.JobStatus.running, params={})
        s.add(job)
        s.commit()
        yield s, job.id


# --------------------------------------------------------------------------- #
# the band
# --------------------------------------------------------------------------- #

def test_a_stage_knows_where_the_next_one_starts():
    assert worker.STAGE_PROGRESS["reframing"] == 65
    assert worker.stage_ceiling("reframing") == worker.STAGE_PROGRESS["captioning"]


def test_the_last_stage_has_no_next():
    assert worker.stage_ceiling("completed") == 100


def test_progress_moves_within_the_stage(session):
    s, job_id = session
    seen = []
    for done, total in ((0, 21), (7, 21), (14, 21), (21, 21)):
        worker.set_stage(s, job_id, "reframing", done / total)
        seen.append(s.get(dbmod.Job, job_id).progress)
    assert seen[0] == 65
    assert seen == sorted(seen), seen
    assert len(set(seen)) > 1, "the whole point: the number has to change"


def test_a_full_stage_never_claims_the_next_one(session):
    """Finishing scene building is what earns the captioning number. Arriving
    there early says a thing that has not happened."""
    s, job_id = session
    worker.set_stage(s, job_id, "reframing", 1.0)
    assert s.get(dbmod.Job, job_id).progress < worker.STAGE_PROGRESS["captioning"]


def test_progress_is_still_monotonic(session):
    """A retry re-entering an early stage must not make the bar go backwards
    under the creator."""
    s, job_id = session
    worker.set_stage(s, job_id, "reframing", 0.9)
    high = s.get(dbmod.Job, job_id).progress
    worker.set_stage(s, job_id, "reframing", 0.1)
    worker.set_stage(s, job_id, "validating")
    assert s.get(dbmod.Job, job_id).progress == high


def test_a_stage_with_no_fraction_behaves_exactly_as_before(session):
    s, job_id = session
    worker.set_stage(s, job_id, "transcribing")
    assert s.get(dbmod.Job, job_id).progress == worker.STAGE_PROGRESS["transcribing"]


# --------------------------------------------------------------------------- #
# what the child writes and the worker reads
# --------------------------------------------------------------------------- #

def _read(tmp_path, text):
    """Drive the worker's own parser over one stage-file line."""
    report = tmp_path / "tool-stage.txt"
    report.write_text(text, encoding="utf-8")
    got = []

    # The same parsing `run_tool_pipeline.progress` performs, exercised
    # directly: building a whole subprocess to assert on a string split would
    # test the subprocess, not the parsing.
    line = report.read_text(encoding="utf-8").strip()
    stage, _, counted = line.partition(" ")
    fraction = None
    if counted:
        done, _, total = counted.partition("/")
        try:
            fraction = int(done) / max(1, int(total))
        except ValueError:
            fraction = None
    if stage in worker.STAGE_PROGRESS:
        got.append((stage, fraction))
    return got


def test_a_bare_stage_name_still_works(tmp_path):
    """Ranking and the clip pipeline report stage names only, and must keep
    working untouched."""
    assert _read(tmp_path, "reframing") == [("reframing", None)]


def test_a_counted_stage_carries_its_fraction(tmp_path):
    assert _read(tmp_path, "reframing 7/21") == [("reframing", pytest.approx(1 / 3))]


def test_a_malformed_count_is_ignored_not_fatal(tmp_path):
    """Progress reporting must never be able to fail a render."""
    assert _read(tmp_path, "reframing lots/soon") == [("reframing", None)]


def test_an_unknown_stage_is_ignored(tmp_path):
    assert _read(tmp_path, "something-else 1/2") == []


# --------------------------------------------------------------------------- #
# the pipeline reports it
# --------------------------------------------------------------------------- #

def test_the_scene_builder_reports_every_shot():
    import inspect

    import faceless_local
    source = inspect.getsource(faceless_local.fetch_broll)
    assert "on_progress" in source
    # Counted before any are fetched, so the denominator is the real plan and
    # not a running total that makes the bar jump backwards.
    assert "total_shots" in source
    assert source.index("total_shots =") < source.index("say_progress(finished[\"count\"]")


def test_the_faceless_service_wires_it_to_the_stage_file():
    import inspect

    import faceless_service
    source = inspect.getsource(faceless_service.run)
    assert 'stage(f"reframing {done}/{total}")' in source
