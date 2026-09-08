"""scene_review.py — resolve the scenes nobody could confirm.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

The gate withholds a flagged export. That is only defensible if there is a way
to resolve it, so this is the other half: an operator works through the
flagged scenes one at a time and each one ends in a decision.

    accept    a human looked and it is fine
    replace   search again, verify again, and swap the footage

Both are recorded per scene. An export can be released once every flagged
scene has one, which is what stops "release" from becoming a button somebody
clicks without looking.

WHY A REPLACEMENT GOES THROUGH THE SAME PIPELINE
------------------------------------------------
`stock_media.fetch` with `scene_vision.verify`, exactly as a render does. A
replacement path with its own, looser search would be a way to launder
unchecked footage past the gate that exists to catch it - and the operator
would have no more evidence about the new clip than about the old one.

The requirement is rebuilt from the ORIGINAL beat, not supplied by the
caller. An operator may correct the search terms, because a bad query is
usually the actual problem; they may not edit what the footage has to show,
because that would be moving the target until something hits it.

WHY A REPLACEMENT MUST RE-RENDER
--------------------------------
Swapping the record without rebuilding the video would leave the same wrong
clip on screen with a note attached, which is worse than not offering the
feature. The rebuild reuses the retained narration, so it costs no provider
spend and cannot change what the video says.
"""

from __future__ import annotations

import os
import shutil
import tempfile

import export_gate
import render_inputs
import scene_vision
import stock_media

DECISIONS_KEY = "sceneDecisions"

ACCEPTED = "accepted"
REPLACED = "replaced"


class ReplacementUnavailable(Exception):
    def __init__(self, message: str, code: str = "unavailable"):
        super().__init__(message)
        self.code = code


# --------------------------------------------------------------------------- #
# which scenes still need a decision
# --------------------------------------------------------------------------- #

def _key(beat, shot) -> str:
    return f"{int(beat)}:{int(shot)}"


def decisions(meta) -> dict:
    if not isinstance(meta, dict):
        return {}
    return dict(meta.get(DECISIONS_KEY) or {})


def flagged_scenes(meta) -> list:
    if not isinstance(meta, dict):
        return []
    return list(meta.get("unresolvedScenes") or [])


def outstanding(meta) -> list:
    """Flagged scenes with no decision yet."""
    made = decisions(meta)
    return [scene for scene in flagged_scenes(meta)
            if _key(scene.get("beat") or 0, scene.get("shot") or 1) not in made]


def all_resolved(meta) -> bool:
    """True for a clean export too: nothing flagged is nothing outstanding."""
    return not outstanding(meta)


def shots(meta) -> list:
    """Every shot in the export, with its verdict and any decision.

    The whole list, not only the flagged ones: an operator judging whether a
    scene belongs needs to see what sits either side of it.
    """
    made = decisions(meta)
    rows = []
    for entry in (meta or {}).get("attribution") or []:
        beat, shot = entry.get("beat") or 0, entry.get("shot", 1)
        rows.append({
            "beat": beat,
            "shot": shot,
            "query": entry.get("query"),
            "provider": entry.get("provider"),
            "assetId": entry.get("asset_id"),
            "sourceUrl": entry.get("source_url"),
            "state": entry.get("verificationState", "uninspected"),
            "status": entry.get("verificationStatus", "unverified_not_inspected"),
            "reason": entry.get("verificationReason"),
            "explanation": entry.get("reviewReason"),
            "saw": ((entry.get("verification") or {}).get("detail") or "")[:300],
            "confidence": (entry.get("verification") or {}).get("confidence"),
            "forcedFallback": bool(entry.get("forcedFallback")),
            "rejectedBefore": entry.get("rejectedBefore", 0),
            "needsReview": bool(entry.get("needsReview")),
            "decision": made.get(_key(beat, shot)),
        })
    return rows


# --------------------------------------------------------------------------- #
# accept
# --------------------------------------------------------------------------- #

def _record(meta, beat, shot, entry) -> dict:
    base = dict(meta) if isinstance(meta, dict) else {}
    made = dict(base.get(DECISIONS_KEY) or {})
    made[_key(beat, shot)] = entry
    base[DECISIONS_KEY] = made
    return base


def accept(meta, *, beat: int, shot: int, actor, note: str = "") -> dict:
    """An operator overruling the verifier on one scene.

    A legitimate outcome: the verifier rejected a clip whose own recorded
    reason described a match, and it will do so again. Recorded as an
    OVERRIDE, never as a pass - the scene keeps its unverified verdict, and
    what changes is that a named human took responsibility for it.
    """
    from db import utcnow
    return _record(meta, beat, shot, {
        "decision": ACCEPTED,
        "by": getattr(actor, "id", None),
        "at": utcnow().isoformat(),
        "note": " ".join(str(note or "").split())[:300],
    })


