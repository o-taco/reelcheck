"""Builds synthetic reels whose right answer is known, for fine-tuning and testing.

Each reel is planned first, then drawn with ffmpeg:
  1. Targets: a level 0-3 for each category, picked at random, so every level is equally common.
  2. Words: meme texts from sources.py (captions, sometimes also said by a Windows voice), chosen so their
     marked phrases hit the loaded_words and exaggeration targets, plus neutral narration.
  3. Selective edits: jump cuts inside a spoken sentence, starting or ending mid-sentence.
  4. Emotional cues: ominous music, risers, bass drops, impacts, punch-in zooms, slow motion, flashing
     captions, rapid cuts. Calm music and normal cuts between scenes are added too, and count 0.
  5. Footage: one-shot clips from footage.py under all of it.
The answer comes from labels.answer(), from what actually ended up in the reel. Splits never mix: test memes
and test footage only appear in test reels.

    python build.py --pieces ../datasets/pieces.jsonl --footage ../datasets/footage --out ../datasets/synthetic --count 20
"""
import argparse
import hashlib
import json
import random
import shutil
import subprocess
import tempfile
import textwrap
import wave
from pathlib import Path

import labels

HERE = Path(__file__).resolve().parent
FONT = Path("C:/Windows/Fonts/arialbd.ttf")
VOICES = ["Microsoft Zira Desktop", "Microsoft David Desktop"]
WIDTH, HEIGHT, FPS = 540, 960, 30
GAP = 0.4  # seconds of quiet between spoken sentences
MAX_SHOT = 5.5  # longest shot: footage clips are at least 6 s
MAX_CAPTION_WORDS = 40

NEUTRAL_LINES = [
    "Here is a quick look at the weather this week.",
    "The river gets a little higher every spring.",
    "We walked along the beach for about an hour.",
    "This video was filmed on a Tuesday afternoon.",
    "The clouds moved slowly across the valley.",
    "Most of the trail is flat and easy to follow.",
    "The park opens at eight in the morning.",
    "You can see the light change as the sun goes down.",
    "This spot is about twenty minutes from the town.",
    "The water here is cold, even in the summer.",
    "A few people come here to take photos.",
    "The forest path goes on for another mile.",
    "It rained a little in the morning, then it cleared up.",
    "The waterfall is easier to see from the left side.",
    "There is a small parking area near the entrance.",
    "The video is sped up to show the clouds moving.",
    "Some days the beach is busy, and some days it is empty.",
    "The trees here are mostly pine and oak.",
    "The tide comes in twice a day.",
    "Thanks for watching this short clip.",
]

# Production choices that count as emotional cues: (weight, channel, evidence). labels.py turns weights into levels.
EMOTIONAL = {
    "ominous_music": (3, "audio", "Ominous low music under the whole reel"),
    "riser": (1, "audio", "Rising tension sound effect"),
    "bass_drop": (1, "audio", "Bass drop"),
    "impact": (1, "audio", "Impact boom sound effect"),
    "punch_zoom": (1, "visual", "Sudden punch-in zoom"),
    "slow_mo": (1, "visual", "Slow-motion shot"),
    "flash_caption": (1, "visual", "Flashing caption"),
    "rapid_cuts": (2, "visual", "Burst of rapid cuts"),
}
POINTS_FOR_LEVEL = {0: (0, 0), 1: (1, 1), 2: (2, 3), 3: (4, 6)}  # the inverse of labels.level


def split_of(name):
    """train, dev or test, fixed by the name: the same source always lands in the same split."""
    bucket = int(hashlib.sha256(name.encode()).hexdigest(), 16) % 10
    return "test" if bucket == 0 else "dev" if bucket == 1 else "train"


# ---------- planning ----------

