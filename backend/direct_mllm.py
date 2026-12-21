"""DIRECT method: one multimodal model watches and listens to the whole reel.

    python direct_mllm.py reel.mp4                                 print JSON
    python direct_mllm.py reels/ --out results/direct [--runs N]   one JSON per reel and run
    python direct_mllm.py reels/ --out results/direct_noaudio --no-audio   experiment: video only
    python direct_mllm.py reels/ --out results/grounded --grounded         GROUNDED method: ffmpeg
                                        measures the cuts and sound first, and Gemini gets the list
"""
import argparse
import hashlib
import json
import os
import queue
import random
import subprocess
import tempfile
import sys
import threading
import time
from pathlib import Path

import httpx2  # the web library google-genai uses, so its errors are the ones to catch
from dotenv import load_dotenv
from google import genai
from google.genai import errors, types

import measure
from rubric import (CATEGORY_IDS, OUTPUT_FORMAT, SCORING_RULES, rubric_text,
                    score_vector, validate_result)
from video import MIME_TYPES, BadVideo, probe_duration
from youtube import watch_url

SYSTEM_PROMPT = f"""\
You rate persuasion and bias techniques in short-form videos. Watch the whole reel and
listen to its audio (speech, music and sound effects) before you score it.

{rubric_text()}

{SCORING_RULES}

{OUTPUT_FORMAT}"""
USER_PROMPT = "This reel is {duration:.1f} seconds long. Score it."

# Google has deprecated this for recent Gemini models and may ignore it, so measure
# repeatability with --runs N and compare.py --consistency instead of assuming it.
TEMPERATURE = 0

MAX_ATTEMPTS = 4
HEDGE_SECONDS = 15  # with a backup model: how long the main one gets before the race starts
BACKOFF_SECONDS = 2
REQUEST_TIMEOUT_SECONDS = 120
FILE_POLL_SECONDS = 2
FILE_TIMEOUT_SECONDS = 120


class ModelError(RuntimeError):
    """The model call failed for good. The message is safe to show users."""


class ModelBusy(ModelError):
    """Every try hit an overload, a rate limit or a network problem. Another model may work."""


def settings():
    """Read at call time so .env files and tests can change them."""
    fps = float(os.getenv("DIRECT_FPS") or 4)
    if not 0 < fps <= 24:
        raise ValueError("DIRECT_FPS must be above 0 and at most 24")
    # How much the model thinks before answering. Empty = the model's default (medium).
    # "low" is much faster but may score worse, so keep research runs on one setting.
    thinking = (os.getenv("DIRECT_THINKING") or "").strip().lower() or None
    if thinking not in (None, "low", "medium", "high"):
        raise ValueError("DIRECT_THINKING must be low, medium or high")
    return {
        "model": os.getenv("DIRECT_MODEL") or "gemini-3.8-flash",
        "fps": fps,
        "thinking": thinking,
        # Google's limit is 20 MB per request AFTER base64, which adds a third.
        "inline_max_bytes": float(os.getenv("DIRECT_INLINE_MAX_MB") or 14) * 1_000_000,
    }


def config_id(model, fps, audio=True, thinking=None, grounded=False):
    """Short hash of everything that affects the scores. Used as the cache key."""
    extra = ([] if audio else ["no audio"]) + ([f"thinking {thinking}"] if thinking else [])
    extra += [measure.SETTINGS] if grounded else []
    key = json.dumps([model, fps, SYSTEM_PROMPT, USER_PROMPT] + extra)
    return hashlib.sha256(key.encode()).hexdigest()[:12]


def make_client():
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        raise ModelError("GEMINI_API_KEY is not set.")
    return genai.Client(
        api_key=key,
        http_options=types.HttpOptions(timeout=REQUEST_TIMEOUT_SECONDS * 1000),
    )


