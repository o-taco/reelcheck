"""Try the ZERO-SHOT method in the real website, on your own computer. Not for the Render server.

    .venv/bin/python serve.py [--calibration out/calibration.json]
    then open http://localhost:7860

It serves docs/ unchanged and answers the /info and /analyze the website calls (the page talks to
localhost:7860 whenever it is opened from localhost). The Text tab runs the zero-shot pipeline here.
Every other tab (Direct, Grounded, Local, the quick look) is passed on to the real Render server, so
it works and costs exactly what it does on the real website: those call Gemini or the Gemma laptop.
Over SSH: ssh -L 7860:localhost:7860 <this machine>, then open http://localhost:7860 locally.
"""
import argparse
import json
import os
import tempfile
import threading
import time
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, StreamingResponse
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


def run_zeroshot(path):
    """Score one saved reel with the zero-shot pipeline. Returns the public result."""
    started = time.time()
    with LOCK:
        try:
            rec = transcribe.transcribe(str(path), os.path.join(path.parent, "cache"))
        except Exception as error:
            print("transcribe failed:", repr(error))
            raise HTTPException(400, "Could not read this video.") from error
        if rec["video"]["duration"] > MAX_SECONDS:
            raise HTTPException(400, f"This video is longer than {MAX_SECONDS} seconds.")
        row = score.score_records([rec])[0]
    scores = classify.combine(row["components"], CFG["recipe"])
    result = rr.to_result(row, rec, scores, CFG, rr.config_id(CFG, True, "auto"), time.time() - started)
    print(f"text tab -> zeroshot: {result['scores']} in {result['seconds']:.1f}s")
    # The page labels results by method, and this one came from its Text tab
    return {**{k: result[k] for k in PUBLIC_KEYS if k in result}, "method": "text", "model": "zero-shot, no LLM"}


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
    if form.get("method") != "text":
        return await forward(request, body)
    file = form.get("file")
    if file is None or not hasattr(file, "read"):
        raise HTTPException(400, "Text needs the video file. Upload the reel, or switch to Direct.")
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in TYPES:
        raise HTTPException(400, f"Unsupported file type. Use {', '.join(TYPES)}.")
    if len(body) > MAX_MB * 1_000_000:
        raise HTTPException(413, f"This file is too big. The limit is {MAX_MB} MB.")
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / f"reel{suffix}"
        path.write_bytes(await file.read())
        return await run_in_threadpool(run_zeroshot, path)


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
    uvicorn.run(app, host="127.0.0.1", port=a.port)   # localhost only; reach it through SSH
