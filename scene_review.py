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
import time
import uuid

import export_gate
import render_inputs
import scene_vision
import stock_media
import visual_fallback

DECISIONS_KEY = "sceneDecisions"

ACCEPTED = "accepted"
REPLACED = "replaced"
# One sentence for both the commit reply and the reloaded manifest, so the
# creator reads the same thing before and after a refresh.
# The UI already titles the notice "Replacement saved", so the sentence does not repeat it.
REPLACEMENT_SAVED_MESSAGE = ("Your current video hasn't changed - this scene will use "
                             "the new footage when the video is rebuilt.")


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
    """Flagged scenes without a verified replacement or explicit acceptance."""
    made = decisions(meta)
    rows = []
    for scene in flagged_scenes(meta):
        decision = made.get(_key(scene.get("beat") or 0, scene.get("shot") or 1))
        if not decision:
            rows.append(scene)
            continue
        if decision.get("decision") == ACCEPTED:
            continue
        if decision.get("decision") == REPLACED and decision.get("verified") is True:
            continue
        rows.append(scene)
    return rows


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
    # Charged to a per-request budget like the creator search: this operator
    # route was bounded only by the candidate count, not by vision calls.
    import job_budget
    request_budget = job_budget.JobBudget(max_vision_calls=replace_vision_budget(),
                                          max_seconds=120.0)

    def _inspect(path, provenance):
        if not request_budget.claim_vision_call():
            return scene_vision.uninspected(
                scene_vision.BUDGET_EXHAUSTED,
                f"the search vision budget was spent ({request_budget.vision_calls} calls)")
        started = time.monotonic()
        verdict = scene_vision.verify(path, must_show, stock_media_cache(),
                                      duration=span, context=context)
        cached = bool(verdict is not None and verdict.cached)
        request_budget.release_vision_call(
            cached=cached, seconds=0.0 if cached else time.monotonic() - started)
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
    verified = (
        (credit.get("verificationStatus") == "verified"
         or credit.get("verificationState") == scene_vision.VERIFIED)
        and not credit.get("needsReview")
    )
    from db import utcnow
    replacement_credit = dict(credit)
    if not verified:
        replacement_credit.update({
            "verified": False,
            "needsReview": True,
            "verificationStatus": replacement_credit.get(
                "verificationStatus", "unverified_not_inspected"),
            "reviewReason": replacement_credit.get(
                "reviewReason", "replacement was not verified"),
        })
    proposal = {
        "path": path,
        "query": wanted,
        "provider": replacement_credit.get("provider"),
        "assetId": replacement_credit.get("asset_id"),
        "sourceUrl": replacement_credit.get("source_url"),
        "status": replacement_credit.get("verificationStatus", "unverified_not_inspected"),
        "saw": ((replacement_credit.get("verification") or {}).get("detail") or "")[:300],
        "confidence": (replacement_credit.get("verification") or {}).get("confidence"),
        "verified": verified,
        "credit": replacement_credit,
    }
    clip.meta = _record(meta, beat, shot, {
        "decision": REPLACED,
        "by": getattr(actor, "id", None),
        "at": utcnow().isoformat(),
        "query": wanted,
        "verified": verified,
        "provider": replacement_credit.get("provider"),
        "assetId": replacement_credit.get("asset_id"),
        # The new clip's own provenance, so the rebuild has everything it
        # needs and the attribution file stays correct.
        "replacement": {k: v for k, v in replacement_credit.items() if k != "vision"},
        "path": path,
        "applied": False,
    })
    return {"found": True, **{k: v for k, v in proposal.items()
                              if k not in ("credit", "path")}}


def stock_media_cache() -> str:
    configured = os.environ.get("STOCK_CACHE_DIR", "").strip()
    if configured:
        return configured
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
            # Operator replacements stored a path; creator decisions store
            # provider/query/asset id only, and the file is derived here.
            path = swap.get("path") or resolve_cached_asset(
                swap.get("provider"), swap.get("query"), swap.get("assetId"))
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
            credit = visual_fallback.procedural_fallback_provenance(
                beat=credit.get("beat") or 0,
                shot=credit.get("shot", 1),
                query=str(credit.get("query") or "scene"),
                reason="missing_source",
                review_reason="the original visual source was unavailable during rebuild",
            )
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

