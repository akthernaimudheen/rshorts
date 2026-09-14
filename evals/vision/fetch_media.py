"""Rebuild the evaluation frames for evals/vision/dataset.json.

Frames are not committed (about 14 MB). This re-runs each candidate's recorded
search, downloads the exact provider asset by id, and extracts frames exactly
as scene_vision does. Stock libraries change: a candidate that can no longer be
found is reported, never silently replaced by a different clip.

    python evals/vision/fetch_media.py --out /path/to/frames
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    from dotenv import load_dotenv
    load_dotenv(os.path.join(ROOT, ".env"))
    import scene_vision
    import stock_media

    data = json.load(open(os.path.join(HERE, "dataset.json")))
    cache = os.path.join(args.out, "_cache")
    os.makedirs(cache, exist_ok=True)
    index_path = os.path.join(args.out, "index.json")
    index = json.load(open(index_path)) if os.path.exists(index_path) else {}
    missing = []
    for cand in data["candidates"]:
        cid = cand["candidate_id"]
        if cid in index and all(os.path.exists(os.path.join(args.out, f["file"])) for f in index[cid]):
            continue
        adapter = stock_media.ADAPTERS.get(cand["provider"])
        asset = None
        if adapter is not None:
            try:
                for a in stock_media._search_cached(cand["provider"], adapter, cand["search_query"], cache):
                    if str(a.asset_id) == cand["asset_id"]:
                        asset = a
                        break
            except Exception as exc:                          # noqa: BLE001
                print("search failed", cid, type(exc).__name__)
        if asset is None:
            missing.append(cid)
            continue
        path, _ = stock_media.download_cached(asset, cand["search_query"], cache, variant="preview")
        duration = scene_vision._probe_duration(path) or float(asset.duration or 0)
        frames = scene_vision.extract_frames(path, scene_vision.sample_times(duration, 6))
        entries = []
        for i, (t, blob) in enumerate(frames):
            name = f"{cid}--f{i}.jpg"
            with open(os.path.join(args.out, name), "wb") as handle:
                handle.write(blob)
            entries.append({"file": name, "t": t})
        index[cid] = entries
    json.dump(index, open(index_path, "w"))
    print(f"indexed {len(index)}; missing {len(missing)}: {missing}")


if __name__ == "__main__":
    main()
