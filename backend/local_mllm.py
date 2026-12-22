"""LOCAL method: an open model (Gemma 4 E4B) scores the reel on this computer. No API, no quota.

    python local_mllm.py ../reels --out results/local [--runs N]      a folder of reels
    python local_mllm.py ../reels/short02.mp4 ../reels/short04.mp4 --out results/local
    python local_mllm.py ../reels --out results/local_grounded --grounded   with ffmpeg's list of cuts
    python local_mllm.py ../reels --out results/local_fast --scores-only   stop after the scores
    python local_mllm.py ../reels --out results/local_cascade --cascade    quick look first, full run if unsure
    python local_mllm.py ../reels --out results/local_quick --quick        only the quick look (check_cascade.py)

Settings (each one changes config_id, so old results are never mixed with new ones):
    LOCAL_FPS        frames per second, default 2 (never more than 60 frames in all)
    LOCAL_THINKING   "off" (default) or "on", which lets the model think before it answers. On 6 unlabeled
                     Shorts, thinking took 3 times as long and scored jokes as exaggeration.
    LOCAL_TILES      1 (default) or 4: four frames side by side in one picture. Each picture costs the
                     model about the same time whatever its size, but on 34 reels tiles saved only 0.7 s
                     and changed the scores of 15 (see LOCAL_LOG.md).
    LOCAL_IMAGE_TOKENS  detail kept per picture: 70, 140, 280, 560 or 1120. Default: 70 for each frame
                     in it, so tiles keep the same detail. 70 with tiles is a quarter of the detail.

It asks the same question as DIRECT, but Gemma can't open a video file. So ffmpeg turns the reel
into still frames and pieces of sound, and llama.cpp runs the model on them. This script starts
llama.cpp and stops it again at the end. README.md says what to download into models/.
"""
import argparse
import base64
import hashlib
import json
import math
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import wave
from contextlib import contextmanager
from pathlib import Path

import httpx2

import measure
from direct_mllm import SYSTEM_PROMPT, USER_PROMPT, ModelError, _is_cached, _positive, _save
from rubric import CATEGORY_IDS, score_vector, validate_result
from video import MIME_TYPES, BadVideo, probe_duration

MODELS = Path(__file__).resolve().parent.parent / "models"
SERVER = MODELS / "llama.cpp" / "llama-server.exe"
MODEL = "gemma-4-E4B-it-qat-UD-Q4_K_XL.gguf"
MMPROJ = "mmproj-F16.gguf"  # the part that turns pictures and sound into something the model reads

# Gemma's documented limits: 60 frames (60 s at 1 per second) and 30 s per piece of sound.
# Longer reels still get 60 frames, spread further apart.
MAX_FRAMES = 60
QUICK_FRAMES = 16   # the quick look of --cascade
# The quick look of a VP9 reel (Instagram) uses only keyframes: the full pictures stored every 5 s.
# Decoding all of a VP9 reel takes ~3.5 s for 80 s, keyframes only ~0.7 s, but cuts between them are missed.
# H.264 (YouTube) decodes 3 times faster anyway, and its keyframe times come out wrong, so it decodes normally.
KEYFRAME_CODECS = ("vp9", "vp8")
MIN_KEYFRAMES = 8  # fewer than this: decode normally
FRAME_HEIGHT = 768
FRAME_TOKENS = 70  # how much detail the model keeps from each frame. 140 gave the same scores, slower
# --cascade: the quick look is kept if the model gave every score at least this probability.
SURE = 0.8
AUDIO_SECONDS = 30
CONTEXT_TOKENS = 20480
MAX_ANSWER_TOKENS = 6000  # thinking counts too
TEMPERATURE = 0

INTRO = "Here are frames from the reel, each with its time, then the reel's sound."
TILED_INTRO = ("Here are frames from the reel, four to a picture (top left, top right, bottom left, bottom right), "
               "each picture with the times of its frames, then the reel's sound.")
