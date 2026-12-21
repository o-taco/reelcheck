"""LOCAL method: an open model (Gemma 4 E4B) scores the reel on this computer. No API, no quota.

    python local_mllm.py ../reels --out results/local [--runs N]      a folder of reels
    python local_mllm.py ../reels/short02.mp4 ../reels/short04.mp4 --out results/local
    python local_mllm.py ../reels --out results/local_grounded --grounded   with ffmpeg's list of cuts

Settings (each one changes config_id, so old results are never mixed with new ones):
    LOCAL_FPS        frames per second, default 2 (never more than 60 frames in all)
    LOCAL_THINKING   "off" (default) or "on", which lets the model think before it answers. On 6 unlabeled
                     Shorts, thinking took 3 times as long and scored jokes as exaggeration.

It asks the same question as DIRECT, but Gemma can't open a video file. So ffmpeg turns the reel
into still frames and pieces of sound, and llama.cpp runs the model on them. This script starts
llama.cpp and stops it again at the end. README.md says what to download into models/.
"""
import argparse
import base64
import hashlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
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
FRAME_HEIGHT = 768
FRAME_TOKENS = 140  # how much detail the model keeps from each frame
AUDIO_SECONDS = 30
CONTEXT_TOKENS = 20480
MAX_ANSWER_TOKENS = 6000  # thinking counts too
TEMPERATURE = 0

INTRO = "Here are frames from the reel, each with its time, then the reel's sound."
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
    return {"fps": fps, "thinking": thinking}


def config_id(fps, thinking, grounded=False):
    """Short hash of everything that affects the scores. Used as the cache key."""
    key = [MODEL, MMPROJ, fps, thinking, MAX_FRAMES, FRAME_HEIGHT, FRAME_TOKENS, AUDIO_SECONDS,
           MAX_ANSWER_TOKENS, TEMPERATURE, INTRO, SYSTEM_PROMPT, USER_PROMPT]
    key += [measure.SETTINGS] if grounded else []
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()[:12]


def frame_rate(fps, duration):
    return min(fps, MAX_FRAMES / duration)


def _ffmpeg(*arguments):
    done = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", *map(str, arguments)],
                          capture_output=True, timeout=300)
    if done.returncode != 0:
        raise BadVideo("ffmpeg could not read this video.")


def _has_sound(path):
    done = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries",
                           "stream=index", "-of", "csv=p=0", str(path)],
                          capture_output=True, timeout=30)
    return bool(done.stdout.strip())


def build_message(path, duration, fps, found=None):
    """The reel as a list of parts: frames with their times, then sound, then the question.
    found is what measure.py measured, for --grounded."""
    def data(file):
        return base64.b64encode(file.read_bytes()).decode()

    def text(words):
        return {"type": "text", "text": words}

    fps = frame_rate(fps, duration)
    parts = [text(INTRO)]
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        _ffmpeg("-i", path, "-vf", f"fps={fps},scale=-2:{FRAME_HEIGHT}", "-frames:v", MAX_FRAMES,
                "-q:v", 3, folder / "%04d.jpg")
        for number, frame in enumerate(sorted(folder.glob("*.jpg"))):
            parts += [text(f"{number / fps:.1f} s:"),
                      {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data(frame)}"}}]
        if _has_sound(path):
            start = 0
            while duration - start > 0.1:
                end = min(start + AUDIO_SECONDS, duration)
                piece = folder / f"{start}.wav"
                _ffmpeg("-ss", start, "-t", AUDIO_SECONDS, "-i", path, "-vn", "-ac", 1, "-ar", 16000, piece)
                parts += [text(f"Sound from {start} to {end:.1f} s:"),
                          {"type": "input_audio", "input_audio": {"data": data(piece), "format": "wav"}}]
                start += AUDIO_SECONDS
        else:
            parts.append(text("This reel has no sound."))
    question = USER_PROMPT.format(duration=duration)
    parts.append(text(question + ("\n\n" + measure.as_prompt(found) if found else "")))
    return parts


@contextmanager
def running_server(thinking="off"):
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
             "--image-min-tokens", str(FRAME_TOKENS), "--image-max-tokens", str(FRAME_TOKENS)],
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