# --------------------------------------------------------------------------- #
# Phase 6.1: Read-Only Scene Manifest & Inspection
# --------------------------------------------------------------------------- #

def is_scene_editing_enabled() -> bool:
    """Feature flag for Scene-Level Control & Inspection (Phase 6.1+).
    Default false until explicitly enabled in environment."""
    return (os.environ.get("SCENE_LEVEL_EDITING_ENABLED", "false").strip().lower()
            in {"1", "true", "yes", "on"})


def determine_provenance(entry: dict) -> str:
    """Authoritative bounded provenance state.

    Bounded states:
      VERIFIED_STOCK
      VERIFIED_REAL_SOURCE
      VERIFIED_AI
      VERIFIED_PROCEDURAL
      PROCEDURAL_UNVERIFIED (generated placeholder requiring review)
      AI_UNVERIFIED  (temporary beta: Cloudflare image never vision-checked)
      UNVERIFIED
    """
    raw_state = entry.get("provenance_state") or entry.get("verification_state")
    if raw_state == "AI_UNVERIFIED":
        # Checked first: such a shot is also a fallback, and the fallback rule
        # below would otherwise report it as VERIFIED_PROCEDURAL.
        return "AI_UNVERIFIED"
    if raw_state == "PROCEDURAL_UNVERIFIED":
        return "PROCEDURAL_UNVERIFIED"
    if raw_state in (
        "VERIFIED_STOCK",
        "VERIFIED_REAL_SOURCE",
        "VERIFIED_AI",
        "VERIFIED_PROCEDURAL",
    ):
        return raw_state

    provider = str(entry.get("provider") or "").lower()
    if (entry.get("verificationStatus") == "fallback_unverified"
            or entry.get("needsReview") is True):
        if provider in ("rshorts-generated", "procedural", "card"):
            return "PROCEDURAL_UNVERIFIED"
    if provider in ("rshorts-generated", "procedural", "card"):
        return "VERIFIED_PROCEDURAL"

    if entry.get("verificationStatus") == "verified" or entry.get("verificationState") == "verified":
        if provider in ("wikimedia", "nasa"):
            return "VERIFIED_REAL_SOURCE"
        if provider in ("cloudflare", "gemini", "imagen", "workers_ai"):
            return "VERIFIED_AI"
        return "VERIFIED_STOCK"

    if entry.get("forcedFallback") or entry.get("fallback"):
        return "VERIFIED_PROCEDURAL"

    return "UNVERIFIED"


def _safe_status(entry: dict, made_decision: dict | None = None) -> str:
    """Creator-safe status code for a shot."""
    if made_decision:
        dec = made_decision.get("decision")
        if dec == ACCEPTED:
            return "accepted_override"
        if dec == REPLACED:
            return "replaced" if made_decision.get("verified") is True else "needs_review"
    if entry.get("needsReview"):
        return "needs_review"
    prov = determine_provenance(entry)
    if prov == "PROCEDURAL_UNVERIFIED":
        return "needs_review"
    if prov == "VERIFIED_PROCEDURAL":
        return "card_fallback"
    if entry.get("verificationStatus") == "verified" or entry.get("verificationState") == "verified":
        return "verified"
    return "unverified"


def _safe_verification_summary(status: str) -> str:
    """High-level summary without leaking models, prompts, or exception traces."""
    if status == "verified":
        return "Verified against scene requirements."
    if status == "needs_review":
        return "Flagged for scene review."
    if status == "card_fallback":
        return "Generated typography card."
    if status == "accepted_override":
        return "Approved by operator override."
    if status == "replaced":
        return "Replacement saved (not re-rendered yet)."
    return "Verification unconfirmed."