def with_retry(call, attempts=MAX_ATTEMPTS):
    """Run call(), retrying 429s, 5xxs and network drops with exponential backoff."""
    for attempt in range(1, attempts + 1):
        try:
            return call()
        except errors.APIError as error:
            code = error.code or 0
            if code != 429 and code < 500:
                _log(f"Gemini rejected the request: {error}")
                raise ModelError(f"The model rejected the request (error {code}).") from error
            problem = error
            message = ("The model is over its rate limit or quota. Try again later." if code == 429
                       else "Google's AI is overloaded right now. Try again in a few minutes.")
        except httpx2.TransportError as error:
            problem, message = error, "Could not reach the model. Try again later."
        if attempt == attempts:
            _log(f"Giving up after {attempt} attempts: {problem}")
            raise ModelBusy(message) from problem
        wait = BACKOFF_SECONDS * 2 ** (attempt - 1) + random.random()
        _log(f"{type(problem).__name__} {getattr(problem, 'code', '')}, retrying in {wait:.0f}s")
        time.sleep(wait)


def analyze_direct(video, client=None, audio=True, fallback=None, grounded=False, model=None,
                   thinking=None):
    """Score one reel. Raises BadVideo or ModelError.

    audio=False is an experiment: the model gets the same prompt but a silent copy
    of the video, which shows how much each score depends on the sound.

    grounded=True is the GROUNDED method: same prompt, plus a list of the cuts, loudness
    jumps and silences that ffmpeg measured (see measure.py).

    fallback is a second model to race when the main one is slow or busy. Only the website
    sets it: research runs must all use the same model, or the comparison is unfair.

    model and thinking override DIRECT_MODEL and DIRECT_THINKING. The website uses them for
    the quick look.
    """
    if grounded and not audio:
        raise ValueError("--grounded describes the sound, so it can't be combined with --no-audio")
    path = Path(video)
    mime = MIME_TYPES.get(path.suffix.lower())
    if mime is None:
        raise BadVideo(f"Unsupported file type. Use {', '.join(MIME_TYPES)}.")
    duration = probe_duration(path)
    if audio:
        return _analyze(path, path, mime, duration, client, audio, fallback, grounded, model, thinking)
    with tempfile.TemporaryDirectory() as folder:
        silent = _without_audio(path, Path(folder))
        return _analyze(path, silent, mime, duration, client, audio, fallback, grounded, model, thinking)


def analyze_short(video_id, seconds, client=None, fallback=None, model=None, thinking=None):
    """DIRECT for a YouTube Short: Google opens the link, so there is no file. Website only."""
    return _analyze(Path(video_id), None, None, seconds, client, True, fallback, False, model, thinking)


def _without_audio(path, folder):
    """A copy of the video with the sound track removed (the picture is not re-encoded)."""
    silent = folder / f"silent{path.suffix.lower()}"
    done = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v", "-c", "copy",
                           str(silent)], capture_output=True, timeout=120)
    if done.returncode != 0:
        raise BadVideo("Could not remove the sound from this video.")
    return silent


