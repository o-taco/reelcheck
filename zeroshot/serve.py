"""Try the ZERO-SHOT method in the real website, on your own computer. Not for the Render server.

    .venv/bin/python serve.py [--calibration out/calibration.json]
    then open http://localhost:7860

It serves docs/ unchanged and answers the /info and /analyze the website calls (the page talks to
localhost:7860 whenever it is opened from localhost). The Text tab runs the zero-shot pipeline here.
Every other tab (Direct, Grounded, Local, the quick look) is passed on to the real Render server, so
it works and costs exactly what it does on the real website: those call Gemini or the Gemma laptop.
Over SSH: ssh -L 7860:localhost:7860 <this machine>, then open http://localhost:7860 locally.

The extension's Zero-shot button calls this too (127.0.0.1:7860, method=text). Its Auto mode sends a reel
each time you scroll, so "newest wins" like local_server.py: a newer reel from the same X-Visitor stops the
older one before it starts (or between its two steps), with error 409.

For Render (the website's and the phone's Zero-shot, and the extension on other computers): with LOCAL_SECRET
in the repo's .env, a second server listens on 127.0.0.1:7862 with only /health and /analyze, behind the same
password as local_server.py, answering in lines of JSON like it. The tunnel sends https://<laptop>/zeroshot here:
    tailscale funnel --bg --set-path /zeroshot http://127.0.0.1:7862
"""
import argparse
import hmac
import itertools
import json
import os
import tempfile
import threading
import time
from pathlib import Path

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

import classify
import reelcheck_results as rr
import score
import transcribe

ROOT = Path(__file__).resolve().parent.parent
SERVER_URL = "https://reelcheck-zaxn.onrender.com"   # the real server, same as docs/index.html
MAX_MB = 100
MAX_SECONDS = 180
TYPES = (".mp4", ".mov", ".webm", ".mkv")
PUBLIC_KEYS = ("method", "scores", "evidence", "summary", "warnings", "model", "config_id", "duration", "seconds")

app = FastAPI(title="ReelCheck local")
CFG = dict(classify.DEFAULT)
LOCK = threading.Lock()          # one reel at a time: the models already use every core
TUNNEL_PORT = 7862
STOPPED = "Stopped: a newer reel came in."
newest = {}                      # visitor -> their newest reel's number, like local_server.py
numbers = itertools.count()


class Stopped(Exception):
    """The same visitor sent a newer reel, so this one isn't wanted any more."""


def newest_wins(visitor):
    """A stop() for this reel: True once the same visitor has sent a newer one. No visitor: never."""
    number = next(numbers)
    if visitor:
        newest[visitor] = number
    return lambda: bool(visitor) and newest.get(visitor) != number


def run_zeroshot(path, stop=lambda: False):
    """Score one saved reel with the zero-shot pipeline. Returns the public result (without a method)."""
    started = time.time()
    with LOCK:
        if stop():  # it waited its turn, and the visitor scrolled on meanwhile
            raise Stopped
        try:
            rec = transcribe.transcribe(str(path), os.path.join(path.parent, "cache"))
        except Exception as error:
            print("transcribe failed:", repr(error))
            raise HTTPException(400, "Could not read this video.") from error
        if rec["video"]["duration"] > MAX_SECONDS:
            raise HTTPException(400, f"This video is longer than {MAX_SECONDS} seconds.")
        if stop():
            raise Stopped
        row = score.score_records([rec])[0]
    scores = classify.combine(row["components"], CFG["recipe"])
    result = rr.to_result(row, rec, scores, CFG, rr.config_id(CFG, True, "auto"), time.time() - started)
    print(f"zeroshot: {result['scores']} in {result['seconds']:.1f}s")
    return {**{k: result[k] for k in PUBLIC_KEYS if k in result}, "model": "zero-shot, no LLM"}


async def read_reel(form, body):
    """The uploaded reel, saved in a new folder. Gives back (folder, path); the caller removes the folder."""
    file = form.get("file")
    if file is None or not hasattr(file, "read"):
        raise HTTPException(400, "Zero-shot needs the video file. Upload the reel, or switch to Direct.")
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in TYPES:
        raise HTTPException(400, f"Unsupported file type. Use {', '.join(TYPES)}.")
    if len(body) > MAX_MB * 1_000_000:
        raise HTTPException(413, f"This file is too big. The limit is {MAX_MB} MB.")
    folder = tempfile.TemporaryDirectory()
    path = Path(folder.name) / f"reel{suffix}"
    path.write_bytes(await file.read())
    return folder, path


@app.get("/health")
@app.get("/info")  # the page asks /info (ad blockers block /health)
async def info():
    """Render's answer (so Local shows on or off as it really is), or a stand-in if it's asleep."""
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            return (await client.get(f"{SERVER_URL}/info")).json()
    except (httpx.HTTPError, ValueError):
        return {"status": "ok", "your_ip": "local", "local": False,
                "limits": {"upload_mb": 50, "video_seconds": MAX_SECONDS, "reels_per_day": 30}}