def manifest(clip) -> dict:
    """Read-only, creator-safe scene manifest describing editable visual shots.

    Owner-scoped. Omits all internal diagnostics, provider secrets,
    exception strings, model IDs, and filesystem paths.
    """
    meta = clip.meta if isinstance(clip.meta, dict) else {}
    job_id = getattr(clip, "job_id", "") or ""
    saved = render_inputs.load(job_id) if job_id else None

    can_rerender = render_inputs.available(job_id) if job_id else False
    cache_root = os.path.realpath(stock_media_cache())

    # Extract beats script mapping if inputs are available
    beats_map = {}
    saved_shots = []
    if saved and isinstance(saved.get("script"), dict):
        for idx, beat_obj in enumerate(saved["script"].get("beats") or []):
            beats_map[idx + 1] = beat_obj
    if saved and isinstance(saved.get("shots"), list):
        saved_shots = saved["shots"]

    attribution_entries = meta.get("attribution") or []
    made = decisions(meta)

    # Build index of saved shots by beat and shot
    saved_by_key = {}
    for candidate in saved_shots:
        cred = candidate.get("provenance") or {}
        b = cred.get("beat") or 1
        s = cred.get("shot") or 1
        saved_by_key[_key(b, s)] = candidate

    shot_items = []
    if attribution_entries:
        for entry in attribution_entries:
            b = int(entry.get("beat") or 1)
            s = int(entry.get("shot") or 1)
            k = _key(b, s)
            cand = saved_by_key.get(k, {})
            shot_items.append((b, s, entry, cand))
    elif saved_shots:
        for cand in saved_shots:
            cred = cand.get("provenance") or {}
            b = int(cred.get("beat") or 1)
            s = int(cred.get("shot") or 1)
            shot_items.append((b, s, cred, cand))

    rendered_shots = []
    total_seconds = 0.0

    for b, s, entry, cand in shot_items:
        k = _key(b, s)
        beat_obj = beats_map.get(b, {})

        # Duration calculation
        seconds = float(cand.get("seconds") or entry.get("duration") or 0.0)
        if seconds <= 0.0 and getattr(clip, "duration_seconds", None) and len(shot_items) > 0:
            seconds = float(clip.duration_seconds) / len(shot_items)
        seconds = round(seconds, 3)
        total_seconds += seconds

        # Narration
        narration = str(beat_obj.get("narration") or "")
        if not narration and isinstance(meta.get("narration"), list):
            if 0 <= b - 1 < len(meta["narration"]):
                narration = str(meta["narration"][b - 1])

        # Visual Intent
        visual_intent = str(entry.get("query") or beat_obj.get("visual_query") or "")

        # MustShow contract (user safe)
        saved_ms = entry.get("mustShow") or {}
        must_show = {
            "subject": str(saved_ms.get("subject") or beat_obj.get("must_show_subject") or ""),
            "action": str(saved_ms.get("action") or beat_obj.get("must_show_action") or ""),
            "setting": str(saved_ms.get("setting") or beat_obj.get("must_show_setting") or ""),
            "relationship": str(saved_ms.get("relationship") or ""),
            "forbidden": list(saved_ms.get("forbidden") or beat_obj.get("forbidden_substitutions") or []),
        }

        # Provenance
        provenance = determine_provenance(entry)

        # Decision
        dec_rec = made.get(k)
        decision_info = None
        if dec_rec:
            decision_info = {
                "decision": dec_rec.get("decision"),
                "at": dec_rec.get("at"),
            }
            if dec_rec.get("decision") == REPLACED:
                decision_info["applied"] = bool(dec_rec.get("applied", False))
                decision_info["provider"] = dec_rec.get("provider")
                decision_info["assetId"] = dec_rec.get("assetId")
                decision_info["message"] = (
                    REPLACEMENT_SAVED_MESSAGE
                    if not dec_rec.get("applied") else "Replacement applied."
                )

        # Status
        status = _safe_status(entry, dec_rec)
        summary = _safe_verification_summary(status)

        # Preview capability check: file must exist in STOCK_CACHE
        cand_path = cand.get("path")
        preview_available = False
        if cand_path and os.path.isfile(cand_path):
            try:
                real_p = os.path.realpath(cand_path)
                if real_p.startswith(cache_root):
                    preview_available = True
            except OSError:
                preview_available = False

        clip_id = str(clip.id) if hasattr(clip, "id") else ""
        preview_url = f"/api/clips/{clip_id}/scenes/{b}/{s}/preview" if (preview_available and clip_id) else None

        rendered_shots.append({
            "sceneId": k,
            "beat": b,
            "shot": s,
            "seconds": seconds,
            "narration": narration,
            "visualIntent": visual_intent,
            "provenance": provenance,
            "provider": str(entry.get("provider") or "unknown"),
            "assetId": str(entry.get("asset_id") or f"{b}-{s}"),
            "sourceUrl": entry.get("source_url") or None,
            "status": status,
            "mustShow": must_show,
            "verificationSummary": summary,
            "previewAvailable": preview_available,
            "previewUrl": preview_url,
            "decision": decision_info,
            "canReplace": is_scene_editing_enabled(),
        })

    clip_duration = float(getattr(clip, "duration_seconds", None) or total_seconds or 0.0)

    return {
        "clipId": str(getattr(clip, "id", "")),
        "jobId": job_id,
        "title": meta.get("title") or getattr(clip, "display_name", "") or f"Clip_{str(getattr(clip, 'id', ''))[:8]}",
        "state": export_gate.state(meta),
        "unresolvedCount": export_gate.unresolved_count(meta),
        "totalDuration": round(clip_duration, 3),
        "canReRender": can_rerender,
        "canReplace": is_scene_editing_enabled(),
        "shots": rendered_shots,
    }