def plan(rng, split, pieces, clips):
    targets = {cid: rng.randint(0, 3) for cid in labels.CATEGORY_IDS}
    chosen = pick_pieces(rng, pieces, targets)
    lines = []  # what is said or shown, in order
    for piece in chosen:
        lines.append({"piece": piece, "text": piece["text"], "voiced": rng.random() < 0.5, "caption": True})
    selective = pick_count(rng, targets["selective_edits"])
    voiced_needed = min(3, selective) - sum(line["voiced"] for line in lines)
    for _ in range(max(rng.randint(0, 2), voiced_needed)):
        lines.insert(rng.randint(0, len(lines)), {"piece": None, "text": rng.choice(NEUTRAL_LINES),
                                                  "voiced": True, "caption": rng.random() < 0.3})
    if not lines:
        lines.append({"piece": None, "text": rng.choice(NEUTRAL_LINES), "voiced": True, "caption": False})
    return {
        "split": split, "targets": targets, "lines": lines, "voice": rng.choice(VOICES), "rate": rng.randint(-1, 2),
        "edits": pick_edits(rng, selective, lines),
        "effects": pick_effects(rng, targets["emotional_cues"]),
        "calm_music": rng.random() < 0.3, "scene_cuts": rng.random() < 0.6, "clips": clips,
    }


def pick_count(rng, level):
    low, high = POINTS_FOR_LEVEL[level]
    return rng.randint(low, high)


def pick_pieces(rng, pieces, targets):
    """0-3 pieces whose marks come closest to the loaded_words and exaggeration targets."""
    want = {c: POINTS_FOR_LEVEL[targets[c]] for c in ("loaded_words", "exaggeration")}
    short = [p for p in pieces if len(p["text"].split()) <= MAX_CAPTION_WORDS]
    marked_exaggeration = [p for p in short if any(m["category"] == "exaggeration" for m in p["marks"])]

    def miss(combo):
        total = 0
        for category, (low, high) in want.items():
            count = sum(m["category"] == category for p in combo for m in p["marks"])
            total += max(0, low - count) + max(0, count - high)
        return total

    best, best_miss = [], miss([])
    for _ in range(300):
        combo = rng.sample(short, rng.randint(1, 3))
        if want["exaggeration"][0] and rng.random() < 0.7:  # exaggeration is rare: help it along
            combo[0] = rng.choice(marked_exaggeration)
        if len({p["id"] for p in combo}) == len(combo) and miss(combo) < best_miss:
            best, best_miss = combo, miss(combo)
        if best_miss == 0:
            break
    return best


def pick_edits(rng, count, lines):
    """Selective edits on the spoken lines: start mid-sentence, end mid-sentence, jump cuts."""
    spoken = [i for i, line in enumerate(lines) if line["voiced"]]
    edits = []
    kinds = ["start_mid", "end_mid"] + ["jump_cut"] * 6
    rng.shuffle(kinds)
    for kind in kinds:
        if len(edits) == count or not spoken:
            break
        if kind == "start_mid" and not any(e["kind"] == "start_mid" for e in edits):
            edits.append({"kind": kind, "line": spoken[0]})
        elif kind == "end_mid" and not any(e["kind"] == "end_mid" for e in edits):
            edits.append({"kind": kind, "line": spoken[-1]})
        elif kind == "jump_cut":
            edits.append({"kind": kind, "line": rng.choice(spoken)})
    return edits


def pick_effects(rng, level):
    low, high = POINTS_FOR_LEVEL[level]
    for _ in range(200):
        names = rng.sample(list(EMOTIONAL), rng.randint(0, 4))
        weight = sum(EMOTIONAL[n][0] for n in names)
        if low <= weight <= high or (level == 3 and weight >= 4):
            return names
    return []


# ---------- drawing ----------