# --------------------------------------------------------------------------- #
# replace
# --------------------------------------------------------------------------- #

def _requirement_from(entry) -> scene_vision.MustShow:
    """Rebuild the contract this scene was always held to.

    From the record written at render time, so the bar is identical. Taking it
    from the request instead would let a replacement move the target until
    something passed.
    """
    verification = (entry.get("verification") or {})
    saved = entry.get("mustShow") or {}
    return scene_vision.MustShow(
        subject=saved.get("subject", "") or "",
        action=saved.get("action", "") or "",
        setting=saved.get("setting", "") or "",
        relationship=saved.get("relationship", "") or "",
        forbidden=tuple(saved.get("forbidden") or ()),
    ) if saved else scene_vision.MustShow(
        subject=verification.get("subject", "") or "",
        action=verification.get("action", "") or "")


def _entry_for(meta, beat, shot):
    for entry in (meta or {}).get("attribution") or []:
        if (entry.get("beat") or 0) == beat and entry.get("shot", 1) == shot:
            return entry
    return None


def replace_scene(clip, *, beat: int, shot: int, query: str, actor) -> dict:
    """Search again for one scene, through the real pipeline.

    Returns what was found and whether it verified. A replacement that does
    NOT verify is still recorded and still offered, because the operator can
    see the evidence and decide - but it is never silently treated as a fix.
    """
    meta = clip.meta if isinstance(clip.meta, dict) else {}
    entry = _entry_for(meta, beat, shot)
    if entry is None:
        raise ReplacementUnavailable("No such scene in this export.",
                                     code="no_such_scene")
    saved = render_inputs.load(clip.job_id)
    if saved is None:
        raise ReplacementUnavailable(
            "The inputs for this render were not retained, so its scenes "
            "cannot be replaced. Accept, reject, or regenerate.",
            code="inputs_missing")

    span = 0.0
    for candidate in saved.get("shots") or []:
        credit = candidate.get("provenance") or {}
        if (credit.get("beat") or 0) == beat and credit.get("shot", 1) == shot:
            span = float(candidate.get("seconds") or 0.0)
            break
    if span <= 0:
        raise ReplacementUnavailable("That scene has no duration recorded.",
                                     code="no_such_scene")

    must_show = _requirement_from(entry)
    context = ((saved.get("script") or {}).get("story_context") or "")
    wanted = " ".join(str(query or "").split())[:100] or str(entry.get("query") or "")
    if not wanted:
        raise ReplacementUnavailable("Give a search to try.", code="no_query")

    # Everything already used in this export, so a replacement cannot be the
    # clip sitting in the next scene.
    used = {f"{item.get('provider')}:{item.get('asset_id')}"
            for item in (meta.get("attribution") or [])
            if item.get("asset_id")}

    seen = []

    def _inspect(path, provenance):
        verdict = scene_vision.verify(path, must_show, stock_media_cache(),
                                      duration=span, context=context)
        if verdict is not None:
            seen.append(verdict)
        return verdict

    budget = scene_vision.max_candidates() if scene_vision.enabled() else 0
    found = stock_media.fetch([wanted], span, stock_media_cache(),
                              log=lambda message: None, exclude=used,
                              inspect=_inspect if budget else None,
                              inspect_budget=budget)
    if not found:
        return {"found": False, "verified": False, "query": wanted,
                "message": "Nothing usable came back for that search."}

    path, credit, _source = found
    verified = not credit.get("needsReview")
    from db import utcnow
    proposal = {
        "path": path,
        "query": wanted,
        "provider": credit.get("provider"),
        "assetId": credit.get("asset_id"),
        "sourceUrl": credit.get("source_url"),
        "status": credit.get("verificationStatus", "unverified_not_inspected"),
        "saw": ((credit.get("verification") or {}).get("detail") or "")[:300],
        "confidence": (credit.get("verification") or {}).get("confidence"),
        "verified": verified,
        "credit": credit,
    }
    clip.meta = _record(meta, beat, shot, {
        "decision": REPLACED,
        "by": getattr(actor, "id", None),
        "at": utcnow().isoformat(),
        "query": wanted,
        "verified": verified,
        "provider": credit.get("provider"),
        "assetId": credit.get("asset_id"),
        # The new clip's own provenance, so the rebuild has everything it
        # needs and the attribution file stays correct.
        "replacement": {k: v for k, v in credit.items() if k != "vision"},
        "path": path,
        "applied": False,
    })
    return {"found": True, **{k: v for k, v in proposal.items()
                              if k not in ("credit", "path")}}


def stock_media_cache() -> str:
    import faceless_local
    return faceless_local.STOCK_CACHE


# --------------------------------------------------------------------------- #
# rebuild
# --------------------------------------------------------------------------- #