def _analyze(original, path, mime, duration, client, audio, fallback, grounded, model, thinking):
    """path is the file to send, or None for a YouTube Short (then original is its ID)."""
    cfg = settings()
    cfg["thinking"] = thinking or cfg["thinking"]
    model = model or cfg["model"]
    client = client or make_client()
    started = time.monotonic()

    uploaded = None
    steps = []  # (step, seconds), written to the server log so slow steps are easy to spot
    prompt, found = USER_PROMPT.format(duration=duration), None
    if grounded:
        found = measure.measure(path)
        prompt += "\n\n" + measure.as_prompt(found)
        steps.append(("measuring", time.monotonic() - started))
    upload_started = time.monotonic()
    if path is None:
        source = {"file_data": types.FileData(file_uri=watch_url(original.name))}
    elif path.stat().st_size <= cfg["inline_max_bytes"]:
        source = {"inline_data": types.Blob(data=path.read_bytes(), mime_type=mime)}
    else:
        uploaded = _upload(client, path, mime)
        source = {"file_data": types.FileData(file_uri=uploaded.uri, mime_type=mime)}
        steps.append(("upload to Google", time.monotonic() - upload_started))

    tokens = {"input": 0, "output": 0, "thinking": 0, "total": 0}
    try:
        contents = types.Content(role="user", parts=[
            types.Part(**source, video_metadata=types.VideoMetadata(fps=cfg["fps"])),
            types.Part(text=prompt),
        ])
        thinking = types.ThinkingConfig(thinking_level=cfg["thinking"].upper()) if cfg["thinking"] else None

        def ask(model):
            return client.models.generate_content(
                model=model,
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    temperature=TEMPERATURE,
                    response_mime_type="application/json",
                    thinking_config=thinking,
                ),
            )

        for _ in range(2):  # ask once more if the answer is unusable
            asked = time.monotonic()
            if fallback and model != fallback:
                model, response = _race(ask, model, fallback)
            else:
                response = with_retry(lambda: ask(model))
            steps.append((model, time.monotonic() - asked))
            _add_tokens(tokens, response.usage_metadata)
            raw = response.text or ""  # None when the model blocks the video
            result = validate_result(raw, duration)
            if result["valid"]:
                break
            _log(f"Unusable model output: {raw[:200]!r}")
        else:
            raise ModelError("The model did not return usable scores for this reel.")
    finally:
        if uploaded is not None:
            _delete(client, uploaded)

    seconds = time.monotonic() - started
    _log(f"{original.name}: {seconds:.0f}s total, "
         + ", ".join(f"{step} {took:.0f}s" for step, took in steps)
         + (f"; {path.stat().st_size / 1e6:.1f} MB, " if path else "; YouTube link, ")
         + f"{tokens['input']:,} tokens in, "
         + f"{tokens['thinking']:,} thinking, {tokens['output']:,} out")
    return {
        "reel": original.stem,
        "method": "grounded" if grounded else "direct" if audio else "direct_noaudio",
        **result,
        "model": model,
        "fps": cfg["fps"],
        "thinking": cfg["thinking"] or "default",
        "audio": audio,
        "config_id": config_id(model, cfg["fps"], audio, cfg["thinking"], grounded),
        "measured": found,
        "duration": round(duration, 2),
        "seconds": round(seconds, 2),
        "tokens": tokens,
        "raw_output": raw,
    }


def _race(ask, main, backup):
    """Ask main. If it is slow or busy, ask backup too, and use whichever answers first.

    An overloaded Gemini can hold a request for a minute before refusing it, so waiting
    for the refusal is too slow. This is called a hedged request. Returns (model, response).
    """
    answers = queue.Queue()

    def run(model, attempts):
        try:
            answers.put((model, with_retry(lambda: ask(model), attempts), None))
        except Exception as error:  # hand it to the waiting thread instead of losing it
            answers.put((model, None, error))

    def start(model, attempts):
        threading.Thread(target=run, args=(model, attempts), daemon=True).start()

    start(main, 1)
    waiting_for = 1
    try:
        model, response, error = answers.get(timeout=HEDGE_SECONDS)
        if error is None:
            return model, response
        if not isinstance(error, ModelBusy):
            raise error  # a real mistake: the backup would fail the same way
        waiting_for = 0
    except queue.Empty:
        pass
    _log(f"{main} is slow or busy, asking {backup} too")
    start(backup, 2)
    for _ in range(waiting_for + 1):
        model, response, error = answers.get()
        if error is None:
            return model, response
    raise error


def _upload(client, path, mime):
    """Upload through the Files API and wait until Google has processed the video."""
    def send():
        # A file handle, not a path: the SDK would send a path's name to Google,
        # and reel names are often full of emoji.
        with open(path, "rb") as handle:
            return client.files.upload(file=handle, config=types.UploadFileConfig(mime_type=mime))

    uploaded = with_retry(send)
    try:
        deadline = time.monotonic() + FILE_TIMEOUT_SECONDS
        while uploaded.state != types.FileState.ACTIVE:
            if uploaded.state == types.FileState.FAILED:
                raise ModelError("Google could not process this video.")
            if time.monotonic() > deadline:
                raise ModelError("Google took too long to process this video.")
            time.sleep(FILE_POLL_SECONDS)
            uploaded = with_retry(lambda: client.files.get(name=uploaded.name))
    except BaseException:
        _delete(client, uploaded)
        raise
    return uploaded