def build(reel_id, recipe, footage, out, work):
    """Draws one reel into out/<reel_id>.mp4. Returns (answer, duration)."""
    rng = random.Random(reel_id)
    voiced = [line for line in recipe["lines"] if line["voiced"]]
    words = speak([line["text"] for line in voiced], recipe["voice"], recipe["rate"], work)
    for line, (wav, timing) in zip(voiced, words):
        line["wav"], line["words"] = wav, timing
        if not timing:  # nothing the voice could say (only symbols): show it instead
            line["voiced"], line["caption"] = False, True

    # The timeline: each line becomes pieces of sound (or a quiet caption slot) at output times.
    points, captions, cuts, speech = [], [], [], []
    t = 0.3
    for index, line in enumerate(recipe["lines"]):
        if not line["voiced"]:
            seconds = min(6.0, max(2.5, len(line["text"].split()) / 2.5))
            captions.append({"text": line["text"], "start": t, "end": t + seconds})
            points += [mark_point(m, t, t + seconds, shown=True) for m in (line["piece"] or {}).get("marks", [])]
            t += seconds + GAP
            if recipe["scene_cuts"]:
                cuts.append(("scene", t - GAP / 2))
            continue
        kept = keep_words(line, [e for e in recipe["edits"] if e["line"] == index], rng)
        start_of_line = t
        for n, (first, last) in enumerate(kept["spans"]):
            a, b = line["words"][first]["start"], word_end(line, last)
            speech.append((line["wav"], a, b, t))
            if n:  # a jump cut: words were taken out right here
                cuts.append(("jump", t))
                points.append({"category": "selective_edits", "start": t, "end": t + 0.5, "channel": "visual",
                               "evidence": "Jump cut inside a sentence: words are cut out"})
            for w in range(first, last + 1):
                line["words"][w]["out"] = t + line["words"][w]["start"] - a
            t += b - a
        if kept["start_mid"]:
            points.append({"category": "selective_edits", "start": start_of_line, "end": start_of_line + 1,
                           "channel": "visual", "evidence": "The reel starts in the middle of a sentence"})
        if kept["end_mid"]:
            points.append({"category": "selective_edits", "start": max(0, t - 1), "end": t, "channel": "visual",
                           "evidence": "The reel ends in the middle of a sentence"})
        if line["caption"]:
            captions.append({"text": line["text"], "start": start_of_line, "end": t})
        for mark in (line["piece"] or {}).get("marks", []):
            when = spoken_time(line, mark)
            if when or line["caption"]:  # cut out of the sound and not on screen: no longer in the reel
                points.append(mark_point(mark, *(when or (start_of_line, t)), shown=not when))
        t += GAP
        if recipe["scene_cuts"] and index < len(recipe["lines"]) - 1:
            cuts.append(("scene", t - GAP / 2))
    ends_mid = any(e["kind"] == "end_mid" for e in recipe["edits"])
    duration = round(t - GAP + (0.05 if ends_mid else 0.6), 2)

    effects = place_effects(recipe["effects"], duration, captions, rng)
    points += [{"category": "emotional_cues", "start": e["start"], "end": e["end"], "weight": EMOTIONAL[e["name"]][0],
                "channel": EMOTIONAL[e["name"]][1], "evidence": EMOTIONAL[e["name"]][2]} for e in effects]
    for e in effects:
        if e["name"] == "rapid_cuts":
            cuts += [("rapid", e["start"] + i * 0.35) for i in range(1, 6)]

    video = draw_video(recipe["clips"], footage, cuts, effects, duration, captions, work, rng)
    audio = mix_audio(speech, effects, recipe["calm_music"], duration, work)
    target = out / f"{reel_id}.mp4"
    run(["ffmpeg", "-v", "error", "-y", "-i", video, "-i", audio, "-c:v", "copy", "-c:a", "aac", "-b:a", "96k",
         "-shortest", str(target)])
    return labels.answer(points, summary(points)), duration


def keep_words(line, edits, rng):
    """Which words of a spoken line stay, as (first, last) word spans: more than one span = jump cuts."""
    n = len(line["words"])
    first, last = 0, n - 1
    start_mid = end_mid = False
    for edit in edits:
        if edit["kind"] == "start_mid" and n >= 5:
            first, start_mid = rng.randint(2, min(4, n - 3)), True
        if edit["kind"] == "end_mid" and n >= 5:
            last, end_mid = max(first + 2, int(n * rng.uniform(0.5, 0.75))), True
    spans = [(first, last)]
    for _ in range(sum(e["kind"] == "jump_cut" for e in edits)):
        a, b = spans[-1]
        if b - a < 6:
            break
        cut_from = rng.randint(a + 2, b - 4)
        cut_to = cut_from + rng.randint(1, 2)
        spans[-1:] = [(a, cut_from - 1), (cut_to + 1, b)]
    return {"spans": spans, "start_mid": start_mid, "end_mid": end_mid}