IMAGE_TOKENS = (70, 140, 280, 560, 1120)  # what Gemma allows
START_TIMEOUT_SECONDS = 180
ANSWER_TIMEOUT_SECONDS = 600


def settings():
    """Read at call time so tests can change them."""
    fps = float(os.getenv("LOCAL_FPS") or 2)
    if not 0 < fps <= 4:
        raise ValueError("LOCAL_FPS must be above 0 and at most 4")
    thinking = (os.getenv("LOCAL_THINKING") or "off").strip().lower()
    if thinking not in ("on", "off"):
        raise ValueError("LOCAL_THINKING must be on or off")
    tiles = int(os.getenv("LOCAL_TILES") or 1)
    if tiles not in (1, 4):
        raise ValueError("LOCAL_TILES must be 1 or 4")
    image_tokens = int(os.getenv("LOCAL_IMAGE_TOKENS") or FRAME_TOKENS * tiles)
    if image_tokens not in IMAGE_TOKENS:
        raise ValueError(f"LOCAL_IMAGE_TOKENS must be one of {IMAGE_TOKENS}")
    return {"fps": fps, "thinking": thinking, "tiles": tiles, "image_tokens": image_tokens}


def config_id(fps, thinking, grounded=False, scores_only=False, quick=False, tiles=1, image_tokens=FRAME_TOKENS):
    """Short hash of everything that affects the scores. Used as the cache key."""
    key = [MODEL, MMPROJ, fps, thinking, MAX_FRAMES, FRAME_HEIGHT, FRAME_TOKENS, AUDIO_SECONDS,
           MAX_ANSWER_TOKENS, TEMPERATURE, INTRO, SYSTEM_PROMPT, USER_PROMPT, "sound in one pass"]
    key += [measure.SETTINGS] if grounded else []
    key += ["scores only"] if scores_only else []  # same scores, but no evidence to reuse
    key += [f"quick {QUICK_FRAMES} keyframes {KEYFRAME_CODECS} {MIN_KEYFRAMES}"] if quick else []
    key += [f"tiles {tiles}", TILED_INTRO] if tiles != 1 else []
    key += [f"image tokens {image_tokens}"] if image_tokens != FRAME_TOKENS else []
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()[:12]


def frame_rate(fps, duration, max_frames=MAX_FRAMES):
    return min(fps, max_frames / duration)


def _ffmpeg(*arguments):
    done = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", *map(str, arguments)],
                          capture_output=True, timeout=300)
    if done.returncode != 0:
        raise BadVideo("ffmpeg could not read this video.")


def _streams(path):
    """{"video": codec name, "audio": codec name}, for the streams the reel has."""
    done = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name",
                           "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=30)
    found = {}
    for line in done.stdout.splitlines():
        name, kind = (line.split(",") + [""])[:2]
        found.setdefault(kind.strip(), name.strip())
    return found


def _frames(path, fps, max_frames, folder, keyframes=False, codec=None):
    """[(time in seconds, jpeg file)]. keyframes=True: see KEYFRAME_CODECS."""
    if keyframes and codec in KEYFRAME_CODECS:
        found = _keyframes(path, folder)
        if len(found) >= MIN_KEYFRAMES:
            if len(found) > max_frames:  # keep max_frames of them, evenly spread
                found = [found[i * len(found) // max_frames] for i in range(max_frames)]
            return found
    _ffmpeg("-i", path, "-vf", f"fps={fps},scale=-2:{FRAME_HEIGHT}", "-frames:v", max_frames,
            "-q:v", 3, folder / "%04d.jpg")
    return [(number / fps, frame) for number, frame in enumerate(sorted(folder.glob("[0-9]*.jpg")))]


def _keyframes(path, folder):
    """Only the keyframes, with their times (showinfo prints them). [] if anything looks wrong."""
    log = folder / "keyframes.log"  # a file, not a pipe: with a pipe this sometimes stalled for 5 s on Windows
    with open(log, "w", encoding="utf-8") as out:
        done = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-discard", "nokey", "-i", str(path),
                               "-map", "0:v:0", "-vf", f"showinfo,scale=-2:{FRAME_HEIGHT}", "-fps_mode", "passthrough",
                               "-q:v", "3", str(folder / "key%04d.jpg")], stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=out, timeout=300)
    times = [float(t) for t in re.findall(r"pts_time:\s*([-\d.]+)", log.read_text(encoding="utf-8", errors="replace"))]
    files = sorted(folder.glob("key*.jpg"))
    return list(zip(times, files)) if done.returncode == 0 and len(times) == len(files) else []


