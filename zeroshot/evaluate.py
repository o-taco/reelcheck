"""Compare classify.py's components with human labels. Nothing is fit on the half that is reported.

    python evaluate.py --labels labels_dir/ --components out/components.csv --out out/

1. Labels: every labels_<annotator>.csv in --labels (only labels_final.csv if it exists).
   Annotators are averaged; a clip is positive when at least half of them marked it.
2. Split clips into halves A and B (seeded, stratified by clip_type).
3. On A only: for each technique pick the recipe (one component, or the mean of several) and the
   threshold with the best F1. Report precision / recall / F1 on B. Then swap halves and report
   again: two honest estimates instead of one.
4. Break the B results down by clip_type and by dataset (if the labels have a dataset column).
5. Escalation: share of clips whose score is within --margin of its threshold.
Writes results.md and calibration.json (recipe and thresholds chosen on half A).
"""
import argparse
import glob
import itertools
import json
import os

import numpy as np
import pandas as pd

from score import COMPONENTS, LABELS

SEED = 42


def read_labels(folder):
    paths = sorted(glob.glob(os.path.join(folder, "labels_*.csv")))
    final = [p for p in paths if p.endswith("labels_final.csv")]
    paths = final or paths
    if not paths:
        raise SystemExit(f"no labels_*.csv in {folder}")
    rows = pd.concat([pd.read_csv(p) for p in paths], ignore_index=True)
    agg = {l: "mean" for l in LABELS}
    for col in ("clip_type", "dataset"):
        if col in rows:
            agg[col] = lambda s: s.mode().iat[0] if s.notna().any() else None
    df = rows.groupby("clip_id").agg(agg).reset_index()
    for l in LABELS:
        df[l] = (df[l] >= 0.5).astype(int)
    return df, sorted(rows.annotator.unique()) if "annotator" in rows else []