# --------------------------------------------------------------------------- #
# Phase 6.3: Creator Scene-Level Stock Replacement
# --------------------------------------------------------------------------- #
#
# A creator asks for better footage for ONE scene. The server searches stock,
# runs every candidate through the same scene checker the render uses, and
# offers back only footage that checker verified. The creator picks one; the
# choice is recorded, and nothing about the existing MP4 changes.
#
# WHAT THE CREATOR CAN AND CANNOT INFLUENCE
# -----------------------------------------
# Optional refinement keywords are added to the STOCK SEARCH and nowhere else.
# The requirement a clip is judged against - what it must show, the world it
# must be set in, what it must not be - is read from the server's own scene
# record, and `scene_vision.verify` is never given the creator's text: its
# signature has no query parameter and its verdict cache is keyed on the
# server's requirement and story context. Refinement can widen what is FOUND;
# it cannot lower what PASSES.
#
# WHY THE CANDIDATE CACHE IS IN MEMORY
# ------------------------------------
# A candidate is a server-issued, short-lived offer: "this clip, verified for
# this scene, for the next half hour". It is bounded by time and by count, and
# keyed to the user, clip and scene that asked for it. A restart empties it,
# which is safe - a commit then fails cleanly with `candidate_expired` and the
# creator searches again. It is not shared across processes, so the API must
# run as a single process while this lives here; that is true today (one
# uvicorn worker) and is a known limit, not an assumption hidden in the code.

import logging
import threading

log = logging.getLogger("scene_review")

PROPOSAL_TTL_SECONDS = 1800
# Across every user. A search replaces its own scene's previous offers, so in
# normal use this is never reached; it exists so a loop cannot grow the process.
MAX_PROPOSALS = 500
CANDIDATES_PER_SEARCH = 3
STOCK_QUERY_ATTEMPTS = 2

# Why a search found nothing, as a stable code. The creator sees one plain
# sentence either way; the code exists so an operator can tell stock that is
# genuinely missing from a search that stopped early, which call for completely
# different fixes.
NO_CANDIDATES = "no_candidates"            # nothing usable came back at all
NO_MATCH = "no_match"                      # looked, and nothing matched
BUDGET_EXHAUSTED = "budget_exhausted"      # stopped with candidates unchecked
SEARCH_UNAVAILABLE = "search_unavailable"  # every stock provider errored
VERIFICATION_FAILED = "verification_failed"  # the checker errored mid-search

_PROPOSALS: dict[str, dict] = {}
_PROPOSALS_LOCK = threading.Lock()