def word_end(line, w):
    words = line["words"]
    return words[w + 1]["start"] if w + 1 < len(words) else wav_seconds(line["wav"])


def spoken_time(line, mark):
    """When a marked phrase is said, or None if it was cut out or the voice skipped it."""
    found, position = [], 0
    for word in line["words"]:
        at = line["text"].find(word["word"], position)
        if at < 0:
            continue
        position = at + len(word["word"])
        if at < mark["end"] and position > mark["start"]:
            found.append(word)
    if not found or any("out" not in w for w in found):
        return None
    return found[0]["out"], found[-1]["out"] + 0.6


def mark_point(mark, start, end, shown):
    where = "on screen" if shown else "said"
    return {"category": mark["category"], "start": start, "end": end, "channel": "transcript",
            "evidence": f"\"{' '.join(mark['quote'].split())}\" {where}"}


def place_effects(names, duration, captions, rng):
    effects = []
    for name in names:
        if name == "ominous_music":
            start, end = 0.0, duration
        elif name == "flash_caption" and captions:
            caption = rng.choice(captions)
            caption["flash"] = True
            start, end = caption["start"], caption["end"]
        elif name == "flash_caption":
            continue
        else:
            start = round(rng.uniform(0.5, max(0.6, duration - 2.5)), 2)
            end = start + {"riser": 2.0, "slow_mo": 2.0, "rapid_cuts": 2.0, "punch_zoom": 1.0}.get(name, 0.8)
        effects.append({"name": name, "start": start, "end": min(end, duration)})
    return effects


def summary(points):
    found = {p["category"] for p in points}
    if not found:
        return "A calm clip with neutral narration and no persuasion techniques."
    parts = {"loaded_words": "charged words", "exaggeration": "exaggerated claims",
             "emotional_cues": "dramatic production effects", "selective_edits": "edits that cut out context"}
    return "The reel uses " + ", ".join(parts[c] for c in labels.CATEGORY_IDS if c in found) + "."


# ---------- ffmpeg ----------

def run(command, cwd=None):
    done = subprocess.run(command, capture_output=True, text=True, cwd=cwd, timeout=600)
    if done.returncode != 0:
        raise RuntimeError(f"{command[0]} failed: {done.stderr[-800:]}")


def speak(texts, voice, rate, work):
    if not texts:
        return []
    folder = work / "voice"
    folder.mkdir(exist_ok=True)
    sentences = folder / "sentences.json"
    sentences.write_text(json.dumps([{"text": " ".join(t.split()), "voice": voice, "rate": rate} for t in texts]),
                         encoding="utf-8")
    run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(HERE / "tts.ps1"),
         str(sentences), str(folder)])
    timings = json.loads((folder / "words.json").read_text(encoding="utf-8-sig"))
    if len(texts) == 1 and (not timings or isinstance(timings[0], dict)):  # PowerShell unwraps lists of one
        timings = [timings]
    timings = [t if isinstance(t, list) else [t] if t else [] for t in timings]
    return [(folder / f"{i}.wav", timings[i] if i < len(timings) else []) for i in range(len(texts))]


def wav_seconds(path):
    with wave.open(str(path)) as w:
        return w.getnframes() / w.getframerate()