def _start_sound(path, folder):
    """Start reading the sound in the background (while the frames are read). Gives the program."""
    return subprocess.Popen(["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000",
                             str(folder / "sound.wav")], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)


def _sound(program, duration, folder):
    """[(start, end, wav file)]: the sound in pieces of AUDIO_SECONDS, once the program has read it."""
    if program.wait(timeout=300) != 0:
        raise BadVideo("ffmpeg could not read this video.")
    pieces, start = [], 0
    with wave.open(str(folder / "sound.wav"), "rb") as sound:
        while duration - start > 0.1:
            samples = sound.readframes(AUDIO_SECONDS * sound.getframerate())
            if not samples:
                break
            piece = folder / f"sound{start}.wav"
            with wave.open(str(piece), "wb") as out:
                out.setparams(sound.getparams())
                out.writeframes(samples)
            pieces.append((start, min(start + AUDIO_SECONDS, duration), piece))
            start += AUDIO_SECONDS
    return pieces


def _tile(frames, folder):
    """Put the frames four to a picture: [([times], picture)]. The last picture may have fewer."""
    for number, (_, frame) in enumerate(frames):
        frame.replace(folder / f"sel{number:04d}.jpg")
    _ffmpeg("-i", folder / "sel%04d.jpg", "-vf", "tile=2x2", "-q:v", 3, folder / "tile%04d.jpg")
    pictures = sorted(folder.glob("tile*.jpg"))
    return [([seconds for seconds, _ in frames[4 * n:4 * n + 4]], picture) for n, picture in enumerate(pictures)]