def _delete(client, uploaded):
    try:
        client.files.delete(name=uploaded.name)
    except Exception as error:  # not worth failing over: Google deletes it after 48 h
        _log(f"Could not delete the uploaded file: {error}")


def _add_tokens(total, usage):
    for key, field in (("input", "prompt_token_count"), ("output", "candidates_token_count"),
                       ("thinking", "thoughts_token_count"), ("total", "total_token_count")):
        total[key] += getattr(usage, field, None) or 0


def _log(message):
    print(message, file=sys.stderr)


# ---------------------------------------------------------------- command line


def run_folder(source, out, runs=1, client=None, audio=True, grounded=False):
    """Analyze every reel. Returns (done, cached, failed, total tokens)."""
    source, out = Path(source), Path(out)
    reels = [source] if source.is_file() else sorted(
        p for p in source.iterdir() if p.suffix.lower() in MIME_TYPES)
    stems = [p.stem.lower() for p in reels]
    clashes = sorted({s for s in stems if stems.count(s) > 1})
    if clashes:
        raise ValueError(f"Two reels share a name, rename one: {', '.join(clashes)}")
    cfg = settings()
    wanted = config_id(cfg["model"], cfg["fps"], audio, cfg["thinking"], grounded)
    out.mkdir(parents=True, exist_ok=True)
    kind = ", GROUNDED" if grounded else "" if audio else ", NO AUDIO"
    print(f"{len(reels)} reels, {runs} run(s), {cfg['model']} at {cfg['fps']:g} fps{kind}, config {wanted}")

    done = cached = failed = total = 0
    for reel in reels:
        for run in range(1, runs + 1):
            target = out / f"{reel.stem}.run{run}.json"
            label = f"{reel.stem} run {run}"
            if _is_cached(target, wanted):
                cached += 1
                print(f"{label}: cached")
                continue
            try:
                client = client or make_client()
                result = analyze_direct(reel, client, audio, grounded=grounded)
                _save(target, {**result, "run": run})
            except Exception as error:  # one bad reel must not stop the batch
                failed += 1
                print(f"{label}: FAILED: {error}")
                continue
            done += 1
            used = result["tokens"]["total"]
            total += used
            scores = "  ".join(f"{c}={s}" for c, s in zip(CATEGORY_IDS, score_vector(result)))
            print(f"{label}: {scores}  ({result['seconds']:.0f}s, {used:,} tokens)")
    print(f"Done: {done} analyzed, {cached} cached, {failed} failed, {total:,} tokens used")
    return done, cached, failed, total


def _is_cached(path, wanted_config):
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        return saved["config_id"] == wanted_config and saved["valid"]
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _save(path, result):
    """Write then rename, so Ctrl+C can't leave half a file behind."""
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def _positive(text):
    number = int(text)
    if number < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return number


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # Windows consoles choke on emoji otherwise
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    parser = argparse.ArgumentParser(description="Score reels with one multimodal model.")
    parser.add_argument("source", type=Path, help="a reel, or a folder of reels")
    parser.add_argument("--out", type=Path, help="folder for result files (required for a folder)")
    parser.add_argument("--runs", type=_positive, default=1, help="repeat each reel N times")
    parser.add_argument("--no-audio", dest="audio", action="store_false",
                        help="experiment: send the video without its sound")
    parser.add_argument("--grounded", action="store_true",
                        help="GROUNDED method: measure cuts and sound first and give Gemini the list")
    args = parser.parse_args(argv)
    if args.grounded and not args.audio:
        parser.error("--grounded and --no-audio can't be combined")
    if not args.source.exists():
        parser.error(f"{args.source} does not exist")
    if args.out is None and (args.source.is_dir() or args.runs > 1):
        parser.error("--out is needed for a folder or for --runs")
    try:
        if args.out is None:
            result = analyze_direct(args.source, audio=args.audio, grounded=args.grounded)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0
        failed = run_folder(args.source, args.out, args.runs, audio=args.audio, grounded=args.grounded)[2]
        return 1 if failed else 0
    except (ValueError, RuntimeError) as error:  # includes BadVideo and ModelError
        _log(f"Error: {error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
