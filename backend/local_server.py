"""Runs on the laptop: lets the website use the LOCAL method while this window is open.

    python local_server.py                       Gemma loads, then reels can come in on port 7861
    tailscale funnel --bg 7861                   once: a fixed public address (Render's LOCAL_URL)

The website never talks to this directly. Render forwards a reel here only when a visitor picks
"Local", and sends LOCAL_SECRET along. Anything without that password is refused, so the public
address is no use to anyone else. One reel at a time: the laptop has one graphics card.

Reel links: the phone's Share button (docs/share) sends an Instagram or TikTok link instead of a file. This
computer downloads it with yt-dlp, because those sites block servers like Render.

The answer comes in lines of JSON, as it happens: {"scores": ..., "seconds": ...} as soon as Gemma has
written the scores, then {"result": ...} at the end, or {"error": status, "detail": ...} if it failed.

Newest wins: Render says who sent each reel (X-Visitor, a scrambled id, not the address). When the same
visitor sends another reel, their older one stops, running or waiting (error 409). The extension's
auto-check sends a reel each time you scroll, and you only want the one on screen. Other visitors' reels
are never stopped.
"""
import hmac
import itertools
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
from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import StreamingResponse

import local_mllm
from direct_mllm import ModelError
from links import reel_link
from video import MIME_TYPES, BadVideo

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
PORT = 7861
MAX_UPLOAD_BYTES = 50_000_000
MAX_LINK_SECONDS = 180  # like the website's limit for uploads
WAIT_SECONDS = 60  # if another reel is still being scored after this, say we're busy
PRIVATE = ("raw_output", "thoughts")  # never sent back, like on Render

model = {}  # the llama.cpp address, once it has loaded
one_at_a_time = threading.Lock()
newest = {}  # visitor -> their newest reel's number (one small entry per visitor, never cleared)
numbers = itertools.count()
STOPPED = "Stopped: a newer reel came in."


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


def download(link, folder):
    """Downloads an Instagram or TikTok reel with yt-dlp (laptop only: those sites block servers like Render).

    YTDLP_COOKIES in .env can point to a cookies.txt exported from a browser, for reels that need a login.
    """
    link = reel_link(link)  # checked again here: never download anything but a reel
    if not link:
        raise HTTPException(400, "That isn't an Instagram or TikTok reel link.")
    try:
        import yt_dlp
    except ImportError:
        print("Instagram and TikTok links need yt-dlp: pip install -r requirements-local.txt", flush=True)
        raise HTTPException(503, "Our laptop can't open reel links right now. Upload the file instead.") from None
    options = {
        "outtmpl": str(folder / "reel.%(ext)s"),
        "format": "b[ext=mp4][height<=1080]/bv*[height<=1080]+ba/b",  # one file with sound if there is one
        "merge_output_format": "mp4",
        "max_filesize": MAX_UPLOAD_BYTES,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 20,
    }
    if os.getenv("YTDLP_COOKIES"):
        options["cookiefile"] = os.getenv("YTDLP_COOKIES")
    try:
        with yt_dlp.YoutubeDL(options) as loader:
            info = loader.extract_info(link, download=True)
    except yt_dlp.utils.DownloadError as error:
        print(f"Couldn't download {link}: {error}", flush=True)
        if "login" in str(error).lower() or "cookies" in str(error).lower():
            print("It wants a login: set YTDLP_COOKIES in .env (README, 'Share from your phone').", flush=True)
        raise HTTPException(400, "We couldn't get that reel. It may be private or deleted. "
                                 "Download it and upload the file instead.") from None
    if (info.get("duration") or 0) > MAX_LINK_SECONDS:
        raise HTTPException(400, f"That reel is too long. The limit is {MAX_LINK_SECONDS} seconds.")
    files = [path for path in folder.iterdir() if path.suffix.lower() in MIME_TYPES]
    if not files:
        raise HTTPException(400, "We couldn't get that reel's video. Download it and upload the file instead.")
    return files[0]


@app.post("/analyze")
def analyze(file: UploadFile | None = File(None), link: str = Form(""), authorization: str | None = Header(None),
            x_visitor: str | None = Header(None)):
    """Takes a reel file, or an Instagram or TikTok link (from the phone's Share button) to download first."""
    check_password(authorization)
    number = next(numbers)
    if x_visitor:
        newest[x_visitor] = number

    def stop():  # True once the same visitor has sent a newer reel
        return bool(x_visitor) and newest.get(x_visitor) != number
    if not link:
        if file is None:
            raise HTTPException(400, "Pick a video first.")
        suffix = Path(file.filename or "").suffix.lower()
        if suffix not in MIME_TYPES:
            raise HTTPException(400, f"Unsupported file type. Use {', '.join(MIME_TYPES)}.")
    folder = Path(tempfile.mkdtemp())
    try:
        if link:
            path = download(link, folder)
        else:
            path = folder / f"reel{suffix}"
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
            if stop():  # it waited for the graphics card, and the visitor moved on meanwhile
                raise local_mllm.Stopped
            result = local_mllm.analyze_local(
                path, model["url"], stop=stop, on_scores=lambda scores, seconds: lines.put(
                    {"scores": scores, "seconds": round(seconds, 2), "model": local_mllm.MODEL}))
            lines.put({"result": {key: value for key, value in result.items() if key not in PRIVATE}})
        except local_mllm.Stopped:
            lines.put({"error": 409, "detail": STOPPED})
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