def build_message(path, duration, fps, found=None, max_frames=MAX_FRAMES, keyframes=False, tiles=1):
    """The reel as a list of parts: frames with their times, then sound, then the question.
    found is what measure.py measured, for --grounded. The sound is read while the frames are."""
    def data(file):
        return base64.b64encode(file.read_bytes()).decode()

    def text(words):
        return {"type": "text", "text": words}

    fps = frame_rate(fps, duration, max_frames)
    parts = [text(TILED_INTRO if tiles == 4 else INTRO)]
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        streams = _streams(path)
        program = _start_sound(path, folder) if "audio" in streams else None
        try:
            frames = _frames(path, fps, max_frames, folder, keyframes, streams.get("video"))
        finally:
            sound = program and _sound(program, duration, folder)
        pictures = _tile(frames, folder) if tiles == 4 else [([seconds], frame) for seconds, frame in frames]
        for times, frame in pictures:
            parts += [text(", ".join(f"{t:.1f}" for t in times) + " s:"),
                      {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data(frame)}"}}]
        for start, end, piece in sound or []:
            parts += [text(f"Sound from {start} to {end:.1f} s:"),
                      {"type": "input_audio", "input_audio": {"data": data(piece), "format": "wav"}}]
        if not sound:
            parts.append(text("This reel has no sound."))
    question = USER_PROMPT.format(duration=duration)
    parts.append(text(question + ("\n\n" + measure.as_prompt(found) if found else "")))
    return parts


@contextmanager
def running_server(thinking="off", image_tokens=FRAME_TOKENS):
    """Start llama.cpp, wait until the model is loaded, and give back its address."""
    for needed in (SERVER, MODELS / MODEL, MODELS / MMPROJ):
        if not needed.exists():
            raise ModelError(f"{needed} is missing. README.md says how to download it.")
    with socket.socket() as finder:  # ask Windows for a free port
        finder.bind(("127.0.0.1", 0))
        port = finder.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    log_path = MODELS / "llama-server.log"
    with open(log_path, "w", encoding="utf-8") as log:
        server = subprocess.Popen(
            [str(SERVER), "-m", str(MODELS / MODEL), "--mmproj", str(MODELS / MMPROJ),
             "--host", "127.0.0.1", "--port", str(port), "--offline", "--no-ui",
             "-c", str(CONTEXT_TOKENS), "--parallel", "1", "-ngl", "99", "--reasoning", thinking,
             "--image-min-tokens", str(image_tokens), "--image-max-tokens", str(image_tokens),
             # No prompt cache: it keeps up to 8 GB of old prompts in RAM by default, and every reel is a new
             # prompt, so it never helps. With it on, Windows grew the page file on C: by ~20 GB.
             "--cache-ram", "0"],
            stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + START_TIMEOUT_SECONDS
            while not _is_ready(url):
                if server.poll() is not None or time.monotonic() > deadline:
                    raise ModelError(f"The local model did not start. See {log_path}")
                time.sleep(0.5)
            yield url
        finally:
            server.terminate()
            server.wait(timeout=30)


def _is_ready(url):
    try:
        return httpx2.get(f"{url}/health", timeout=5).status_code == 200
    except httpx2.TransportError:
        return False


class Stopped(Exception):
    """stop() said to give up on this reel (local_server.py: the visitor moved on to a newer one)."""


def analyze_local(video, url, grounded=False, scores_only=False, quick=False, on_scores=None, stop=None):
    """Score one reel with the model at url. Raises BadVideo or ModelError.

    grounded=True also gives the model the cuts, loudness jumps and silences that ffmpeg
    measured, with the same words GROUNDED gives Gemini (see measure.py).

    The answer is streamed. The output format puts the scores first, so they are known long
    before the evidence is written: "scores_seconds" says when. scores_only=True stops there.
    The prompt is the same either way, so the scores are too.

    quick=True is the quick look of --cascade: fewer frames (keyframes, see KEYFRAME_CODECS), scores only.
    on_scores(scores, seconds) is called as soon as the scores are written (local_server.py sends them on).
    "confidence" is the probability the model gave each score it wrote.
    stop() is asked between steps and while the model writes; True raises Stopped. It changes no result.
    """
    stop = stop or (lambda: False)
    scores_only = scores_only or quick
    max_frames = QUICK_FRAMES if quick else MAX_FRAMES
    cfg = settings()
    path = Path(video)
    duration = probe_duration(path)
    started = time.monotonic()
    found = measure.measure(path) if grounded else None
    early = {}

    def watch(text):
        """Called as the answer grows. Returns True to stop the model writing."""
        if not early:
            scores = _first_scores(text)
            if scores:
                early.update(scores=scores, seconds=time.monotonic() - started)
                if on_scores:
                    on_scores(scores, early["seconds"])
        return (scores_only and bool(early)) or stop()

    message = build_message(path, duration, cfg["fps"], found, max_frames, keyframes=quick, tiles=cfg["tiles"])
    if stop():
        raise Stopped
    raw, used, thoughts, chances = _chat(url, {
        "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                     {"role": "user", "content": message}],
        "temperature": TEMPERATURE,
        "max_tokens": MAX_ANSWER_TOKENS,
        "response_format": {"type": "json_object"},
    }, watch)
    if stop():
        raise Stopped
    if scores_only and early:
        raw = json.dumps({"scores": early["scores"], "evidence": [], "summary": ""})
    result = validate_result(raw, duration)
    if not result["valid"]:
        raise ModelError(f"The local model did not return usable scores: {raw[:200]!r}")
    if scores_only:  # no evidence was asked for, so its absence is not a problem
        result["warnings"] = [w for w in result["warnings"] if not w.endswith("with no evidence")]
    return {
        "reel": path.stem,
        "method": "local_grounded" if grounded else "local",
        **result,
        "model": MODEL,
        "fps": round(frame_rate(cfg["fps"], duration, max_frames), 3),
        "thinking": cfg["thinking"],
        "tiles": cfg["tiles"],
        "image_tokens": cfg["image_tokens"],
        "scores_only": scores_only,
        "quick": quick,
        "confidence": _confidence(chances),
        "config_id": config_id(**cfg, grounded=grounded, scores_only=scores_only, quick=quick),
        "measured": found,
        "duration": round(duration, 2),
        "scores_seconds": round(early["seconds"], 2) if early else None,
        "seconds": round(time.monotonic() - started, 2),
        "tokens": used,
        "raw_output": raw,
        "thoughts": thoughts,
    }


def _first_scores(text):
    """The scores object, once the model has written all of it. Otherwise None."""
    match = re.search(r'"scores"\s*:\s*(\{[^{}]*\})', text)
    if not match:
        return None
    try:
        scores = json.loads(match[1])
    except ValueError:
        return None
    return scores if all(c in scores for c in CATEGORY_IDS) else None


def _confidence(chances):
    """{category: probability of the score the model wrote}, from (text before, token, probability)."""
    found = {}
    for before, token, chance in chances:
        match = re.search(r'"(\w+)"\s*:\s*$', before)
        if match and match[1] in CATEGORY_IDS and match[1] not in found and token.strip() in ("0", "1", "2", "3"):
            found[match[1]] = round(chance, 4)
    return found


def analyze_cascade(video, url):
    """Quick look first. If the model wasn't sure of every score, do the full run as well."""
    quick = analyze_local(video, url, quick=True)
    sure = len(quick["confidence"]) == len(CATEGORY_IDS) and min(quick["confidence"].values()) >= SURE
    if sure:
        result = {**quick, "stage": "quick"}
    else:
        full = analyze_local(video, url)
        result = {**full, "stage": "full", "seconds": round(quick["seconds"] + full["seconds"], 2),
                  "quick_scores": quick["scores"], "confidence": quick["confidence"]}
    cfg = settings()
    return {**result, "method": "local_cascade",
            "config_id": config_id(**cfg) + f"-cascade{QUICK_FRAMES}k-{SURE}"}


def _chat(url, body, watch):
    """Stream one answer. watch(text so far) can return True to stop early.
    Returns (answer text, token counts, thinking text, [(text before, token, probability)])."""
    text, thoughts, used, chances = "", "", {}, []
    try:
        with httpx2.stream("POST", f"{url}/v1/chat/completions", timeout=ANSWER_TIMEOUT_SECONDS,
                           json={**body, "stream": True, "stream_options": {"include_usage": True},
                                 "logprobs": True, "top_logprobs": 4}) as response:  # without top_logprobs every chance reads 1.0
            if response.status_code != 200:
                raise ModelError(f"The local model refused the reel: {response.read()[:300]!r}")
            for line in response.iter_lines():
                if not line.startswith("data: ") or line == "data: [DONE]":
                    continue
                chunk = json.loads(line[6:])
                used = chunk.get("usage") or used
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    thoughts += delta.get("reasoning_content") or ""
                    before = text
                    for item in (choice.get("logprobs") or {}).get("content") or []:
                        chances.append((before, item["token"], math.exp(item["logprob"])))
                        before += item["token"]
                    text += delta.get("content") or ""
                if watch(text):
                    break  # closing the connection makes llama.cpp stop writing
    except httpx2.TransportError as error:
        raise ModelError("The local model stopped answering.") from error
    tokens = {"input": used.get("prompt_tokens"), "output": used.get("completion_tokens"),
              "total": used.get("total_tokens")}
    return text, tokens, thoughts, chances


def find_reels(sources):
    reels = []
    for source in sources:
        reels += sorted(source.iterdir()) if source.is_dir() else [source]
    return [r for r in reels if r.suffix.lower() in MIME_TYPES]


def run(reels, out, runs=1, grounded=False, scores_only=False, cascade=False, quick=False):
    """Score every reel that has no saved result yet. Returns how many failed."""
    if (cascade or quick) and (grounded or scores_only or cascade and quick):
        raise ValueError("--cascade and --quick can't be combined with each other, --grounded or --scores-only")
    cfg = settings()
    wanted = config_id(**cfg, grounded=grounded, scores_only=scores_only or quick, quick=quick)
    if cascade:
        wanted = config_id(**cfg) + f"-cascade{QUICK_FRAMES}k-{SURE}"
    out.mkdir(parents=True, exist_ok=True)
    todo = [(reel, n, out / f"{reel.stem}.run{n}.json") for reel in reels for n in range(1, runs + 1)]
    waiting = [job for job in todo if not _is_cached(job[2], wanted)]
    tiled = f", {cfg['tiles']} frames to a picture, {cfg['image_tokens']} tokens each" if cfg["tiles"] > 1 else ""
    print(f"{len(reels)} reels, {runs} run(s), {cfg['fps']:g} fps, thinking {cfg['thinking']}"
          f"{', GROUNDED' if grounded else ''}{', scores only' if scores_only else ''}"
          f"{', CASCADE' if cascade else ''}{tiled}{', QUICK' if quick else ''}, config {wanted}, {len(todo) - len(waiting)} already done")
    if not waiting:
        return 0
    failed = 0
    with running_server(cfg["thinking"], cfg["image_tokens"]) as url:
        for reel, n, target in waiting:
            try:
                result = (analyze_cascade(reel, url) if cascade
                          else analyze_local(reel, url, grounded, scores_only, quick))
                _save(target, {**result, "run": n})
            except Exception as error:  # one bad reel must not stop the batch
                failed += 1
                print(f"{reel.stem} run {n}: FAILED: {error}", flush=True)
                continue
            scores = "  ".join(f"{c}={s}" for c, s in zip(CATEGORY_IDS, score_vector(result)))
            sure = min(result["confidence"].values(), default=0)
            print(f"{reel.stem} run {n}: {scores}  (scores after {result['scores_seconds']:.1f}s, "
                  f"done after {result['seconds']:.1f}s, least sure {sure:.2f}"
                  + (f", {result['stage']} look" if cascade else "") + ")", flush=True)
    return failed


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # Windows consoles choke on emoji otherwise
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Score reels with an open model on this computer.")
    parser.add_argument("sources", type=Path, nargs="+", help="reels, or folders of reels")
    parser.add_argument("--out", type=Path, required=True, help="folder for result files")
    parser.add_argument("--runs", type=_positive, default=1, help="repeat each reel N times")
    parser.add_argument("--grounded", action="store_true",
                        help="also give the model the cuts and sound changes ffmpeg measured")
    parser.add_argument("--scores-only", action="store_true",
                        help="stop once the scores are written: faster, but no evidence or summary")
    parser.add_argument("--cascade", action="store_true",
                        help=f"quick look with {QUICK_FRAMES} frames, full run only if unsure")
    parser.add_argument("--quick", action="store_true",
                        help="only the cascade's quick look, to choose SURE with check_cascade.py")
    args = parser.parse_args(argv)
    for source in args.sources:
        if not source.exists():
            parser.error(f"{source} does not exist")
    try:
        return 1 if run(find_reels(args.sources), args.out, args.runs, args.grounded, args.scores_only, args.cascade, args.quick) else 0
    except (ValueError, RuntimeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
