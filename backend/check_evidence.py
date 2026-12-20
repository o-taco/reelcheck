"""Experiment: when a method says there is a cut, is there really one?

ffmpeg finds the real cuts (moments where the picture changes almost completely).
For every piece of selective_edits evidence, we check whether a real cut falls inside
its time range. Long time ranges contain cuts just by luck, so we also work out how
often a range of the same length would contain a cut if it were placed at random.

    python check_evidence.py results/direct ../reels
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

from video import MIME_TYPES

SCENE_THRESHOLD = 0.3  # how different two frames must be to count as a cut (0 to 1)
SLACK = 0.5            # seconds of leeway on each side of the claimed time range
STEP = 0.1             # seconds between the random positions we try


def find_cuts(video):
    """Times (in seconds) where ffmpeg sees the picture change almost completely."""
    done = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(video),
         "-filter:v", f"select='gt(scene,{SCENE_THRESHOLD})',showinfo", "-an", "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    if done.returncode != 0:
        raise ValueError(f"ffmpeg could not read {video}")
    return [float(t) for t in re.findall(r"pts_time:\s*([\d.]+)", done.stderr)]


def has_cut(cuts, start, end):
    return any(start - SLACK <= cut <= end + SLACK for cut in cuts)


def chance(cuts, length, duration):
    """How often a window this long, placed at random in the reel, would contain a cut."""
    positions = max(1, int((duration - length) / STEP) + 1)
    return sum(has_cut(cuts, i * STEP, i * STEP + length) for i in range(positions)) / positions


def check(results, reels):
    """Returns (claims checked, claims with a real cut, expected by luck, reels skipped)."""
    videos = {p.stem.lower(): p for p in Path(reels).iterdir() if p.suffix.lower() in MIME_TYPES}
    claims = real = 0
    luck = 0.0
    skipped = []
    for path in sorted(Path(results).glob("*.run1.json")):
        result = json.loads(path.read_text(encoding="utf-8"))
        items = [e for e in result["evidence"] if e["category"] == "selective_edits"]
        if not items:
            continue
        video = videos.get(result["reel"].lower())
        if video is None:
            skipped.append(result["reel"])
            continue
        cuts = find_cuts(video)
        for e in items:
            found = has_cut(cuts, e["start"], e["end"])
            claims += 1
            real += found
            luck += chance(cuts, e["end"] - e["start"], result["duration"])
            mark = "real cut" if found else "NO CUT  "
            print(f"  {mark} {result['reel']} {e['start']:.1f}-{e['end']:.1f}s: {e['evidence']}")
    return claims, real, luck, skipped


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Check claimed cuts against real ones.")
    parser.add_argument("results", help="results folder, e.g. results/direct")
    parser.add_argument("reels", help="folder with the videos")
    args = parser.parse_args(argv)
    claims, real, luck, skipped = check(args.results, args.reels)
    if skipped:
        print(f"Note: no video found for {', '.join(skipped)}")
    if not claims:
        print("No selective_edits evidence to check.")
        return 1
    print(f"\n{real} of {claims} claimed cuts ({real / claims:.0%}) match a real cut.")
    print(f"By luck alone, about {luck / claims:.0%} would.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
