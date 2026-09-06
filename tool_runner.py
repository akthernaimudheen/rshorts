"""Private worker child for long-running Faceless and Ranking pipelines.

No web routes. The parent owns leases, cancellation and project settlement.
The child records provider dispatch/usage in the same database before sending
paid requests and returns only local output and non-secret provenance.
"""
import json
import os
import sys


def run(workdir: str) -> None:
    import voice_config
    voice_config.assert_startup_safe()
    with open(os.path.join(workdir, "tool-input.json"), encoding="utf-8") as handle:
        payload = json.load(handle)
    if payload["kind"] == "faceless":
        import faceless_service as service
    elif payload["kind"] == "ranking":
        import ranking_service as service
    else:
        raise ValueError("unsupported tool")

    def stage(value):
        temporary = os.path.join(workdir, "tool-stage.tmp")
        with open(temporary, "w", encoding="utf-8") as handle:
            handle.write(value)
        os.replace(temporary, os.path.join(workdir, "tool-stage.txt"))

    from sqlalchemy import select
    from db import Job, SessionLocal, TERMINAL_JOB_STATUSES
    with SessionLocal() as session:
        job = session.execute(select(Job).where(
            Job.id == payload["job_id"], Job.user_id == payload["user_id"])).scalar_one()
        if job.status in TERMINAL_JOB_STATUSES or job.cancel_requested_at:
            raise RuntimeError("Job no longer accepts rendering.")
        result = service.run(session, job, workdir, on_stage=stage)
    with open(os.path.join(workdir, "tool-result.json"), "w", encoding="utf-8") as handle:
        json.dump(result, handle)


if __name__ == "__main__":
    run(os.path.abspath(sys.argv[1]))
