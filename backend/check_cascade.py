"""Experiment: where should --cascade's SURE be?

For each possible SURE, reels whose quick look was at least that sure of every score keep the quick
scores, and the rest get the full run. This prints how many reels stop early, how often their quick
scores match the full run, and the average time. It compares against the full run, not human labels:
it measures how much the shortcut changes the answer, not whether the answer is right.

    python local_mllm.py ../reels --out results/local_quick --quick
    python local_mllm.py ../reels --out results/local
    python check_cascade.py results/local_quick results/local
"""
import argparse
import json
import sys
from pathlib import Path

from rubric import score_vector

LEVELS = (0.5, 0.6, 0.7, 0.8, 0.9, 0.95)


def load(folder):
    results = {}
    for path in Path(folder).glob("*.run1.json"):
        result = json.loads(path.read_text(encoding="utf-8"))
        results[result["reel"].lower()] = result
    return results


def report(quick, full):
    reels = sorted(set(quick) & set(full))
    if not reels:
        raise ValueError("No reel is in both folders.")
    print(f"{len(reels)} reels. Full run alone: {sum(full[r]['seconds'] for r in reels) / len(reels):.1f} s on average\n")
    print("  SURE  stop early  quick = full (all 4)  scores off  avg time")
    for level in LEVELS:
        early = [r for r in reels if len(quick[r]["confidence"]) == 4
                 and min(quick[r]["confidence"].values()) >= level]
        same = sum(score_vector(quick[r]) == score_vector(full[r]) for r in early)
        off = sum(a != b for r in early for a, b in zip(score_vector(quick[r]), score_vector(full[r])))
        seconds = sum(quick[r]["seconds"] + (0 if r in early else full[r]["seconds"]) for r in reels)
        print(f"  {level:4}  {len(early):3} of {len(reels)}   {same:3} of {len(early):<3}             "
              f"{off:3} of {4 * len(early):<3}  {seconds / len(reels):5.1f} s")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Choose the cascade's SURE.")
    parser.add_argument("quick", help="results of local_mllm.py --quick")
    parser.add_argument("full", help="results of the full local run, same reels")
    args = parser.parse_args(argv)
    try:
        report(load(args.quick), load(args.full))
    except ValueError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