def pending_replacements(meta) -> list:
    return [(key, value) for key, value in decisions(meta).items()
            if value.get("decision") == REPLACED and not value.get("applied")]


def rerender(db, clip, *, actor) -> dict:
    """Rebuild the video with the accepted replacements in it.

    Narration is reused verbatim from the retained inputs: the words have not
    changed, so re-synthesising would charge the customer again for the same
    sentences and produce a subtly different read of them.
    """
    import faceless_local

    meta = clip.meta if isinstance(clip.meta, dict) else {}
    pending = pending_replacements(meta)
    if not pending:
        raise ReplacementUnavailable("Nothing has been replaced yet.",
                                     code="nothing_to_apply")
    saved = render_inputs.load(clip.job_id)
    if saved is None:
        raise ReplacementUnavailable(
            "The inputs for this render were not retained.",
            code="inputs_missing")

    swaps = {key: value for key, value in pending}
    shot_list, attribution, missing = [], [], []
    for candidate in saved.get("shots") or []:
        credit = dict(candidate.get("provenance") or {})
        key = _key(credit.get("beat") or 0, credit.get("shot", 1))
        path = candidate.get("path")
        swap = swaps.get(key)
        if swap:
            path = swap.get("path")
            credit = {**(swap.get("replacement") or {}),
                      "beat": credit.get("beat"), "shot": credit.get("shot"),
                      "sourceStart": (swap.get("replacement") or {}).get(
                          "sourceStart", 0.0)}
        if not path or not os.path.isfile(path):
            # A gradient card lived in the deleted render directory, and a
            # cached clip can be evicted. Neither is a reason to lose the
            # rebuild, so the scene is regenerated as a card and reported.
            missing.append(key)
            path = None
        shot_list.append({"path": path, "seconds": candidate.get("seconds"),
                          "start": credit.get("sourceStart", 0.0),
                          "provenance": credit})
        attribution.append(credit)

    workdir = tempfile.mkdtemp(prefix=f"rereview-{clip.job_id[:8]}-")
    try:
        script = faceless_local._Script.model_validate(saved["script"])
        for index, shot in enumerate(shot_list):
            if shot["path"] is None:
                card = os.path.join(workdir, f"card_{index:02d}.mp4")
                faceless_local._gradient_card(
                    str(shot["provenance"].get("query") or "scene"), card,
                    float(shot["seconds"] or 1.0), index)
                shot["path"] = card
        final = faceless_local.assemble(
            script, [shot["path"] for shot in shot_list],
            [float(value) for value in saved["durations"]],
            saved["voWav"], workdir, log=lambda message: None, music=False,
            shot_list=shot_list)
        if not final or not os.path.isfile(final):
            raise ReplacementUnavailable("The rebuild produced no file.",
                                         code="render_failed")
        stored = _restore(db, clip, final, attribution, swaps)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    return {"replaced": len(swaps), "missingSources": missing,
            "sizeBytes": stored}


def _restore(db, clip, final: str, attribution: list, swaps: dict) -> int:
    """Put the rebuilt video where the old one was, under the same key.

    The same storage key on purpose: the owner's download link, the retention
    row and the audit trail all point at this asset, and minting a second one
    would leave the first still reachable - a superseded video that is still
    downloadable is exactly the outcome the review exists to prevent.
    """
    import storage
    from db import utcnow

    stored = storage.backend().import_file(clip.storage_key, final, "video/mp4")
    clip.size_bytes = stored.size_bytes

    meta = dict(clip.meta or {})
    meta["attribution"] = attribution
    # Recomputed from the rebuilt shot list, not carried over: after a
    # replacement the count of unconfirmed scenes has genuinely changed, and
    # leaving the old number would misreport the thing the gate acts on.
    unresolved = [entry for entry in attribution if entry.get("needsReview")]
    meta["unresolvedScenes"] = [
        {"beat": entry.get("beat"), "shot": entry.get("shot", 1),
         "query": entry.get("query"),
         "state": entry.get("verificationState", "uninspected"),
         "status": entry.get("verificationStatus", "unverified_not_inspected"),
         "forcedFallback": bool(entry.get("forcedFallback")),
         "rejectedBefore": entry.get("rejectedBefore", 0),
         "reason": entry.get("verificationReason"),
         "explanation": entry.get("reviewReason")}
        for entry in unresolved]
    meta["needsSceneReview"] = bool(unresolved)

    made = dict(meta.get(DECISIONS_KEY) or {})
    for key in swaps:
        if key in made:
            made[key] = {**made[key], "applied": True,
                         "appliedAt": utcnow().isoformat()}
    meta[DECISIONS_KEY] = made
    meta["rerenderedAt"] = utcnow().isoformat()
    clip.meta = meta
    db.flush()
    return stored.size_bytes
