"""export_settlement.py — nobody pays for a video they have not been given.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

Holding a flagged export while charging for it was the obvious hole in the
gate: the render succeeded, so the reservation was committed, and the customer
had paid for a file the product was refusing to hand over. This defers the
charge instead.

    needs_review   credits stay RESERVED - not charged, not refunded
    released       committed exactly once
    rejected       released back to the balance exactly once

WHY THE DEFERRAL LIVES IN `commit_for_job`
------------------------------------------
Three separate places settle a successful job: the queue on success, the
worker after it, and the stale-hold sweeper that runs from the usage ledger on
a timer. Putting the check at any one of them leaves the other two able to
charge a held export behind our backs - and the sweeper is the worst of the
three, because it would do it minutes later with nobody watching.

So the deferral is a single question asked inside `commit_for_job`, which all
three already go through. A caller cannot forget it, because a caller cannot
see it.

WHY THE TRANSITIONS TAKE THE USER LOCK
--------------------------------------
Release and reject are the same race from opposite ends: two operators, or one
operator and a retry, deciding at once. `commit` and `release` are each
individually idempotent - both re-read the reservation under the row lock and
return without effect unless it is still `held` - but the ASSET state is
written separately, and without a lock spanning both you can mark an export
released while its reservation is being refunded.

Taking `_lock_user` first serialises the pair, so the second caller sees the
first's decision and is refused rather than layering a second one on top.
"""

from __future__ import annotations

import export_gate


class SettlementConflict(Exception):
    """The export has already been decided, by somebody or something else."""

    def __init__(self, message: str, code: str = "already_decided"):
        super().__init__(message)
        self.code = code


def deferred(session, job_id: str) -> bool:
    """Whether this job's charge must wait for a review decision.

    True only while an export is genuinely undecided. Once released the charge
    is due; once rejected the reservation is refunded and any later commit is
    a no-op anyway, because the reservation is no longer `held`.

    Deliberately tolerant: any error answers False. A bug here must not be
    able to make a job free.
    """
    if not export_gate.enabled():
        return False
    try:
        from sqlalchemy import select

        from db import Asset, AssetKind
        rows = session.execute(
            select(Asset).where(Asset.job_id == job_id,
                                Asset.kind == AssetKind.clip)).scalars().all()
    except Exception:
        return False
    return any(export_gate.state(row.meta) == export_gate.NEEDS_REVIEW
               for row in rows)


def _decide(session, clip, actor, *, to: str, reason: str = ""):
    """Move one export to a terminal decision and settle it, under one lock."""
    import entitlements

    # Before anything is read, so a concurrent decision on the same owner
    # queues behind this one instead of interleaving with it.
    entitlements._lock_user(session, clip.user_id)
    session.refresh(clip)

    current = export_gate.state(clip.meta)
    if current == to:
        # Same decision, already applied. A retried request is not an error;
        # returning the settled state is what makes the endpoint safe to call
        # again after a dropped response.
        return {"state": current, "changed": False,
                "reservation": reservation_state(session, clip.job_id),
                "refunded": False, "chargeStranded": False}
    if current in export_gate.TERMINAL_DECISIONS:
        raise SettlementConflict(
            f"That export was already {current.replace('_', ' ')}.",
            code=f"already_{current}")
    if current != export_gate.NEEDS_REVIEW:
        raise SettlementConflict("That export is not awaiting review.",
                                 code="not_held")

    before = reservation_state(session, clip.job_id)
    if to == export_gate.REJECTED and _delivered_and_charged(current, before):
        # Refused, not "rejected with a stranded charge": with holds off the
        # owner already has this video and paid for it at render time. Taking
        # it back while keeping the charge is the one outcome nobody wants.
        # A refund, if one is due, is a deliberate credit grant.
        raise SettlementConflict(
            "That export was already delivered and charged, so rejecting it would "
            "take the video away and keep the charge. Grant credits deliberately "
            "if a refund is due.", code="delivered_and_charged")
    if to == export_gate.RELEASED:
        clip.meta = export_gate.release(clip.meta, actor)
        session.flush()
        # Only now does `deferred` answer False for this job, so the commit
        # below is the first one able to take effect. Idempotent in its own
        # right: a reservation that is not `held` is left alone.
        entitlements.commit_for_job(session, job_id=clip.job_id)
    else:
        clip.meta = export_gate.reject(clip.meta, actor, reason)
        session.flush()
        entitlements.release_for_job(session, job_id=clip.job_id)
    after = reservation_state(session, clip.job_id)

    # A rejection that refunded NOTHING is the case worth naming.
    #
    # Exports rendered before the charge was deferred were committed at
    # success, so their reservation is already `committed` and `release` -
    # correctly - declines to touch a settled one. Rejecting one of those
    # would otherwise report success while the customer stayed charged, which
    # is exactly the silent failure this whole area exists to remove. The
    # caller is told, so the credits can be granted deliberately.
    refunded = to == export_gate.REJECTED and after == "released"
    stranded = (to == export_gate.REJECTED and before == "committed")

    # Decided means there is nothing left to re-render, so the retained
    # narration and script go. Kept deliberately narrow: this is the only
    # place that knows an export has stopped being reviewable.
    try:
        import render_inputs
        render_inputs.discard(clip.job_id)
    except Exception:
        pass
    return {"state": to, "changed": True, "reservation": after,
            "refunded": refunded, "chargeStranded": stranded}


def _delivered_and_charged(review_state: str, reservation: str) -> bool:
    """A flagged export that holds did not gate and that has been paid for."""
    return (review_state == export_gate.NEEDS_REVIEW
            and not export_gate.enabled()
            and reservation == "committed")


def commercial_state(session, clip) -> str:
    """The export's state as an operator must act on it.

    `export_gate.state` plus the money. With holds on this is exactly
    `export_gate.state`. With holds off, a flagged, undecided export whose
    charge is already committed is DELIVERED_UNCHECKED: the owner has it and
    paid for it, so it is not waiting on anyone. A flagged export whose
    reservation is still only held keeps NEEDS_REVIEW - it has not been paid
    for, whatever the flag says about delivery.
    """
    current = export_gate.state(clip.meta)
    if current != export_gate.NEEDS_REVIEW or export_gate.enabled():
        return current                  # no reservation lookup needed
    if _delivered_and_charged(current, reservation_state(session, clip.job_id)):
        return export_gate.DELIVERED_UNCHECKED
    return current


def release(session, clip, actor):
    return _decide(session, clip, actor, to=export_gate.RELEASED)


def reject(session, clip, actor, reason: str = ""):
    return _decide(session, clip, actor, to=export_gate.REJECTED, reason=reason)


def reservation_state(session, job_id: str) -> str:
    """What the money is doing, for an operator view and for tests.

    Read-only. "held" here means reserved and undecided, which for a flagged
    export is the correct resting place rather than a leak.
    """
    try:
        from sqlalchemy import select

        from db import CreditReservation
        row = session.execute(select(CreditReservation).where(
            CreditReservation.job_id == job_id)).scalar_one_or_none()
    except Exception:
        return "unknown"
    return row.status.value if row is not None else "none"