def replace_vision_budget() -> int:
    """Vision calls one replacement search may dispatch. Default 5, max 10.

    Enforced through `JobBudget`, the same ceiling object the render uses, so
    a cached verdict is refunded rather than counted as spend.
    """
    try:
        value = int(os.environ.get("SCENE_REPLACE_MAX_VISION_CALLS", "5").strip() or 5)
    except ValueError:
        value = 5
    return max(1, min(value, 10))


def _scene_prefix(user_id, clip_id, beat: int, shot: int) -> str:
    return f"{user_id}:{clip_id}:{int(beat)}:{int(shot)}:"


def _proposal_key(user_id, clip_id, beat: int, shot: int, candidate_id: str) -> str:
    return _scene_prefix(user_id, clip_id, beat, shot) + str(candidate_id)


def _prune_locked(now: float) -> None:
    for key in [k for k, v in _PROPOSALS.items() if v["expires_at"] <= now]:
        _PROPOSALS.pop(key, None)


def _store_proposals(user_id, clip_id, beat: int, shot: int, entries: list) -> None:
    """Replace this scene's offers with a new search's, within the global cap."""
    now = time.time()
    prefix = _scene_prefix(user_id, clip_id, beat, shot)
    with _PROPOSALS_LOCK:
        _prune_locked(now)
        # A new search supersedes the last one for the same scene. Leaving the
        # old offers live would let a creator commit a candidate from results
        # they have already replaced on screen.
        for key in [k for k in _PROPOSALS if k.startswith(prefix)]:
            _PROPOSALS.pop(key, None)
        for entry in entries:
            _PROPOSALS[prefix + entry["candidate_id"]] = entry
        overflow = len(_PROPOSALS) - MAX_PROPOSALS
        if overflow > 0:
            oldest = sorted(_PROPOSALS, key=lambda k: _PROPOSALS[k]["created_at"])
            for key in oldest[:overflow]:
                _PROPOSALS.pop(key, None)


def _lookup_proposal(user_id, clip_id, beat: int, shot: int, candidate_id: str):
    """A live offer for exactly this user, clip and scene - or None.

    Keyed on all four, so a candidate id issued for one scene cannot be
    committed to another, and one issued to one account is invisible to every
    other account even if the id itself leaked.
    """
    key = _proposal_key(user_id, clip_id, beat, shot, candidate_id)
    with _PROPOSALS_LOCK:
        _prune_locked(time.time())
        proposal = _PROPOSALS.get(key)
        return dict(proposal) if proposal else None


def reset_proposals_for_tests() -> None:
    with _PROPOSALS_LOCK:
        _PROPOSALS.clear()


def resolve_cached_asset(provider: str, query: str, asset_id: str,
                         variant: str = "full") -> str | None:
    """The cache file for one stock asset, derived rather than remembered.

    Stock cache names are `sha256(provider, query, asset_id)` plus a variant
    suffix, so a decision needs to store only those three values - never a
    filesystem path. Validated here: a regular file, inside the cache, not a
    symlink.
    """
    if not (provider and asset_id):
        return None
    cache = os.path.realpath(stock_media_cache())
    key = stock_media._asset_key(str(provider), str(query or ""), str(asset_id))
    suffix = "-preview" if variant == "preview" else ""
    try:
        names = os.listdir(cache)
    except OSError:
        return None
    for name in sorted(names):
        stem, ext = os.path.splitext(name)
        if stem != f"{key}{suffix}" or not ext:
            continue
        path = os.path.join(cache, name)
        if os.path.islink(path) or not os.path.isfile(path):
            continue
        if os.path.commonpath([os.path.realpath(path), cache]) != cache:
            continue
        return path
    return None


def _user_id(user) -> str:
    return str(getattr(user, "id", "") or "")


