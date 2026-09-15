"""export_gate.py — a render nobody confirmed is not a finished product.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

Scene verification tells us how often the footage does not match the line it
illustrates. On a cold topic that is most of the shots: one live render of
"why bridges are built to sway in the wind" shipped a skateboarder for "bridge
deck vibrating" and a welder for "metal rods bending", with seven of eight
shots flagged. Turning verification on did not cause that - ranking had been
choosing those clips all along, silently. What changed is that we can now see
it before the viewer does.

Which creates an obligation. A finished-LOOKING video full of known mismatches
costs far more confidence than an honest "this one needs a look", because the
first teaches someone that the tool cannot be trusted and the second teaches
them that it checks.

WHAT THIS IS AND IS NOT
-----------------------
A stopgap, and deliberately a blunt one. The real answer is a review screen
where the creator sees each flagged scene and swaps the clip - at which point
this gate becomes the thing that routes work INTO that screen rather than a
wall. Until that exists, an unconfirmed export is held rather than handed
over.

It gates DELIVERY, not rendering. The job succeeds, the file is stored, the
provenance is intact and nothing is thrown away. An operator releases it and
the creator gets exactly the video that was always there.

WHY OPERATORS ARE EXEMPT
------------------------
Holding flagged output from the person diagnosing flagged output would make
the tool impossible to work on. Staff see everything, always, and the whole
point of this pass was to make what they see complete.

CREDITS ARE NOT TOUCHED HERE
----------------------------
Settlement is idempotent and happens exactly once at a terminal state; a
refund path that races an operator release could pay a customer back for a
video they then receive. Whether a held export should be charged for is a real
question and it belongs in the same change as the review screen, not in a
gate. Recorded here so it is a decision rather than an oversight.
"""

from __future__ import annotations

import os

import accounts

# The code the API returns and the interface branches on. One token, so a
# client cannot mistake "held" for "still rendering" or "failed".
HELD_CODE = "scene_review_required"

MESSAGE = ("This video has scenes we could not confirm match the narration, "
           "so it is waiting on a review before download.")


# --------------------------------------------------------------------------- #
# the four states an export can be in
# --------------------------------------------------------------------------- #
#
# Named rather than inferred. Before this, "can it be downloaded" was worked
# out afresh at each call site from a handful of metadata keys, which is how a
# forced fallback came to be treated as an approved pick - the same mistake as
# state-plus-reason inside the verifier, one level up.
#
# The money follows the state exactly: needs_review holds the reservation,
# released charges it once, rejected refunds it once. Nothing else moves it.

VERIFIED = "verified"          # nothing flagged; deliverable; charged
NEEDS_REVIEW = "needs_review"  # flagged; withheld; credits still only RESERVED
RELEASED = "released"          # an operator approved it; deliverable; charged
REJECTED = "rejected"          # an operator refused it; withheld; refunded

STATES = (VERIFIED, NEEDS_REVIEW, RELEASED, REJECTED)

# The two an operator can move an export to, and only from NEEDS_REVIEW.
TERMINAL_DECISIONS = (RELEASED, REJECTED)

# Flagged, but NOT held: holds are off (BETA_HOLD_FLAGGED_EXPORTS=false) and
# the charge was committed when the render succeeded. The owner already has
# the video and has paid for it, so the flag is quality information, not a
# gate - it is never an actionable hold and cannot be rejected, because a
# rejection would take the video back and keep the charge.
#
# Not returned by `state(meta)`: it depends on the reservation, which lives in
# the database. `export_settlement.commercial_state` derives it for the
# operator surface. The owner-facing state is unchanged.
DELIVERED_UNCHECKED = "delivered_unchecked"

RELEASED_AT = "sceneReviewReleasedAt"
RELEASED_BY = "sceneReviewReleasedBy"
REJECTED_AT = "sceneReviewRejectedAt"
REJECTED_BY = "sceneReviewRejectedBy"
REJECTED_REASON = "sceneReviewRejectedReason"


def state(meta) -> str:
    """Which of the four this export is in.

    Order matters: a decision, once made, outranks the flag that prompted it.
    The flag is never erased, so "why was this released" stays answerable.
    """
    if not isinstance(meta, dict):
        return VERIFIED
    if meta.get(REJECTED_AT):
        return REJECTED
    if meta.get(RELEASED_AT):
        return RELEASED
    if meta.get("needsSceneReview"):
        return NEEDS_REVIEW
    return VERIFIED


def decided(meta) -> bool:
    """Whether an operator has already ruled on this one."""
    return state(meta) in TERMINAL_DECISIONS


