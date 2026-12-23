"""The answer key for a synthetic reel: its scores and evidence, from what was put in it.

A synthetic reel is built from parts whose labels are known (build.py):
  - text from a dataset, said or shown, with the phrases a human marked (sources.py): loaded_words, exaggeration
  - effects ffmpeg added on purpose (dramatic music, zooms, impact sounds...): emotional_cues
  - edits made on purpose (jump cuts inside a sentence...): selective_edits

Each of those is a "point" with a category, a time and a weight. Weights say how much one counts: one loaded
phrase or one zoom is 1, ominous music under the whole reel is 3. A category's score comes from its total:

    0 points -> 0 (not present)
    1        -> 1 (mild or brief)
    2 or 3   -> 2 (clear or deliberate)
    4 or more-> 3 (heavy, drives the reel)

THIS RULE DECIDES WHAT "MILD" AND "HEAVY" MEAN in the training data. Both partners should agree on it, the same
way as on rubric.py. Anything not put in a reel scores 0, which is true by construction: a plain voice over
still footage has no emotional cues.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from rubric import CATEGORY_IDS, CATEGORIES  # noqa: E402  (the same categories as the methods)

CHANNEL = {c["id"]: c["channels"][0] for c in CATEGORIES}  # loaded_words -> transcript, ...


def level(points):
    if points <= 0:
        return 0
    if points < 2:
        return 1
    if points < 4:
        return 2
    return 3


def answer(points, summary=""):
    """The answer a perfect model would give, in OUTPUT_FORMAT. points: dicts with
    category, start, end (seconds), weight (default 1), evidence (what was said, heard or shown)
    and channel (optional: the category's usual one)."""
    totals = {cid: 0.0 for cid in CATEGORY_IDS}
    for point in points:
        totals[point["category"]] += point.get("weight", 1)
    evidence = [{"category": p["category"], "start": round(p["start"], 1), "end": round(p["end"], 1),
                 "channel": p.get("channel", CHANNEL[p["category"]]), "evidence": p["evidence"]}
                for p in sorted(points, key=lambda p: (p["start"], p["end"]))]
    return {"scores": {cid: level(totals[cid]) for cid in CATEGORY_IDS}, "evidence": evidence, "summary": summary}
