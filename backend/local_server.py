"""Runs on the laptop: lets the website use the LOCAL method while this window is open.

    python local_server.py                       Gemma loads, then reels can come in on port 7861
    models/cloudflared.exe tunnel --url http://127.0.0.1:7861     in a second window: a public address

The website never talks to this directly. Render forwards a reel here only when a visitor picks
"Local", and sends LOCAL_SECRET along. Anything without that password is refused, so the public
address is no use to anyone else. One reel at a time: the laptop has one graphics card.

The answer comes in lines of JSON, as it happens: {"scores": ..., "seconds": ...} as soon as Gemma has
written the scores, then {"result": ...} at the end, or {"error": status, "detail": ...} if it failed.
"""
import hmac
import json
import os
import queue
import shutil
import sys
import tempfile
import threading
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import StreamingResponse

import local_mllm
from direct_mllm import ModelError
from video import MIME_TYPES, BadVideo

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
PORT = 7861
MAX_UPLOAD_BYTES = 50_000_000
WAIT_SECONDS = 60  # if another reel is still being scored after this, say we're busy
PRIVATE = ("raw_output", "thoughts")  # never sent back, like on Render

model = {}  # the llama.cpp address, once it has loaded
one_at_a_time = threading.Lock()


@asynccontextmanager
async def lifespan(app):
    if not os.getenv("LOCAL_SECRET"):
        sys.exit("Set LOCAL_SECRET in .env first (README.md, 'The local method on the website').")
    with local_mllm.running_server(local_mllm.settings()["thinking"]) as url:
        model["url"] = url
        print(f"Gemma is ready. Reels can come in on http://127.0.0.1:{PORT}", flush=True)
        yield
    model.clear()


app = FastAPI(title="ReelCheck local model", lifespan=lifespan)


def check_password(authorization):
    expected = f"Bearer {os.getenv('LOCAL_SECRET', '')}"
    if not hmac.compare_digest((authorization or "").encode(), expected.encode()):
        raise HTTPException(401, "Wrong password.")


@app.get("/health")
def health(authorization: str | None = Header(None)):
    check_password(authorization)
    return {"status": "ok" if model else "loading"}


@app.post("/analyze")
def analyze(file: UploadFile = File(...), authorization: str | None = Header(None)):
    check_password(authorization)
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in MIME_TYPES:
        raise HTTPException(400, f"Unsupported file type. Use {', '.join(MIME_TYPES)}.")
    folder = Path(tempfile.mkdtemp())
    path = folder / f"reel{suffix}"
    try:
        with path.open("wb") as out:
            while chunk := file.file.read(1024 * 1024):
                out.write(chunk)
                if out.tell() > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, "This file is too big.")
        if not one_at_a_time.acquire(timeout=WAIT_SECONDS):
            raise HTTPException(503, "The local model is busy with another reel. Try again in a minute.")
    except HTTPException:
        shutil.rmtree(folder, ignore_errors=True)
        raise

    lines = queue.Queue()

    def work():  # in its own thread, so the scores can be sent while Gemma writes the evidence
        try:
            result = local_mllm.analyze_local(
                path, model["url"], on_scores=lambda scores, seconds: lines.put(
                    {"scores": scores, "seconds": round(seconds, 2), "model": local_mllm.MODEL}))
            lines.put({"result": {key: value for key, value in result.items() if key not in PRIVATE}})
        except BadVideo as error:
            lines.put({"error": 400, "detail": str(error)})
        except ModelError as error:
            lines.put({"error": 502, "detail": str(error)})
        except Exception as error:
            print(f"Crashed: {error!r}", flush=True)
            lines.put({"error": 500, "detail": "The local model crashed on this reel."})
        finally:
            one_at_a_time.release()
            shutil.rmtree(folder, ignore_errors=True)
            lines.put(None)

    threading.Thread(target=work, daemon=True).start()

    def stream():
        while (line := lines.get()) is not None:
            yield json.dumps(line) + "\n"

    return StreamingResponse(stream(), media_type="application/x-ndjson")


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=PORT)  # only this computer; the tunnel connects from here