def halves(df):
    rng = np.random.default_rng(SEED)
    a = []
    groups = df.groupby("clip_type").groups.values() if "clip_type" in df else [df.index]
    for idx in groups:
        idx = list(idx)
        rng.shuffle(idx)
        a += idx[: (len(idx) + rng.integers(0, 2)) // 2]
    mask = df.index.isin(a)
    return df[mask], df[~mask]


def prf(y, pred):
    tp = int(((y == 1) & (pred == 1)).sum())
    fp = int(((y == 0) & (pred == 1)).sum())
    fn = int(((y == 1) & (pred == 0)).sum())
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return p, r, (2 * p * r / (p + r) if p + r else 0.0)


def auc(y, s):
    pos, neg = s[y == 1], s[y == 0]
    if not len(pos) or not len(neg):
        return np.nan
    return float(np.mean([(p > n) + 0.5 * (p == n) for p in pos for n in neg]))


def recipes(available):
    """Every single component and every mean of 2+ components."""
    out = []
    for k in range(1, len(available) + 1):
        out += [list(c) for c in itertools.combinations(available, k)]
    return out


def score_with(df, recipe):
    return df[recipe].mean(axis=1, skipna=True).to_numpy()


def best_threshold(y, s):
    """Threshold with the best F1 on this half. Candidates sit halfway between neighbouring scores,
    so the cut is not glued to one clip's score; among equally good ones take the middle one."""
    u = np.unique(np.round(s, 4))
    cands = np.concatenate([[u[0] - 1e-3], (u[:-1] + u[1:]) / 2, [u[-1] + 1e-3]])
    f1 = np.array([prf(y, (s >= t).astype(int))[2] for t in cands])
    tied = cands[f1 == f1.max()]
    return float(tied[len(tied) // 2])


def fit(train, label):
    available = [c for c in COMPONENTS[label] if c in train and train[c].notna().any()]
    y = train[label].to_numpy()
    best = None
    for rec in recipes(available):
        s = score_with(train, rec)
        t = best_threshold(y, s)
        f = prf(y, (s >= t).astype(int))[2]
        a = auc(y, s)
        key = (f, 0 if np.isnan(a) else a, -len(rec))
        if best is None or key > best[0]:
            best = (key, rec, t)
    return best[1], best[2]


def report(train, test, name):
    rows, cfg = {}, {"recipe": {}, "thresholds": {}}
    for l in LABELS:
        rec, t = fit(train, l)
        s = score_with(test, rec)
        y = test[l].to_numpy()
        p, r, f = prf(y, (s >= t).astype(int))
        rows[l] = {"recipe": "+".join(rec), "threshold": round(t, 3), "positives": int(y.sum()), "n": len(y),
                   "precision": p, "recall": r, "F1": f, "AUC": auc(y, s)}
        cfg["recipe"][l], cfg["thresholds"][l] = rec, t
    res = pd.DataFrame(rows).T
    res.loc["macro"] = {"F1": res.F1.mean(), "precision": res.precision.mean(), "recall": res.recall.mean(),
                        "AUC": pd.to_numeric(res.AUC).mean(), "n": len(test)}
    res.index.name = name
    return res, cfg


def breakdown(test, cfg, col):
    out = {}
    for g, part in test.groupby(col):
        f1s = []
        for l in LABELS:
            s = score_with(part, cfg["recipe"][l])
            f1s.append(prf(part[l].to_numpy(), (s >= cfg["thresholds"][l]).astype(int))[2])
        out[g] = {"n": len(part), **{l: round(f, 3) for l, f in zip(LABELS, f1s)}, "macro_F1": round(np.mean(f1s), 3)}
    return pd.DataFrame(out).T


def escalation_share(df, cfg, margin):
    near = np.zeros(len(df), bool)
    for l in LABELS:
        near |= np.abs(score_with(df, cfg["recipe"][l]) - cfg["thresholds"][l]) < margin
    return float(near.mean())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--labels", required=True, help="folder with labels_*.csv")
    ap.add_argument("--components", required=True)
    ap.add_argument("--out", default="out")
    ap.add_argument("--margin", type=float, default=0.1)
    a = ap.parse_args()
    labels, annotators = read_labels(a.labels)
    comps = pd.read_csv(a.components)
    df = labels.merge(comps, on="clip_id", how="inner")
    missing = set(labels.clip_id) - set(comps.clip_id)
    A, B = halves(df)
    resAB, cfgA = report(A, B, "fit A, test B")
    resBA, _ = report(B, A, "fit B, test A")
    lines = [f"# Zero-training classifier: results\n",
             f"{len(df)} labeled clips scored ({len(missing)} labeled clips had no scores). "
             f"Annotators: {', '.join(annotators) or 'unknown'}. Half A {len(A)}, half B {len(B)} clips.\n",
             "Recipe and threshold are chosen on one half; precision / recall / F1 / AUC are measured on the other.\n",
             "## Fit on A, report on B\n", resAB.round(3).to_markdown(), "\n",
             "## Fit on B, report on A\n", resBA.round(3).to_markdown(), "\n"]
    for col in ("clip_type", "dataset"):
        if col in B and B[col].notna().any():
            lines += [f"## Half B by {col} (F1, recipe from A)\n", breakdown(B, cfgA, col).to_markdown(), "\n"]
    share = escalation_share(df, cfgA, a.margin)
    lines.append(f"## Escalation\n\nClips with any score within ±{a.margin} of its threshold "
                 f"(would go to the MLLM): {share:.0%} of {len(df)}.\n")
    os.makedirs(a.out, exist_ok=True)
    text = "\n".join(lines)
    open(os.path.join(a.out, "results.md"), "w").write(text)
    cfgA["escalate_margin"] = a.margin
    json.dump(cfgA, open(os.path.join(a.out, "calibration.json"), "w"), indent=1)
    print(text)


if __name__ == "__main__":
    main()
