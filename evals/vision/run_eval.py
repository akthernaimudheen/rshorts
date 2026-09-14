"""Evaluate the scene verifier against the labelled set in evals/vision/dataset.json.

Runs the SAME prompt call and server-side judge the renderer uses, on the frames
the renderer would extract, and reports how often a visually wrong clip would
have been marked renderable. Checker/quota failures are counted separately:
they are not classification errors.

    python evals/vision/run_eval.py --frames /path/to/frames --out result.json \
        [--model gemini-3.1-flash-lite] [--key-file /secure/key] [--sleep 4.5]

The frames directory holds <candidate_id>--f<i>.jpg plus index.json, built by
evals/vision/fetch_media.py. Nothing here prints credentials.
"""
import argparse
import json
import os
import random
import sys
import time
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)


def load_frames(frames_dir, index, cid):
    return [(float(f["t"]), open(os.path.join(frames_dir, f["file"]), "rb").read())
            for f in index.get(cid, [])]


def media_family(media_type):
    import scene_vision
    return scene_vision.media_family(media_type) if hasattr(scene_vision, "media_family") else None


def judge_once(frames, must_show, context, api_key):
    """One inspection, bypassing only the file cache. Returns (verdict, raw)."""
    import scene_vision
    if hasattr(scene_vision, "inspect_frames"):
        return scene_vision.inspect_frames(frames, must_show, context, api_key, return_raw=True)
    raw = scene_vision._ask(frames, must_show.describe(), context, api_key)
    return scene_vision._judge(raw, frames), raw


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default="")
    ap.add_argument("--key-file", default="")
    ap.add_argument("--sleep", type=float, default=4.5)
    ap.add_argument("--only", default="", help="comma-separated candidate ids")
    args = ap.parse_args()

    from dotenv import load_dotenv
    load_dotenv(os.path.join(ROOT, ".env"))
    if args.model:
        os.environ["SCENE_VISION_MODEL"] = args.model
    api_key = (open(args.key_file).read().strip() if args.key_file
               else os.environ.get("GEMINI_API_KEY", "").strip())
    import scene_vision

    data = json.load(open(os.path.join(HERE, "dataset.json")))
    index = json.load(open(os.path.join(args.frames, "index.json")))
    only = set(filter(None, args.only.split(",")))
    rows = []
    for cand in data["candidates"]:
        if only and cand["candidate_id"] not in only:
            continue
        spec = data["scenes"][cand["scene_id"]]
        ms = dict(spec["must_show"]); ms["forbidden"] = tuple(ms.get("forbidden") or ())
        must_show = scene_vision.MustShow(**ms)
        frames = load_frames(args.frames, index, cand["candidate_id"])
        row = {"candidate_id": cand["candidate_id"], "scene_id": cand["scene_id"],
               "expected_usable": cand["expected_usable"], "category": cand["category"],
               "expected_media_family": cand["expected_media_family"],
               "expected_failure": cand["expected_failure"]}
        if not frames:
            row.update(outcome="no_frames"); rows.append(row); continue
        verdict, raw, err = None, None, None
        for attempt in range(5):
            try:
                verdict, raw = judge_once(frames, must_show, spec["context"], api_key)
                break
            except Exception as exc:                          # noqa: BLE001
                err = f"{type(exc).__name__}: {str(exc)[:160]}"
                if any(code in err for code in ("429", "500", "503", "RESOURCE_EXHAUSTED", "UNAVAILABLE")):
                    time.sleep(min(60, (2 ** attempt) * 2) + random.random())
                    continue
                break
        if verdict is None:
            row.update(outcome="quota_failure" if err and ("429" in err or "RESOURCE_EXHAUSTED" in err)
                       else "checker_failure", error=err)
        else:
            usable = verdict.usable()
            row.update(outcome="judged", predicted_usable=usable, state=verdict.state,
                       reason=verdict.reason, confidence=verdict.confidence, detail=verdict.detail,
                       media_type=getattr(verdict, "media_type", None),
                       predicted_media_family=media_family(getattr(verdict, "media_type", None)),
                       raw=raw)
        rows.append(row)
        print(f"{row['candidate_id'][:48]:48s} exp={cand['expected_usable']!s:5s} "
              f"got={row.get('predicted_usable')!s:5s} {row.get('reason') or row['outcome']}", flush=True)
        time.sleep(args.sleep)

    judged = [r for r in rows if r["outcome"] == "judged"]
    tp = sum(r["expected_usable"] and r["predicted_usable"] for r in judged)
    tn = sum((not r["expected_usable"]) and (not r["predicted_usable"]) for r in judged)
    fp = sum((not r["expected_usable"]) and r["predicted_usable"] for r in judged)
    fn = sum(r["expected_usable"] and (not r["predicted_usable"]) for r in judged)
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = (2 * precision * recall / (precision + recall)) if precision and recall else None
    fpr = fp / (fp + tn) if fp + tn else None
    media_scored = [r for r in judged if r.get("predicted_media_family")]
    media_acc = (sum(r["predicted_media_family"] == r["expected_media_family"] for r in media_scored)
                 / len(media_scored)) if media_scored else None
    summary = {
        "model": scene_vision.model_name(), "prompt_version": scene_vision.PROMPT_VERSION,
        "candidates": len(rows), "judged": len(judged),
        "confusion": {"tp": tp, "tn": tn, "fp": fp, "fn": fn},
        "precision": precision, "recall": recall, "f1": f1, "false_positive_rate": fpr,
        "media_family_accuracy": media_acc, "media_family_scored": len(media_scored),
        "false_positives": [{"candidate_id": r["candidate_id"], "category": r["category"],
                             "detail": r.get("detail")} for r in judged if (not r["expected_usable"]) and r["predicted_usable"]],
        "false_negatives": [{"candidate_id": r["candidate_id"], "reason": r.get("reason"),
                             "detail": r.get("detail")} for r in judged if r["expected_usable"] and not r["predicted_usable"]],
        "fp_by_category": dict(Counter(r["category"] for r in judged if (not r["expected_usable"]) and r["predicted_usable"])),
        "rejection_reasons": dict(Counter(r["reason"] for r in judged if not r["predicted_usable"])),
        "checker_failures": sum(r["outcome"] == "checker_failure" for r in rows),
        "quota_failures": sum(r["outcome"] == "quota_failure" for r in rows),
        "no_frames": sum(r["outcome"] == "no_frames" for r in rows),
    }
    json.dump({"summary": summary, "rows": rows}, open(args.out, "w"), indent=1)
    print(json.dumps({k: v for k, v in summary.items() if k not in ("false_positives", "false_negatives")}, indent=1))
    print("false positives:", [(f["candidate_id"], f["category"]) for f in summary["false_positives"]])
    print("false negatives:", [(f["candidate_id"], f["reason"]) for f in summary["false_negatives"]])


if __name__ == "__main__":
    main()
