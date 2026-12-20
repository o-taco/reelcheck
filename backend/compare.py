"""Compare scores: methods vs human labels, two annotators, or repeated runs.

    python compare.py --human ../labels/human.csv --methods results/direct results/text
    python compare.py --agreement ../labels/a.csv ../labels/b.csv
    python compare.py --consistency results/direct
"""
import argparse
import csv
import json
import math
import sys
from itertools import combinations
from pathlib import Path

from rubric import CATEGORY_IDS, score_vector
from video import MIME_TYPES

TARGET_KAPPA = 0.6
NAN = float("nan")


def quadratic_kappa(a, b):
    """Cohen's kappa with quadratic weights: 1 - observed / expected disagreement.

    1 = perfect, 0 = no better than chance. NaN when it is undefined: no data, or
    both raters gave every reel the same single score.
    """
    if len(a) != len(b):
        raise ValueError("Both raters need the same number of scores")
    if not a:
        return NAN
    observed = sum((x - y) ** 2 for x, y in zip(a, b)) / len(a)
    expected = sum((x - y) ** 2 for x in a for y in b) / len(a) ** 2
    return 1 - observed / expected if expected else NAN


def f1_present(truth, predicted):
    """F1 for "present" (score >= 1). NaN if neither side ever says present."""
    hits = sum(t >= 1 and p >= 1 for t, p in zip(truth, predicted))
    total = sum(t >= 1 for t in truth) + sum(p >= 1 for p in predicted)
    return 2 * hits / total if total else NAN


def mean_abs_error(a, b):
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a) if a else NAN


def mean(values):
    """Average, ignoring NaN."""
    values = [v for v in values if not math.isnan(v)]
    return sum(values) / len(values) if values else NAN


def reel_key(name):
    """Match "Reel01.mp4" in a spreadsheet to "reel01" in a results folder."""
    name = name.strip().lower()
    for suffix in MIME_TYPES:
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def load_csv(path):
    """{reel: [scores]}. Reels with no scores are skipped, half-filled rows are errors."""
    labels, unlabeled = {}, 0
    with open(path, newline="", encoding="utf-8-sig") as handle:  # -sig: Excel adds a BOM
        reader = csv.DictReader(handle)
        missing = {"reel", *CATEGORY_IDS} - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path}: missing columns: {', '.join(sorted(missing))}")
        for row in reader:
            reel = reel_key(row["reel"] or "")
            cells = [(row[c] or "").strip() for c in CATEGORY_IDS]
            if not any(cells):
                unlabeled += bool(reel)
                continue
            where = f"{path} line {reader.line_num}"
            if not reel:
                raise ValueError(f"{where}: no reel name")
            if any(cell not in ("0", "1", "2", "3") for cell in cells):
                raise ValueError(f"{where}: every score must be 0, 1, 2 or 3")
            if reel in labels:
                raise ValueError(f"{where}: {reel} is listed twice")
            labels[reel] = [int(cell) for cell in cells]
    if unlabeled:
        print(f"Note: {path} has {unlabeled} unlabeled reel(s), skipped")
    return labels


def load_runs(folder):
    """{run number: {reel: [scores]}} from a results folder."""
    folder = Path(folder)
    if not folder.is_dir():
        raise ValueError(f"{folder} is not a folder")
    runs, configs = {}, set()
    for path in sorted(folder.glob("*.json")):
        try:
            result = json.loads(path.read_text(encoding="utf-8"))
            if not result.get("valid", True):
                raise ValueError("not a valid result")
            reel, run, vector = reel_key(result["reel"]), int(result.get("run", 1)), score_vector(result)
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            print(f"Note: skipped {path} ({error!r})")
            continue
        runs.setdefault(run, {})[reel] = vector
        configs.add(result.get("config_id"))
    if not runs:
        raise ValueError(f"No results in {folder}")
    if len(configs) > 1:
        print(f"WARNING: {folder} mixes {len(configs)} configs (model, fps or prompt changed). "
              "Re-run the method so every reel uses the same one.")
    return dict(sorted(runs.items()))


