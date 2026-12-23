"""Neutral footage for synthetic reels, from Wikimedia Commons: clouds, rivers, beaches, time-lapses.

Footage is the one part of a synthetic reel that is never labeled, because it carries no technique:
  - no sound (it's removed: the reel's sound is added later, on purpose)
  - no cuts (every clip is one continuous shot: find_cuts from measure.py splits the videos)
  - nothing said or shown that persuades (calm nature and city categories only)

Only licenses that allow editing are used (public domain, CC0, CC BY, CC BY-SA; never ND or NC), and every
clip is listed in credits.jsonl with its author and license. Commons asks clients to go slowly, so this waits
whenever it's told to, and it can be stopped and run again: finished files are skipped.

    python footage.py --out ../datasets/footage --max 200
"""
import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import httpx2

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from measure import find_cuts  # noqa: E402

API = "https://commons.wikimedia.org/w/api.php"
HEADERS = {"User-Agent": "ReelCheckResearch/0.1 (https://github.com/o-taco/reelcheck; neutral footage for a dataset)"}
CATEGORIES = ["Videos of clouds", "Videos of rivers", "Videos of beaches", "Videos of forests",
              "Videos of waterfalls", "Time-lapse videos"]
LICENSES = re.compile(r"^(public domain|pd\b|cc0|cc[ -]by(-sa)?[ -]?\d)", re.IGNORECASE)  # never NC or ND
WIDTH, HEIGHT = 540, 960  # vertical, like a reel; small, because the models look at small pictures
CLIP_SECONDS = (6, 15)  # shortest and longest clip kept


def ask(params, client):
    """One API request, waiting as long as Commons says when it's busy."""
    for _ in range(10):
        answer = client.get(API, params={**params, "format": "json"})
        if answer.status_code == 429:
            time.sleep(int(answer.headers.get("retry-after", 10)) + 1)
            continue
        answer.raise_for_status()
        time.sleep(1)  # one request at a time, with a pause
        return answer.json()
    raise RuntimeError("Commons kept saying it's busy. Try again later.")


def files_in(category, client):
    titles, more = [], {}
    while True:
        data = ask({"action": "query", "list": "categorymembers", "cmtitle": f"Category:{category}",
                    "cmtype": "file", "cmlimit": 50, **more}, client)
        titles += [m["title"] for m in data["query"]["categorymembers"]]
        if "continue" not in data:
            return titles
        more = data["continue"]


def details(titles, client):
    """License, author and a small transcoded copy for each file (20 per request)."""
    found = []
    for i in range(0, len(titles), 20):
        data = ask({"action": "query", "titles": "|".join(titles[i:i + 20]), "prop": "videoinfo",
                    "viprop": "url|size|derivatives|extmetadata",
                    "viextmetadatafilter": "LicenseShortName|Artist|LicenseUrl"}, client)
        for page in data["query"].get("pages", {}).values():
            info = (page.get("videoinfo") or [{}])[0]
            meta = {k: v.get("value", "") for k, v in (info.get("extmetadata") or {}).items()}
            small = [d for d in info.get("derivatives", []) if d.get("transcodekey", "").startswith(("480p", "360p"))]
            if not small or not LICENSES.match(meta.get("LicenseShortName", "")):
                continue
            small.sort(key=lambda d: not d["transcodekey"].startswith("480p"))
            found.append({"title": page["title"], "page": info.get("descriptionurl"), "download": small[0]["src"],
                          "license": meta["LicenseShortName"], "license_url": meta.get("LicenseUrl", ""),
                          "author": re.sub(r"<[^>]+>", "", meta.get("Artist", "")).strip()})
    return found


def clips(video, folder, name):
    """Cuts a video into one-shot vertical clips without sound. Returns their file names."""
    try:
        cuts = find_cuts(video)
        length = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                       str(video)], capture_output=True, text=True, timeout=60).stdout)
    except (ValueError, RuntimeError, subprocess.TimeoutExpired):
        return []
    made = []
    bounds = [0.0, *cuts, length]
    for start, end in zip(bounds, bounds[1:]):
        start, end = start + 0.3, end - 0.3  # stay clear of the cut itself
        while end - start >= CLIP_SECONDS[0]:
            seconds = min(CLIP_SECONDS[1], end - start)
            out = folder / f"{name}-{len(made):02d}.mp4"
            done = subprocess.run([
                "ffmpeg", "-v", "error", "-y", "-ss", f"{start:.2f}", "-t", f"{seconds:.2f}", "-i", str(video), "-an",
                "-vf", f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,crop={WIDTH}:{HEIGHT},fps=30",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p", str(out)],
                capture_output=True, timeout=300)
            if done.returncode == 0:
                made.append(out.name)
            start += seconds
    return made


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # titles in any script, even into a log file
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True, help="folder for the clips and credits.jsonl")
    parser.add_argument("--max", type=int, default=200, help="stop after this many source videos")
    args = parser.parse_args()
    out = Path(args.out)
    (out / "raw").mkdir(parents=True, exist_ok=True)
    credits_path = out / "credits.jsonl"
    done = {json.loads(line)["title"] for line in credits_path.open(encoding="utf-8")} if credits_path.exists() else set()

    with httpx2.Client(headers=HEADERS, timeout=120, follow_redirects=True) as client:
        sources = []
        for category in CATEGORIES:
            usable = details(files_in(category, client), client)
            print(f"{category}: {len(usable)} usable", flush=True)
            sources += [s for s in usable if s["title"] not in {x["title"] for x in sources}]
        for source in sources:
            if len(done) >= args.max:
                break
            if source["title"] in done:
                continue
            name = re.sub(r"[^\w-]+", "_", source["title"].removeprefix("File:").rsplit(".", 1)[0])[:60]
            raw = out / "raw" / f"{name}.webm"
            for _ in range(5):
                answer = client.get(source["download"])
                if answer.status_code != 429:
                    break
                time.sleep(int(answer.headers.get("retry-after", 10)) + 1)
            time.sleep(1)
            if answer.status_code != 200:
                print(f"skipped {source['title']}: download failed ({answer.status_code})", flush=True)
                continue
            raw.write_bytes(answer.content)
            made = clips(raw, out, name)
            raw.unlink()
            with credits_path.open("a", encoding="utf-8") as credits:  # also for 0 clips, so it isn't fetched again
                credits.write(json.dumps({**source, "clips": made}, ensure_ascii=False) + "\n")
            done.add(source["title"])
            print(f"{len(done)}: {source['title']} -> {len(made)} clips", flush=True)


if __name__ == "__main__":
    main()