def deliverable(meta) -> bool:
    """Whether the owner may have the file at all, ignoring who is asking.

    Rejected is NOT deliverable: the customer has been refunded, so handing
    over the video afterwards would be giving it away.
    """
    return state(meta) in (VERIFIED, RELEASED)


def enabled() -> bool:
    """On by default. The gate exists because the flags are real."""
    return (os.environ.get("BETA_HOLD_FLAGGED_EXPORTS", "true").strip().lower()
            in {"1", "true", "yes", "on"})


def flagged(meta) -> bool:
    """Whether this export has scenes nobody confirmed.

    Reads the video-level fact the pipeline already records. An export with no
    scene information at all - a clip job, anything rendered before
    verification existed - is not flagged: absence of a check is not evidence
    of a problem, and retroactively holding old work would be a lie about what
    was measured.
    """
    if not isinstance(meta, dict):
        return False
    return bool(meta.get("needsSceneReview"))


def released(meta) -> bool:
    """Whether an operator has already let this one through."""
    return state(meta) == RELEASED


def rejected(meta) -> bool:
    return state(meta) == REJECTED


def held(meta, user) -> bool:
    """Whether THIS viewer may not have THIS export yet.

    A property of the pair, not of the file: the same clip is held from its
    owner and visible to an operator, which is what makes the hold
    diagnosable instead of a dead end.

    A rejected export stays held from its owner even with the gate switched
    off, because by then they have been refunded for it. Turning the feature
    off must not hand back videos somebody has already been paid back for.
    """
    if rejected(meta):
        return not accounts.is_admin(user)
    if not enabled():
        return False
    if deliverable(meta):
        return False
    return not accounts.is_admin(user)


def unresolved_count(meta) -> int:
    if not isinstance(meta, dict):
        return 0
    return len(meta.get("unresolvedScenes") or [])


def visual_summary(meta) -> dict:
    """What the scenes of this video are made of, as counts the owner can read.

    The beta ships scenes nobody checked, so the honest thing to tell a
    creator is what kind of visual each one is - not which model looked or
    what it thought. Counts only; no provider or diagnostic detail.
    """
    entries = (meta.get("attribution") or []) if isinstance(meta, dict) else []
    summary = {"scenes": 0, "footage": 0, "aiImages": 0, "titleCards": 0, "checked": 0}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        summary["scenes"] += 1
        provider = entry.get("provider")
        ai_image = (entry.get("provenance_state") in ("AI_UNVERIFIED", "VERIFIED_AI")
                    or (entry.get("media_type") == "generated"
                        and provider not in (None, "rshorts-generated")))
        if ai_image:
            summary["aiImages"] += 1
        elif provider == "rshorts-generated":
            summary["titleCards"] += 1
        else:
            summary["footage"] += 1
        if entry.get("verificationStatus") == "verified":
            summary["checked"] += 1
    return summary


def explain(meta) -> str:
    """What to tell the owner. Never the model's raw reasoning.

    The count is honest and actionable; the per-scene detail is written for an
    operator reading a log and would only alarm someone who cannot act on it.
    No provider name, no model name, no budget: those are facts about how we
    work, not about their video.
    """
    if rejected(meta):
        return ("This video did not pass review, so it was not delivered and "
                "the credits have been returned to your balance.")
    count = unresolved_count(meta)
    if count == 1:
        return ("One scene could not be confirmed to match its narration, "
                "so this video is waiting on a review.")
    if count:
        return (f"{count} scenes could not be confirmed to match their "
                f"narration, so this video is waiting on a review.")
    return MESSAGE


def release(meta, admin) -> dict:
    """Mark an export as reviewed and let it through.

    Returns new metadata; the caller persists it. Who and when are recorded
    because a release is somebody overriding an automated judgement, and that
    should never be anonymous.
    """
    from db import utcnow
    base = dict(meta) if isinstance(meta, dict) else {}
    base[RELEASED_AT] = utcnow().isoformat()
    base[RELEASED_BY] = getattr(admin, "id", None)
    return base


def reject(meta, admin, reason: str = "") -> dict:
    """Refuse an export. The owner does not get it and is refunded.

    The flag and the evidence are kept, not erased: "why was this rejected"
    has to stay answerable after the fact, and the same scenes are what a
    later fix has to address.
    """
    from db import utcnow
    base = dict(meta) if isinstance(meta, dict) else {}
    base[REJECTED_AT] = utcnow().isoformat()
    base[REJECTED_BY] = getattr(admin, "id", None)
    base[REJECTED_REASON] = " ".join(str(reason or "").split())[:300]
    return base