def draw_video(clip_names, footage, cuts, effects, duration, captions, work, rng):
    """Footage cut at the planned times, with zooms, slow motion and captions."""
    times = sorted({round(t, 2) for _, t in cuts if 0.3 < t < duration - 0.3})
    zoom_at = [e["start"] for e in effects if e["name"] == "punch_zoom"]
    times = sorted(set(times) | {round(z, 2) for z in zoom_at})
    slow = next((e for e in effects if e["name"] == "slow_mo"), None)
    if slow:
        times = sorted(set(times) | {round(slow["start"], 2), round(slow["end"], 2)})
    bounds = [0.0, *times, duration]
    while any(b - a > MAX_SHOT for a, b in zip(bounds, bounds[1:])):  # clips are at least 6 s: split long
        a, b = next((a, b) for a, b in zip(bounds, bounds[1:]) if b - a > MAX_SHOT)  # shots with normal cuts
        bounds = sorted(bounds + [round(a + (b - a) / 2, 2)])
    parts, clip, offset = [], None, 0.0
    for n, (a, b) in enumerate(zip(bounds, bounds[1:])):
        length = b - a
        zoomed = any(abs(a - z) < 0.01 for z in zoom_at)
        slowed = slow and a >= slow["start"] - 0.01 and b <= slow["end"] + 0.01
        need = length / (2 if slowed else 1) + 0.1  # seconds of footage this shot uses
        if not zoomed or clip is None or clip_length(clip) - offset < need:  # a punch-in keeps the same shot
            clip = footage / rng.choice(clip_names)
            offset = rng.uniform(0, max(0, clip_length(clip) - need))
        filters = []
        if zoomed:
            filters.append(f"crop=iw*0.72:ih*0.72,scale={WIDTH}:{HEIGHT}")
        if slowed:
            filters.append("setpts=2.0*PTS")
        filters.append(f"fps={FPS},format=yuv420p")
        part = work / f"part{n:03d}.mp4"
        run(["ffmpeg", "-v", "error", "-y", "-ss", f"{offset:.2f}", "-i", str(clip), "-an",
             "-vf", ",".join(filters), "-t", f"{length:.3f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
             str(part)])
        parts.append(part)
        offset += length / (2 if slowed else 1)
    (work / "parts.txt").write_text("".join(f"file '{p.name}'\n" for p in parts), encoding="utf-8")
    run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", "parts.txt", "-c", "copy", "joined.mp4"],
        cwd=work)

    shutil.copy(FONT, work / "font.ttf")  # relative paths: Windows drive letters break drawtext's options
    texts = []
    for n, caption in enumerate(captions):
        (work / f"caption{n}.txt").write_text(textwrap.fill(" ".join(caption["text"].split()), 24), encoding="utf-8",
                                              newline="\n")  # \r\n would show as an empty line
        shown = f"between(t,{caption['start']:.2f},{caption['end']:.2f})"
        if caption.get("flash"):
            shown += "*lt(mod(t,0.4),0.22)"
        color = "yellow" if caption.get("flash") else "white"
        texts.append(f"drawtext=fontfile=font.ttf:textfile=caption{n}.txt:fontsize=34:fontcolor={color}"
                     f":box=1:boxcolor=black@0.55:boxborderw=12:line_spacing=6:x=(w-text_w)/2:y=h*0.32"
                     f":enable='{shown}'")
    run(["ffmpeg", "-v", "error", "-y", "-i", "joined.mp4", "-vf", ",".join(texts) or "null", "-t", f"{duration:.2f}",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "video.mp4"], cwd=work)
    return str(work / "video.mp4")


LENGTHS = {}


def clip_length(path):
    if path in LENGTHS:
        return LENGTHS[path]
    done = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                          capture_output=True, text=True, timeout=60)
    LENGTHS[path] = float(done.stdout)
    return LENGTHS[path]


SOUNDS = {  # made by ffmpeg, so there's nothing to download or license
    "ominous_music": "aevalsrc='0.22*sin(2*PI*55*t)*(0.6+0.4*sin(2*PI*0.25*t))+0.16*sin(2*PI*58.3*t)"
                     "+0.08*sin(2*PI*82.4*t)*(0.5+0.5*sin(2*PI*0.5*t))':s=44100",
    "calm_music": "aevalsrc='0.05*sin(2*PI*261.6*t)*(0.7+0.3*sin(2*PI*0.5*t))+0.04*sin(2*PI*329.6*t)"
                  "+0.04*sin(2*PI*392*t)*(0.7+0.3*sin(2*PI*0.33*t))':s=44100",
    "riser": "aevalsrc='0.25*sin(2*PI*(150*t+120*t*t))*t/2':s=44100:d=2",
    "bass_drop": "aevalsrc='0.9*sin(2*PI*(110*t-30*t*t))*exp(-1.5*t)':s=44100:d=1.2",
    "impact": "aevalsrc='0.9*sin(2*PI*45*t)*exp(-6*t)+0.5*(random(0)*2-1)*exp(-14*t)':s=44100:d=0.8",
}