@app.get("/zeroshot")
async def alive():
    """The extension asks this to know whether its Zero-shot button works (serve.py is running)."""
    return {"status": "ok"}


@app.post("/analyze")
async def analyze(request: Request):
    body = await request.body()
    form = await request.form()
    method = form.get("method")
    if method not in ("text", "zeroshot"):  # the Text tab, or the Zero-shot button: both run here
        return await forward(request, body)
    stop = newest_wins(request.headers.get("x-visitor"))
    folder, path = await read_reel(form, body)
    with folder:
        try:
            result = await run_in_threadpool(run_zeroshot, path, stop)
        except Stopped:
            raise HTTPException(409, STOPPED) from None
    # The page labels results by the button that asked
    return {**result, "method": method}


async def forward(request, body):
    """Every other method goes to the real server, as if the page had sent it there itself.
    Local's answer comes in lines as it goes, so it is passed on piece by piece."""
    client = httpx.AsyncClient(timeout=httpx.Timeout(10, read=300))
    try:
        upstream = await client.send(client.build_request(
            "POST", f"{SERVER_URL}/analyze", content=body,
            headers={"content-type": request.headers["content-type"]}), stream=True)
    except httpx.HTTPError:
        await client.aclose()
        return JSONResponse({"detail": "Can't reach the server. It may be waking up, so wait a minute and try again."}, 502)

    async def pieces():
        try:
            async for chunk in upstream.aiter_bytes():   # decoded: Render may gzip it
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(pieces(), status_code=upstream.status_code,
                             media_type=upstream.headers.get("content-type"))


# ---------- for Render, through the tunnel ----------
# Only these two routes, only with the password. Answers in lines of JSON, like local_server.py, so Render
# passes them on the same way: {"result": ...} or {"error": status, "detail": ...}.
tunnel = FastAPI(title="ReelCheck zero-shot, for Render")


def local_secret():
    """LOCAL_SECRET from the environment or the repo's .env (this venv has no python-dotenv)."""
    if os.getenv("LOCAL_SECRET"):
        return os.getenv("LOCAL_SECRET")
    env = ROOT / ".env"
    for line in env.read_text(encoding="utf-8").splitlines() if env.exists() else []:
        key, _, value = line.partition("=")
        if key.strip() == "LOCAL_SECRET":
            return value.strip().strip('"').strip("'")
    return ""


def check_password(authorization):
    expected = f"Bearer {local_secret()}"
    if not local_secret() or not hmac.compare_digest((authorization or "").encode(), expected.encode()):
        raise HTTPException(401, "Wrong password.")


@tunnel.get("/health")
@tunnel.get("/zeroshot/health")  # in case the tunnel passes its /zeroshot path on
def tunnel_health(authorization: str | None = Header(None)):
    check_password(authorization)
    return {"status": "ok"}


@tunnel.post("/analyze")
@tunnel.post("/zeroshot/analyze")
async def tunnel_analyze(request: Request, authorization: str | None = Header(None)):
    check_password(authorization)
    stop = newest_wins(request.headers.get("x-visitor"))
    body = await request.body()
    folder, path = await read_reel(await request.form(), body)
    with folder:
        try:
            line = {"result": {**await run_in_threadpool(run_zeroshot, path, stop), "method": "zeroshot"}}
        except Stopped:
            line = {"error": 409, "detail": STOPPED}
        except HTTPException:
            raise
        except Exception as error:
            print(f"Crashed: {error!r}", flush=True)
            line = {"error": 500, "detail": "Zero-shot crashed on this reel."}
    return Response(json.dumps(line) + "\n", media_type="application/x-ndjson")


# The website itself (index.html, fonts). Mounted after the API routes, so they win.
app.mount("/", StaticFiles(directory=ROOT / "docs", html=True), name="site")


def warm_up():
    """Load every model before the first upload, so the first reel isn't 10 s slower."""
    import models
    models.load_whisper(); models.load_vad(); models.load_emotion(); models.load_clap()
    models.load_propaganda(); models.load_meme_persuasion(); models.load_nli()
    models.load_demucs(); models.load_ocr()
    print("models loaded")


if __name__ == "__main__":
    import uvicorn
    ap = argparse.ArgumentParser()
    ap.add_argument("--calibration", help="thresholds from evaluate.py (default: 0.5 for everything)")
    ap.add_argument("--port", type=int, default=7860)
    a = ap.parse_args()
    if a.calibration:
        CFG.update(json.load(open(a.calibration)))
    else:
        print("No --calibration: every threshold is 0.5, so scores are uncalibrated.")
    warm_up()
    if local_secret():  # 127.0.0.1 only: the tunnel connects from this computer
        threading.Thread(target=uvicorn.run, args=(tunnel,), daemon=True,
                         kwargs={"host": "127.0.0.1", "port": TUNNEL_PORT, "log_level": "warning"}).start()
        print(f"Render can reach Zero-shot through the tunnel (port {TUNNEL_PORT}).")
    else:
        print("No LOCAL_SECRET in .env: Zero-shot works only on this computer, not through Render.")
    uvicorn.run(app, host="127.0.0.1", port=a.port)   # localhost only; reach it through SSH