def analyze_local(video, url, grounded=False):
    """Score one reel with the model at url. Raises BadVideo or ModelError.

    grounded=True also gives the model the cuts, loudness jumps and silences that ffmpeg
    measured, with the same words GROUNDED gives Gemini (see measure.py).
    """
    cfg = settings()
    path = Path(video)
    duration = probe_duration(path)
    started = time.monotonic()
    found = measure.measure(path) if grounded else None
    try:
        response = httpx2.post(f"{url}/v1/chat/completions", timeout=ANSWER_TIMEOUT_SECONDS, json={
            "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                         {"role": "user", "content": build_message(path, duration, cfg["fps"], found)}],
            "temperature": TEMPERATURE,
            "max_tokens": MAX_ANSWER_TOKENS,
            "response_format": {"type": "json_object"},
        })
    except httpx2.TransportError as error:
        raise ModelError("The local model stopped answering.") from error
    if response.status_code != 200:
        raise ModelError(f"The local model refused the reel: {response.text[:300]}")
    answer = response.json()
    message = answer["choices"][0]["message"]
    raw = message.get("content") or ""
    result = validate_result(raw, duration)
    if not result["valid"]:
        raise ModelError(f"The local model did not return usable scores: {raw[:200]!r}")
    used = answer["usage"]
    return {
        "reel": path.stem,
        "method": "local_grounded" if grounded else "local",
        **result,
        "model": MODEL,
        "fps": round(frame_rate(cfg["fps"], duration), 3),
        "thinking": cfg["thinking"],
        "config_id": config_id(cfg["fps"], cfg["thinking"], grounded),
        "measured": found,
        "duration": round(duration, 2),
        "seconds": round(time.monotonic() - started, 2),
        "tokens": {"input": used["prompt_tokens"], "output": used["completion_tokens"],
                   "total": used["total_tokens"]},
        "raw_output": raw,
        "thoughts": message.get("reasoning_content") or "",
    }


def find_reels(sources):
    reels = []
    for source in sources:
        reels += sorted(source.iterdir()) if source.is_dir() else [source]
    return [r for r in reels if r.suffix.lower() in MIME_TYPES]


def run(reels, out, runs=1, grounded=False):
    """Score every reel that has no saved result yet. Returns how many failed."""
    cfg = settings()
    wanted = config_id(cfg["fps"], cfg["thinking"], grounded)
    out.mkdir(parents=True, exist_ok=True)
    todo = [(reel, n, out / f"{reel.stem}.run{n}.json") for reel in reels for n in range(1, runs + 1)]
    waiting = [job for job in todo if not _is_cached(job[2], wanted)]
    print(f"{len(reels)} reels, {runs} run(s), {cfg['fps']:g} fps, thinking {cfg['thinking']}"
          f"{', GROUNDED' if grounded else ''}, config {wanted}, {len(todo) - len(waiting)} already done")
    if not waiting:
        return 0
    failed = 0
    with running_server(cfg["thinking"]) as url:
        for reel, n, target in waiting:
            try:
                result = analyze_local(reel, url, grounded)
                _save(target, {**result, "run": n})
            except Exception as error:  # one bad reel must not stop the batch
                failed += 1
                print(f"{reel.stem} run {n}: FAILED: {error}", flush=True)
                continue
            scores = "  ".join(f"{c}={s}" for c, s in zip(CATEGORY_IDS, score_vector(result)))
            print(f"{reel.stem} run {n}: {scores}  ({result['seconds']:.0f}s, "
                  f"{result['tokens']['input']:,} tokens in)", flush=True)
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
    args = parser.parse_args(argv)
    for source in args.sources:
        if not source.exists():
            parser.error(f"{source} does not exist")
    try:
        return 1 if run(find_reels(args.sources), args.out, args.runs, args.grounded) else 0
    except (ValueError, RuntimeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
