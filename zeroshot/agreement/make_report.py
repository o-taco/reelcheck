"""Method-vs-method agreement (no human labels): writes scores.csv and README.md here.

    python make_report.py <results folder with one subfolder per method>

Each subfolder holds result JSONs in compare.py's format (<reel>.run1.json).
"""
import csv
import glob
import itertools
import json
import os
import sys
from pathlib import Path

CATS = ["selective_edits", "loaded_words", "emotional_cues", "exaggeration"]
ORDER = ["zeroshot", "local", "direct", "direct_36", "grounded", "text"]
HERE = Path(__file__).resolve().parent


def load(root):
    out = {}
    for m in ORDER:
        files = glob.glob(f"{root}/{m}/*.json")
        if files:
            out[m] = {}
            for p in files:
                r = json.load(open(p))
                out[m][os.path.basename(p).split(".")[0]] = r
    return out


def qwk(a, b, k=4):
    """Quadratic weighted kappa: 1 = same scores, 0 = chance."""
    n = len(a)
    o = [[0] * k for _ in range(k)]
    for x, y in zip(a, b):
        o[x][y] += 1
    ha = [sum(o[i]) for i in range(k)]
    hb = [sum(o[i][j] for i in range(k)) for j in range(k)]
    num = sum((i - j) ** 2 * o[i][j] for i in range(k) for j in range(k))
    den = sum((i - j) ** 2 * ha[i] * hb[j] / n for i in range(k) for j in range(k))
    return 1 - num / den if den else float("nan")


def main(root):
    res = load(root)
    reels = sorted(set().union(*[set(v) for v in res.values()]))
    with open(HERE / "scores.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["reel", "method", "model", *CATS])
        for r in reels:
            for m, v in res.items():
                if r in v:
                    w.writerow([r, m, v[r].get("model", ""), *[v[r]["scores"][c] for c in CATS]])
    lines = ["# Method agreement on reels clip_050-clip_067 (no human labels)", "",
             "Scores 0-3 per category, one run each, first 30 s for zero-shot. Written by `make_report.py`;",
             "per-reel scores are in `scores.csv`. clip_051 is not in English, a known limit of the local methods.", "",
             "## Reels scored", ""]
    for m, v in res.items():
        model = sorted({x.get("model", "") for x in v.values()})
        lines.append(f"- **{m}**: {len(v)} reels ({', '.join(model)})")
    lines += ["", "## Mean level per category", "", "| method | " + " | ".join(CATS) + " |",
              "|---|" + "---|" * len(CATS)]
    for m, v in res.items():
        lines.append(f"| {m} | " + " | ".join(f"{sum(x['scores'][c] for x in v.values()) / len(v):.2f}" for c in CATS) + " |")
    lines += ["", "## Pairwise agreement (reels both methods scored)", "",
              "Cells: exact match / within 1 / weighted kappa. Pairs with fewer than 5 shared reels are left out.", "",
              "| pair | n | " + " | ".join(CATS) + " |", "|---|---|" + "---|" * len(CATS)]
    for a, b in itertools.combinations(res, 2):
        shared = sorted(set(res[a]) & set(res[b]))
        if len(shared) < 5:
            continue
        cells = []
        for c in CATS:
            x = [res[a][r]["scores"][c] for r in shared]
            y = [res[b][r]["scores"][c] for r in shared]
            ex = sum(i == j for i, j in zip(x, y)) / len(x)
            w1 = sum(abs(i - j) <= 1 for i, j in zip(x, y)) / len(x)
            cells.append(f"{ex:.2f} / {w1:.2f} / {qwk(x, y):.2f}")
        lines.append(f"| {a} vs {b} | {len(shared)} | " + " | ".join(cells) + " |")
    (HERE / "README.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main(sys.argv[1])