def propose_scene_replacements(clip, *, beat: int, shot: int, query: str = "",
                               user=None, max_candidates: int = CANDIDATES_PER_SEARCH) -> dict:
    """Search for verified replacement footage for one scene.

    Returns only candidates the scene checker VERIFIED. `no_verified_candidate`
    is a successful, safe answer - it means the current visual stays, not that
    something went wrong. Unverified footage is never offered, whatever the
    reason it could not be checked.
    """
    import job_budget

    if not is_scene_editing_enabled():
        raise ReplacementUnavailable("Scene editing is not enabled.", code="feature_disabled")

    meta = clip.meta if isinstance(clip.meta, dict) else {}
    entry = _entry_for(meta, beat, shot)
    if entry is None:
        raise ReplacementUnavailable("No such scene in this export.", code="no_such_scene")

    job_id = getattr(clip, "job_id", "") or ""
    saved = render_inputs.load(job_id) if job_id else None
    if saved is None:
        raise ReplacementUnavailable(
            "The inputs for this render were not retained, so its scenes "
            "cannot be replaced.", code="inputs_missing")

    # Refuse before downloading anything if nothing can be verified. Offering
    # footage no checker looked at is the one outcome this feature must never
    # produce, so an unavailable checker is a clean "not right now".
    if not scene_vision.enabled() or not os.environ.get("GEMINI_API_KEY", "").strip():
        raise ReplacementUnavailable(
            "Footage checking is unavailable right now, so replacements can't "
            "be offered.", code="verification_unavailable")

    span = 0.0
    for candidate in saved.get("shots") or []:
        credit = candidate.get("provenance") or {}
        if (credit.get("beat") or 0) == beat and credit.get("shot", 1) == shot:
            span = float(candidate.get("seconds") or 0.0)
            break
    if span <= 0:
        span = float(entry.get("duration") or 0.0)
    if span <= 0:
        raise ReplacementUnavailable("That scene has no duration recorded.", code="no_such_scene")

    # Authoritative requirement, from the server's scene record only.
    must_show = _requirement_from(entry)
    script = saved.get("script") if isinstance(saved.get("script"), dict) else {}
    context = str(script.get("story_context") or "")
    narration = ""
    beats = script.get("beats") if isinstance(script.get("beats"), list) else []
    if 0 <= beat - 1 < len(beats):
        narration = str(beats[beat - 1].get("narration") or "")
    if not narration and isinstance(meta.get("narration"), list):
        if 0 <= beat - 1 < len(meta["narration"]):
            narration = str(meta["narration"][beat - 1])

    wanted = " ".join(str(query or "").split())[:100]
    original = " ".join(str(entry.get("query") or "").split())[:100]
    search_queries = []
    if wanted:
        search_queries.append(wanted)
    if original and original.lower() != wanted.lower():
        search_queries.append(original)
    search_queries = search_queries[:STOCK_QUERY_ATTEMPTS]
    if not search_queries:
        raise ReplacementUnavailable("Give a search query to try.", code="no_query")

    cache_dir = stock_media_cache()
    used = {f"{item.get('provider')}:{item.get('asset_id')}"
            for item in (meta.get("attribution") or []) if item.get("asset_id")}
    for dec in decisions(meta).values():
        if dec.get("provider") and dec.get("assetId"):
            used.add(f"{dec.get('provider')}:{dec.get('assetId')}")

    raw, seen, searches, search_failures = [], set(used), 0, 0
    for q in search_queries:
        for provider, adapter in stock_media.ADAPTERS.items():
            if not stock_media.enabled(provider, True):
                continue
            searches += 1
            try:
                found = stock_media._search_cached(provider, adapter, q, cache_dir)
            except Exception as exc:                      # provider outage
                search_failures += 1
                log.info("scene replace search failed: %s %s", provider, type(exc).__name__)
                continue
            for asset in found:
                marker = f"{asset.provider}:{asset.asset_id}"
                if marker in seen or not stock_media.acceptable(asset, span):
                    continue
                seen.add(marker)
                raw.append((asset, q))

    shortlist = []
    for asset, q in raw:
        if stock_media.is_animation_or_cartoon(asset):
            continue
        contradicts, _why = stock_media.detect_semantic_contradiction(
            asset, q, must_show=must_show, narration=narration)
        if not contradicts:
            shortlist.append((asset, q))
    shortlist.sort(key=lambda item: stock_media.relevance_score(
        item[0], item[1], span, must_show=must_show, narration=narration), reverse=True)

    budget = job_budget.JobBudget(max_vision_calls=replace_vision_budget(),
                                  max_seconds=120.0)
    uid = _user_id(user)
    clip_id = str(getattr(clip, "id", ""))
    stats = {"searches": searches, "searchFailures": search_failures,
             "retrieved": len(raw), "shortlisted": len(shortlist),
             "dispatched": 0, "cached": 0, "rejected": 0, "unchecked": 0,
             "unverifiable": 0}
    offers, verified = [], []
    stopped_by_budget = checker_failed = False

    for position, (asset, q) in enumerate(shortlist):
        if len(verified) >= max_candidates:
            break
        if not budget.claim_vision_call():
            stopped_by_budget = True
            stats["unchecked"] = len(shortlist) - position
            break
        try:
            prev_path, _prev = stock_media.download_cached(asset, q, cache_dir, variant="preview")
        except Exception:
            budget.release_vision_call(cached=True)       # nothing was inspected
            continue
        started = time.monotonic()
        verdict = scene_vision.verify(prev_path, must_show, cache_dir,
                                      duration=span, context=context)
        if verdict is not None and verdict.cached:
            budget.release_vision_call(cached=True)
            stats["cached"] += 1
        else:
            budget.release_vision_call(cached=False, seconds=time.monotonic() - started)
            stats["dispatched"] += 1
        if verdict is None or not verdict.inspected:
            # Nobody looked. That is not a rejection and says nothing about
            # the footage, so it must not be reported as "nothing matched".
            # An unreadable file is this clip's problem; anything else is the
            # checker itself failing (quota, outage), and every later check
            # would fail the same way - stop instead of spending the search.
            stats["unverifiable"] += 1
            if verdict is None or verdict.detail != "no frames could be read":
                checker_failed = True
                stats["unchecked"] = len(shortlist) - position - 1
                break
            continue
        if not verdict.usable():
            stats["rejected"] += 1
            continue
        try:
            full_path, full_prov = stock_media.download_cached(asset, q, cache_dir, variant="full")
        except Exception:
            full_path, full_prov = prev_path, _prev
        candidate_id = uuid.uuid4().hex
        now = time.time()
        offers.append({
            "candidate_id": candidate_id, "user_id": uid, "clip_id": clip_id,
            "beat": int(beat), "shot": int(shot),
            "asset_id": str(asset.asset_id), "provider": str(asset.provider),
            "query": q, "duration": round(float(asset.duration or span), 2),
            "credit": {k: v for k, v in (full_prov or {}).items() if k != "vision"},
            "verification": {"state": verdict.state, "confidence": verdict.confidence},
            "created_at": now, "expires_at": now + PROPOSAL_TTL_SECONDS,
        })
        verified.append({
            "candidateId": candidate_id,
            "previewUrl": (f"/api/clips/{clip_id}/scenes/{beat}/{shot}"
                           f"/candidate/{candidate_id}/preview"),
            "duration": round(float(asset.duration or span), 2),
            "provenance": "VERIFIED_STOCK",
            "provider": str(asset.provider),
            "status": "verified",
        })

    # Always store, even empty: an empty search must still retire the scene's
    # previous offers, or an old candidate stays committable behind new results.
    _store_proposals(uid, clip_id, beat, shot, offers)

    if verified:
        reason = None
    elif search_failures and search_failures == searches:
        reason = SEARCH_UNAVAILABLE
    elif not shortlist:
        reason = NO_CANDIDATES
    elif checker_failed:
        reason = VERIFICATION_FAILED
    elif stopped_by_budget:
        reason = BUDGET_EXHAUSTED
    else:
        reason = NO_MATCH
    log.info("scene replace clip=%s scene=%s:%s verified=%d reason=%s stats=%s",
             clip_id[:8], beat, shot, len(verified), reason, stats)

    scene_id = f"{beat}:{shot}"
    if verified:
        return {"sceneId": scene_id, "status": "verified_candidates_found",
                "candidates": verified}
    return {"sceneId": scene_id, "status": "no_verified_candidate",
            "reason": reason, "candidates": []}


