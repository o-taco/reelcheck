"""Write zero-training scores in ReelCheck's shared result format, so compare.py can put this
method next to DIRECT and TEXT:

    python compare.py --human ../labels/human.csv --methods results/direct results/text results/zeroshot

Mapping (rubric.py itself is unchanged):
    selective_editing -> selective_edits      loaded_language   -> loaded_words
    emotional_framing -> emotional_cues       exaggeration      -> exaggeration
A 0-1 score becomes 0-3 with the calibrated threshold t: below t is 0, and [t, 1] is cut into
three equal bands for 1, 2 and 3. Present / absent therefore follows the calibration exactly;
the 1-3 levels are a rough guess, so compare F1 more than kappa for this method.

The definitions differ a little: the handoff's emotional_framing needs a target, the rubric's
emotional_cues does not. Calibrate on clips that are NOT in the final comparison.
"""
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend"))

import models  # noqa: E402
from rubric import CATEGORY_IDS, validate_result  # noqa: E402  (backend/rubric.py, pure Python)

TO_RUBRIC = {"selective_editing": "selective_edits", "loaded_language": "loaded_words",
             "emotional_framing": "emotional_cues", "exaggeration": "exaggeration"}
assert sorted(TO_RUBRIC.values()) == sorted(CATEGORY_IDS), "rubric.py categories changed: update TO_RUBRIC"


def level(p, t):
    """0-1 score -> rubric level 0-3, given the present/absent threshold t."""
    if p != p or p < t:          # NaN or below threshold
        return 0
    return min(3, 1 + int(3 * (p - t) / max(1e-9, 1 - t)))


def config_id(cfg, use_meme, separation):
    """Changes when a model, the recipe, a threshold or a setting changes, like the other methods."""
    key = json.dumps([models.WHISPER, models.EMOTION, models.CLAP, models.PROPAGANDA, models.MEME_PERSUASION,
                      models.NLI, models.DEMUCS, cfg["recipe"], cfg["thresholds"], use_meme, separation],
                     sort_keys=True)
    return hashlib.sha256(key.encode()).hexdigest()[:12]


def evidence_items(technique, ev, duration):
    """Evidence entries in the rubric's format for one technique."""
    cat = TO_RUBRIC[technique]
    if technique in ("loaded_language", "exaggeration"):
        if not ev:
            return []
        channel = "transcript" if ev["source"] == "speech" else "visual"
        return [{"category": cat, "start": ev["t"], "end": min(duration, ev["t"] + 3), "channel": channel,
                 "evidence": f'"{ev["text"][:120]}"'}]
    if technique == "emotional_framing":
        return [{"category": cat, "start": m["start"], "end": m["end"], "channel": m["channel"],
                 "evidence": m["what"]} for m in ev["moments"][:2]]
    cuts = ev["cut_times_mid_speech"]
    if cuts:
        return [{"category": cat, "start": c, "end": c, "channel": "visual", "evidence": "hard cut in the middle of speech"}
                for c in cuts[:3]]
    what = []
    if ev["starts_mid_speech"]:
        what.append("starts mid-speech")
    if ev["ends_mid_speech"]:
        what.append("ends mid-speech")
    if ev["cuts_per_s"] > 0.5:
        what.append(f'{ev["cuts"]} cuts ({ev["cuts_per_s"]}/s)')
    return [{"category": cat, "start": 0, "end": duration, "channel": "visual", "evidence": ", ".join(what)}] if what else []


def to_result(row, rec, scores, cfg, cid, seconds):
    """One reel's result dict, cleaned by rubric.validate_result like the other methods."""
    duration = float(min(rec["video"]["duration"] or 0, 10_000))
    levels = {TO_RUBRIC[l]: level(scores[l], cfg["thresholds"][l]) for l in TO_RUBRIC}
    evidence = []
    for l in TO_RUBRIC:
        if levels[TO_RUBRIC[l]] >= 1:
            evidence += evidence_items(l, row["evidence"][l], duration)
    found = [c.replace("_", " ") for c, v in levels.items() if v]
    summary = ("Pretrained-model scores (no LLM): " + ", ".join(found) + " detected." if found
               else "Pretrained-model scores (no LLM): no technique above threshold.")
    result = validate_result({"scores": levels, "evidence": evidence, "summary": summary}, duration)
    return {"reel": rec["clip_id"], "method": "zeroshot", **result, "model": "pretrained models, no LLM",
            "config_id": cid, "duration": round(duration, 2), "seconds": round(seconds, 2), "run": 1,
            "scores_0_1": {TO_RUBRIC[l]: round(scores[l], 4) for l in TO_RUBRIC},
            "note": "scored only the first 30 s" if duration > 30 else ""}


def write(folder, result):
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{result['reel']}.run1.json")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    os.replace(path + ".tmp", path)