def compare(a, b):
    """(reels in common, metrics per category). `a` is the reference side."""
    reels = sorted(a.keys() & b.keys())
    rows = {}
    for i, category in enumerate(CATEGORY_IDS):
        x, y = [a[r][i] for r in reels], [b[r][i] for r in reels]
        rows[category] = {
            "kappa": quadratic_kappa(x, y), "f1": f1_present(x, y), "mae": mean_abs_error(x, y)}
    rows["mean"] = {m: mean([rows[c][m] for c in CATEGORY_IDS]) for m in ("kappa", "f1", "mae")}
    return len(reels), rows


def fmt(value):
    return "n/a" if math.isnan(value) else f"{value:.2f}"


def report(title, a, b):
    n, rows = compare(a, b)
    print(f"\n{title}  ({n} reels)")
    if len(a) != n or len(b) != n:
        print(f"  Note: only reels on both sides count ({len(a)} on one, {len(b)} on the other)")
    if not n:
        print("  No reels in common. Check that the reel names match.")
        return
    print(f"  {'category':<18}{'kappa':>7}{'F1':>7}{'MAE':>7}")
    for name, row in rows.items():
        flag = ""
        if name != "mean" and not math.isnan(row["kappa"]):
            flag = "  ok" if row["kappa"] >= TARGET_KAPPA else f"  below {TARGET_KAPPA}"
        print(f"  {name:<18}{fmt(row['kappa']):>7}{fmt(row['f1']):>7}{fmt(row['mae']):>7}{flag}")
    if any(math.isnan(rows[c]["kappa"]) for c in CATEGORY_IDS):
        print("  kappa n/a = both sides gave every reel the same score, so it is undefined")


def report_consistency(folder):
    runs = load_runs(folder)
    vectors = {}
    for scores in runs.values():
        for reel, vector in scores.items():
            vectors.setdefault(reel, []).append(vector)
    repeated = [v for v in vectors.values() if len(v) >= 2]
    if not repeated:
        raise ValueError("No reel has 2 or more runs. Use direct_mllm.py with --runs 3")
    pairs = [compare(a, b)[1] for a, b in combinations(runs.values(), 2)]
    print(f"\nConsistency of {folder}  ({len(repeated)} reels, {len(runs)} runs)")
    print(f"  {'category':<18}{'identical':>10}{'avg spread':>12}{'kappa':>7}")
    for i, category in enumerate(CATEGORY_IDS):
        spreads = [max(v[i] for v in vs) - min(v[i] for v in vs) for vs in repeated]
        identical = sum(s == 0 for s in spreads) / len(spreads)
        kappa = mean([rows[category]["kappa"] for rows in pairs])
        print(f"  {category:<18}{identical:>10.0%}{mean(spreads):>12.2f}{fmt(kappa):>7}")
    print("  identical = reels where every run gave the same score")
    print("  avg spread = highest minus lowest score, averaged over reels")
    print("  kappa = averaged over every pair of runs")


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Compare ReelCheck scores.")
    parser.add_argument("--human", help="CSV of human labels")
    parser.add_argument("--methods", nargs="+", metavar="FOLDER", help="one results folder per method")
    parser.add_argument("--agreement", nargs=2, metavar=("A.csv", "B.csv"), help="compare two annotators")
    parser.add_argument("--consistency", metavar="FOLDER", help="compare repeated runs of one method")
    args = parser.parse_args(argv)
    if bool(args.human) != bool(args.methods):
        parser.error("--human and --methods go together")
    if not (args.human or args.agreement or args.consistency):
        parser.error("pick --human with --methods, --agreement, or --consistency")
    try:
        if args.agreement:
            a, b = args.agreement
            report(f"{Path(a).stem} vs {Path(b).stem}", load_csv(a), load_csv(b))
        if args.human:
            human = load_csv(args.human)
            methods = []
            for folder in args.methods:
                runs = load_runs(folder)
                first = min(runs)
                if len(runs) > 1:
                    print(f"Note: {folder} has {len(runs)} runs, using run {first}")
                methods.append((Path(folder).name, runs[first]))
            for name, scores in methods:
                report(f"{name} vs human", human, scores)
            for (name_a, a), (name_b, b) in combinations(methods, 2):
                report(f"{name_a} vs {name_b} (head to head)", a, b)
        if args.consistency:
            report_consistency(args.consistency)
    except (ValueError, OSError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
