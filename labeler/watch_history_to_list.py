"""Turn your own TikTok data export into a numbered list of the videos you watched in one scroll session.

Usage:
    python watch_history_to_list.py user_data_tiktok.json --since "2026-12-22 15:00" --until "2026-12-22 15:15" -n 100

Request the export in the app (Settings and privacy > Account > Download your data, format JSON).
It lists each watched video's date and link. This script only reads that file; it does not contact TikTok.
Save each video with the app's own Save video / Share > Save option where the creator allows it,
name the files clip_001.mp4, clip_002.mp4, ... in the order of the CSV, and put them in clips/.
"""
import argparse, csv, json
from datetime import datetime


def find_watch_list(obj):
    """Return the longest list of dicts that have a date and a link, wherever it sits in the export."""
    best = []
    if isinstance(obj, dict):
        for v in obj.values():
            cand = find_watch_list(v)
            if len(cand) > len(best): best = cand
    elif isinstance(obj, list):
        if obj and all(isinstance(x, dict) for x in obj):
            keys = {k.lower() for x in obj[:5] for k in x}
            if "date" in keys and ("link" in keys or "videolink" in keys):
                return obj
        for v in obj:
            cand = find_watch_list(v)
            if len(cand) > len(best): best = cand
    return best


def get(d, *names):
    for k, v in d.items():
        if k.lower() in names: return v
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("export_json")
    ap.add_argument("--since", help='start of the scroll session, e.g. "2026-12-22 15:00" (same clock as the export)')
    ap.add_argument("--until", help="end of the scroll session")
    ap.add_argument("-n", type=int, default=100, help="keep the first n videos of the session")
    ap.add_argument("-o", default="watch_list.csv")
    a = ap.parse_args()

    data = json.load(open(a.export_json, encoding="utf-8"))
    rows = []
    for item in find_watch_list(data):
        date, link = get(item, "date"), get(item, "link", "videolink")
        if not date or not link: continue
        rows.append((datetime.fromisoformat(str(date).replace("/", "-")), link))
    if not rows:
        raise SystemExit("No watch history found. Check that the export is JSON and includes activity data.")
    rows.sort()
    if a.since: rows = [r for r in rows if r[0] >= datetime.fromisoformat(a.since)]
    if a.until: rows = [r for r in rows if r[0] <= datetime.fromisoformat(a.until)]
    rows = rows[: a.n]
    with open(a.o, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["clip_id", "watched_at", "link", "saved"])
        for i, (t, link) in enumerate(rows, 1):
            w.writerow([f"clip_{i:03d}", t.isoformat(sep=" "), link, ""])
    print(f"{len(rows)} videos from {rows[0][0]} to {rows[-1][0]} -> {a.o}" if rows else "No videos in that time range.")


if __name__ == "__main__":
    main()