def get_candidate_preview_path(clip, beat: int, shot: int, candidate_id: str,
                               user=None) -> str | None:
    """The preview file for a live offer this user owns, or None.

    Resolved from the offer's own provider/query/asset id rather than a stored
    path, and validated to sit inside the stock cache.
    """
    proposal = _lookup_proposal(_user_id(user), str(getattr(clip, "id", "")),
                                beat, shot, candidate_id)
    if not proposal:
        return None
    return (resolve_cached_asset(proposal["provider"], proposal["query"],
                                 proposal["asset_id"], variant="preview")
            or resolve_cached_asset(proposal["provider"], proposal["query"],
                                    proposal["asset_id"], variant="full"))


def commit_scene_replacement(db, clip, *, beat: int, shot: int,
                             candidate_id: str, actor) -> dict:
    """Record the creator's choice for one scene. The MP4 is not touched.

    Stores what identifies the footage and why it was accepted - never a
    filesystem path, which is re-derived from provider, query and asset id
    when the video is next rendered. One current decision per scene; the full
    history lives in the audit log, not in clip.meta.
    """
    if not is_scene_editing_enabled():
        raise ReplacementUnavailable("Scene editing is not enabled.", code="feature_disabled")
    meta = clip.meta if isinstance(clip.meta, dict) else {}
    if _entry_for(meta, beat, shot) is None:
        raise ReplacementUnavailable("No such scene in this export.", code="no_such_scene")

    proposal = _lookup_proposal(_user_id(actor), str(getattr(clip, "id", "")),
                                beat, shot, candidate_id)
    if not proposal:
        raise ReplacementUnavailable("This option has expired. Search again.",
                                     code="candidate_expired")
    if (proposal.get("verification") or {}).get("state") != scene_vision.VERIFIED:
        # Unreachable by construction - only verified offers are stored - and
        # checked anyway, because this is the line that must never be crossed.
        raise ReplacementUnavailable("That option was not verified.", code="candidate_invalid")
    if not resolve_cached_asset(proposal["provider"], proposal["query"], proposal["asset_id"]) \
            and not resolve_cached_asset(proposal["provider"], proposal["query"],
                                         proposal["asset_id"], variant="preview"):
        raise ReplacementUnavailable("That footage is no longer available. Search again.",
                                     code="candidate_expired")

    from db import utcnow
    import accounts

    scene_id = f"{beat}:{shot}"
    message = REPLACEMENT_SAVED_MESSAGE
    existing = decisions(meta).get(_key(beat, shot))
    if (existing and existing.get("decision") == REPLACED
            and existing.get("assetId") == proposal["asset_id"]
            and existing.get("provider") == proposal["provider"]):
        return {"success": True, "sceneId": scene_id, "status": "replaced",
                "idempotent": True, "message": message,
                "decision": {"decision": REPLACED, "at": existing.get("at"),
                             "provider": existing.get("provider"),
                             "assetId": existing.get("assetId"), "applied": False}}

    now_iso = utcnow().isoformat()
    clip.meta = _record(meta, beat, shot, {
        "decision": REPLACED,
        "by": getattr(actor, "id", None),
        "at": now_iso,
        "sceneId": scene_id,
        "provider": proposal["provider"],
        "assetId": proposal["asset_id"],
        "query": proposal["query"],
        "verified": True,
        "verificationState": scene_vision.VERIFIED,
        "provenance": "VERIFIED_STOCK",
        "replacement": proposal["credit"],
        "applied": False,
    })
    accounts.audit(db, action="clip.scene_replaced_by_creator",
                   actor_user_id=getattr(actor, "id", None),
                   subject_user_id=getattr(clip, "user_id", None),
                   object_type="asset", object_id=getattr(clip, "id", None),
                   detail={"sceneId": scene_id, "provider": proposal["provider"],
                           "assetId": proposal["asset_id"], "query": proposal["query"],
                           "provenance": "VERIFIED_STOCK", "applied": False})
    db.commit()
    return {"success": True, "sceneId": scene_id, "status": "replaced",
            "idempotent": False, "message": message,
            "decision": {"decision": REPLACED, "at": now_iso,
                         "provider": proposal["provider"],
                         "assetId": proposal["asset_id"], "applied": False}}