def mix_audio(speech, effects, calm_music, duration, work):
    inputs, chains = [], []  # ffmpeg's inputs, and one filter chain per input, numbered in the same order
    # The voice: pieces of the spoken sentences at their planned times.
    for wav, a, b, at in speech:
        inputs += ["-i", str(wav)]
        n = len(chains)
        chains.append(f"[{n}:a]atrim={a:.3f}:{b:.3f},asetpts=PTS-STARTPTS,aresample=44100,"
                      f"adelay={int(at * 1000)}:all=1[s{n}]")
    sounds = [(e["name"], e["start"]) for e in effects if e["name"] in SOUNDS]
    if calm_music and not any(name == "ominous_music" for name, _ in sounds):
        sounds.append(("calm_music", 0.0))
    for name, at in sounds:
        source = SOUNDS[name] if ":d=" in SOUNDS[name] else f"{SOUNDS[name]}:d={duration:.2f}"
        inputs += ["-f", "lavfi", "-i", source]
        n = len(chains)
        chains.append(f"[{n}:a]adelay={int(at * 1000)}:all=1[s{n}]")
    if not chains:
        inputs, chains = ["-f", "lavfi", "-i", "anullsrc=r=44100"], ["[0:a]anull[s0]"]
    mixed = "".join(f"[s{n}]" for n in range(len(chains)))
    graph = ";".join(chains) + f";{mixed}amix=inputs={len(chains)}:normalize=0,apad,atrim=0:{duration:.2f}[out]"
    out = work / "audio.wav"
    run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", graph, "-map", "[out]", "-ac", "1", str(out)])
    return str(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pieces", required=True)
    parser.add_argument("--footage", required=True, help="footage.py's folder")
    parser.add_argument("--out", required=True)
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--seed", default="v1")
    args = parser.parse_args()
    pieces = [json.loads(line) for line in open(args.pieces, encoding="utf-8")]
    footage = Path(args.footage)
    clips = {"train": [], "dev": [], "test": []}
    for line in open(footage / "credits.jsonl", encoding="utf-8"):
        source = json.loads(line)
        clips[split_of(source["title"])] += source["clips"]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    answers = out / "answers.jsonl"
    made = {json.loads(line)["id"] for line in answers.open(encoding="utf-8")} if answers.exists() else set()
    for i in range(args.count):
        reel_id = f"{args.seed}-{i:05d}"
        if reel_id in made:
            continue
        rng = random.Random(reel_id)
        split = rng.choices(["train", "dev", "test"], [8, 1, 1])[0]
        if not clips[split]:
            print(f"{reel_id}: no {split} footage yet, skipped")
            continue
        recipe = plan(rng, split, [p for p in pieces if p["split"] == split], clips[split])
        with tempfile.TemporaryDirectory(dir=out) as work:  # next to the reels, not on the C: drive
            answer, duration = build(reel_id, recipe, footage, out, Path(work))
        record = {"id": reel_id, "split": split, "file": f"{reel_id}.mp4", "duration": duration, "answer": answer,
                  "targets": recipe["targets"], "pieces": [l["piece"]["id"] for l in recipe["lines"] if l["piece"]],
                  "effects": recipe["effects"], "edits": [e["kind"] for e in recipe["edits"]]}
        with answers.open("a", encoding="utf-8") as file:
            file.write(json.dumps(record, ensure_ascii=False) + "\n")
        print(f"{reel_id} ({split}, {duration:.0f} s): {answer['scores']}", flush=True)


if __name__ == "__main__":
    main()
