"""Entry point: classify(folder) -> scores.csv. No training, no paid APIs.

    python classify.py clips/ --out out/            # default recipe, threshold 0.5
    python classify.py clips/ --out out/ --calibration out/calibration.json   # from evaluate.py

Writes to --out:
  scores.csv      clip_id, 4 scores, 4 predicted labels, escalated
  components.csv  every component score (what evaluate.py chooses from)
  evidence.jsonl  per clip: the text unit or features behind each score, and the timeline
With --results DIR, also one <clip_id>.run1.json per clip in ReelCheck's shared format (for compare.py).
"""
import argparse
import json
import os
import time

import numpy as np
import pandas as pd

import score
import transcribe
from score import COMPONENTS, LABELS

DEFAULT = {"recipe": {l: COMPONENTS[l] for l in LABELS}, "thresholds": {l: 0.5 for l in LABELS},
           "escalate_margin": 0.1}


def combine(components, recipe):
    """Final score per technique: mean of the recipe's components (NaN components are skipped)."""
    return {l: float(np.nanmean([components[c] for c in recipe[l]])) for l in LABELS}


def transcribe_all(paths, cache, separation, workers):
    """Transcribe clips, in several processes if asked. Each process loads the models once."""
    if workers <= 1 or len(paths) <= 1:
        return [transcribe.transcribe(p, cache, separation) for p in paths]
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor
    os.environ["ZS_THREADS"] = str(max(1, (os.cpu_count() or 4) // workers))   # read by models.py
    # spawn: fresh processes that import models.py again and read ZS_THREADS
    with ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn")) as pool:
        return list(pool.map(transcribe.transcribe, paths, [cache] * len(paths), [separation] * len(paths)))


def classify(folder, out="out", cache=None, calibration=None, use_meme=True, separation="auto", workers=1,
             results=None):
    """results: also write ReelCheck result JSONs there (one per reel) for compare.py."""
    cfg = dict(DEFAULT)
    if calibration:
        cfg.update(json.load(open(calibration)))
    elif results:
        print("WARNING: no --calibration, so every threshold is 0.5. Calibrate with evaluate.py on "
              "clips that are not in the final comparison.")
    cache = cache or os.path.join(out, "cache")
    os.makedirs(out, exist_ok=True)
    paths = transcribe.list_clips(folder)
    t0 = time.time()
    recs = transcribe_all(paths, cache, separation, workers)
    t1 = time.time()
    rows = score.score_records(recs, use_meme=use_meme)
    t2 = time.time()

    out_rows, comp_rows = [], []
    with open(os.path.join(out, "evidence.jsonl"), "w") as ev:
        for rec, r in zip(recs, rows):
            s = combine(r["components"], cfg["recipe"])
            pred = {f"{l}_pred": int(s[l] >= cfg["thresholds"][l]) for l in LABELS}
            near = [l for l in LABELS if abs(s[l] - cfg["thresholds"][l]) < cfg["escalate_margin"]]
            row = {"clip_id": r["clip_id"], **{l: round(s[l], 4) for l in LABELS}, **pred,
                   "uncertain": ";".join(near), "escalated": 0}   # MLLM escalation parked in later/
            out_rows.append(row)
            comp_rows.append({"clip_id": r["clip_id"], "has_speech": int(r["has_speech"]),
                              **{k: round(v, 4) for k, v in r["components"].items()}})
            if results:
                import reelcheck_results as rr
                cid = rr.config_id(cfg, use_meme, separation)
                rr.write(results, rr.to_result(r, rec, s, cfg, cid, sum(rec["timings_s"].values())))
            ev.write(json.dumps({"clip_id": r["clip_id"], "scores": s, "evidence": r["evidence"],
                                 "timeline": rec["timeline"], "timings_s": rec["timings_s"]}) + "\n")
    df = pd.DataFrame(out_rows)
    df.to_csv(os.path.join(out, "scores.csv"), index=False)
    pd.DataFrame(comp_rows).to_csv(os.path.join(out, "components.csv"), index=False)
    print(f"{len(paths)} clips: transcribe {t1 - t0:.0f}s (cached ones are free), score {t2 - t1:.0f}s, "
          f"escalated {int(df.escalated.sum()) if len(df) else 0}")
    return df


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--out", default="out")
    ap.add_argument("--cache")
    ap.add_argument("--calibration")
    ap.add_argument("--no-meme", action="store_true", help="skip the GPL-3.0 meme model")
    ap.add_argument("--separation", choices=["auto", "always", "never"], default="auto",
                    help="voice/music split: auto = only when music is heard (default)")
    ap.add_argument("--workers", type=int, default=1, help="clips transcribed in parallel")
    ap.add_argument("--results", help="also write ReelCheck result JSONs here, e.g. ../backend/results/zeroshot")
    a = ap.parse_args()
    print(classify(a.folder, a.out, a.cache, a.calibration, not a.no_meme, a.separation, a.workers, a.results)
          .to_string(index=False))
