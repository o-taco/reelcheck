"""ReelCheck API. Holds the Gemini key so the website never has to."""
import ipaddress
import logging
import os
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import httpx2
from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware

from direct_mllm import ModelBusy, ModelError, analyze_direct, analyze_short
from text_method import analyze_text
from video import MIME_TYPES, BadVideo, probe_duration
from youtube import check_is_short, short_id

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
log = logging.getLogger("uvicorn.error")

MAX_UPLOAD_MB = float(os.getenv("MAX_UPLOAD_MB") or 50)
MAX_VIDEO_SECONDS = float(os.getenv("MAX_VIDEO_SECONDS") or 180)
REELS_PER_IP_PER_DAY = int(os.getenv("REELS_PER_IP_PER_DAY") or 30)
FALLBACK_MODEL = os.getenv("DIRECT_FALLBACK_MODEL") or "gemini-3.6-flash"  # when the main one is busy
QUICK_MODEL = os.getenv("DIRECT_QUICK_MODEL") or "gemini-3.5-flash-lite"  # small and fast, for the quick look
# In a small test (3 reels), thinking helped the quick model notice sound in a 19 s reel, but made
# it see techniques that weren't there in a 7 s one. It also adds a few seconds.
QUICK_THINKS_FROM_SECONDS = 15
# LOCAL on the website: Render forwards the reel to the laptop running local_server.py, through a tunnel.
LOCAL_URL = (os.getenv("LOCAL_URL") or "").rstrip("/")  # the tunnel's address; empty = Local is off
LOCAL_OFF = "The local model is off right now: it only runs while our laptop is on. Try Direct."
MAX_UPLOAD_BYTES = int(MAX_UPLOAD_MB * 1_000_000)
TOO_BIG = f"This file is too big. The limit is {MAX_UPLOAD_MB:g} MB."

# Only these keys are sent back, so raw_output and anything new stay private by default.
PUBLIC_KEYS = ("method", "scores", "evidence", "summary", "warnings",
               "model", "fps", "config_id", "duration", "seconds", "tokens")


# Cloudflare's own addresses (https://www.cloudflare.com/ips). Hosts like Render may put it
# in front of us, and then its address shows up where we look for the visitor's.
CLOUDFLARE = [ipaddress.ip_network(n) for n in (
    "173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22",
    "141.101.64.0/18", "108.162.192.0/18", "190.93.240.0/20", "188.114.96.0/20",
    "197.234.240.0/22", "198.41.128.0/17", "162.158.0.0/15", "104.16.0.0/13",
    "104.24.0.0/14", "172.64.0.0/13", "131.0.72.0/22",
    "2400:cb00::/32", "2606:4700::/32", "2803:f800::/32", "2405:b500::/32",
    "2405:8100::/32", "2a06:98c0::/29", "2c0f:f248::/32",
)]


class BodyLimit:
    """Stop oversized uploads while they arrive, before they fill the disk."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        limit = MAX_UPLOAD_BYTES + 100_000  # room for the multipart wrapping
        seen = 0

        async def limited():
            nonlocal seen
            message = await receive()
            seen += len(message.get("body", b""))
            if seen > limit:
                raise HTTPException(413, TOO_BIG)
            return message

        await self.app(scope, limited, send)


class DailyLimit:
    """Counts reels per IP per UTC day, in memory (a restart resets it)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.day = None
        self.used = {}

    def take(self, ip):
        with self.lock:
            today = datetime.now(timezone.utc).date()
            if today != self.day:
                self.day, self.used = today, {}
            if self.used.get(ip, 0) >= REELS_PER_IP_PER_DAY:
                return False
            self.used[ip] = self.used.get(ip, 0) + 1
            return True

    def give_back(self, ip):
        with self.lock:
            if self.used.get(ip, 0) > 0:
                self.used[ip] -= 1


def client_ip(request):
    """The visitor's IP behind the host's proxies.

    Proxies append to X-Forwarded-For, so anything on the left can be faked by the
    visitor. Read from the right and take the first address that isn't a proxy's.
    """
    forwarded = ",".join(request.headers.getlist("x-forwarded-for"))
    for part in reversed(forwarded.split(",")):
        try:
            address = ipaddress.ip_address(part.strip())
        except ValueError:
            continue
        if address.is_global and not any(address in network for network in CLOUDFLARE):
            if address.version == 6:  # one home network owns a whole /64
                return str(ipaddress.ip_network((address, 64), strict=False))
            return str(address)
    return request.client.host if request.client else "unknown"


app = FastAPI(title="ReelCheck")
daily_limit = DailyLimit()
app.add_middleware(BodyLimit)
app.add_middleware(  # added last = outermost, so error responses get CORS headers too
    CORSMiddleware,
    allow_origins=["https://o-taco.github.io"],
    allow_origin_regex=r"http://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_methods=["GET", "POST"],
)


@app.get("/health")
def health(request: Request):
    return {
        "status": "ok",
        "your_ip": client_ip(request),  # to check the daily limit sees real visitors
        "limits": {
            "upload_mb": MAX_UPLOAD_MB,
            "video_seconds": MAX_VIDEO_SECONDS,
            "reels_per_day": REELS_PER_IP_PER_DAY,
        },
        "local": local_is_on(),
    }


local_checked = {"at": -1e9, "on": False}


def local_is_on():
    """Asks the laptop at most every 30 s, so the page can show whether Local works."""
    if not LOCAL_URL:
        return False
    if time.monotonic() - local_checked["at"] > 30:
        try:
            answer = httpx2.get(f"{LOCAL_URL}/health", headers=_password(), timeout=3)
            on = answer.status_code == 200 and answer.json().get("status") == "ok"
        except (httpx2.HTTPError, ValueError):
            on = False
        local_checked.update(at=time.monotonic(), on=on)
    return local_checked["on"]


def _password():
    return {"Authorization": f"Bearer {os.getenv('LOCAL_SECRET', '')}"}


def ask_laptop(path):
    """Sends the reel to local_server.py and gives back its result."""
    if not LOCAL_URL:
        raise ModelBusy(LOCAL_OFF)
    try:
        with path.open("rb") as video:
            answer = httpx2.post(f"{LOCAL_URL}/analyze", files={"file": (path.name, video)},
                                 headers=_password(), timeout=300)
    except httpx2.HTTPError as error:
        local_checked["at"] = -1e9  # check again next time
        raise ModelBusy(LOCAL_OFF) from error
    if answer.status_code == 200:
        return answer.json()
    detail = answer.json().get("detail", "") if "json" in answer.headers.get("content-type", "") else ""
    if answer.status_code in (400, 413) and detail:
        raise BadVideo(detail)
    if answer.status_code == 503 and detail:
        raise ModelBusy(detail)
    if answer.status_code == 502 and detail:  # the laptop's own message, e.g. an unusable answer
        raise ModelError(detail)
    if answer.status_code == 401:
        log.error("The laptop refused LOCAL_SECRET. Is it the same in Render and in the laptop's .env?")
    if answer.status_code in (401, 404, 502, 530):  # wrong password, or the tunnel has nobody behind it
        raise ModelBusy(LOCAL_OFF)
    raise ModelError("The local model couldn't score this reel.")


@app.post("/analyze")
def analyze(request: Request, file: UploadFile | None = File(None),
            link: str = Form(""), seconds: float = Form(0),
            method: Literal["direct", "grounded", "text", "quick", "local"] = Form("direct")):
    """Takes a video file, or a YouTube Shorts link and its length in seconds."""
    # A plain def: FastAPI runs it in a thread, so slow model calls don't block others.
    if link:
        return analyze_link(request, link, seconds, method)
    if file is None:
        raise HTTPException(400, "Pick a video first.")
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in MIME_TYPES:
        raise HTTPException(400, f"Unsupported file type. Use {', '.join(MIME_TYPES)}.")
    if (file.size or 0) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, TOO_BIG)

    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / f"reel{suffix}"  # never use the visitor's file name
        with path.open("wb") as out:
            while chunk := file.file.read(1024 * 1024):
                out.write(chunk)
        try:
            duration = probe_duration(path)
        except BadVideo as error:
            raise HTTPException(400, str(error)) from error
        if duration > MAX_VIDEO_SECONDS:
            raise HTTPException(400, f"This video is {duration:.0f} seconds long. "
                                     f"The limit is {MAX_VIDEO_SECONDS:g} seconds.")
        return score(request, method, duration, analyze_direct, path)


def analyze_link(request, link, seconds, method):
    if method not in ("direct", "quick"):
        raise HTTPException(400, f"The {method} method needs the video file. "
                                 "Upload the reel, or switch to Direct.")
    # The length comes from the page's YouTube player. A wrong one only spoils the sender's own
    # result: check_is_short is what keeps long videos out.
    if not 0 < seconds <= MAX_VIDEO_SECONDS + 1:
        raise HTTPException(400, f"That Short is too long. The limit is {MAX_VIDEO_SECONDS:g} seconds.")
    try:
        video_id = short_id(link)
        check_is_short(video_id)
    except BadVideo as error:
        raise HTTPException(400, str(error)) from error
    return score(request, method, seconds, analyze_short, video_id, seconds)


def score(request, method, duration, direct, *video):
    """Count the reel, run the method and turn problems into answers visitors understand.

    direct is analyze_direct for a file or analyze_short for a link, and video is what it takes.
    """
    ip = client_ip(request)
    if method == "quick":  # the page sends this next to the careful check of the same reel,
        ip += " quick"     # so it has its own count and a reel still costs only one
    if not daily_limit.take(ip):
        raise HTTPException(429, f"You have used all {REELS_PER_IP_PER_DAY} reels for today. "
                                 "Come back tomorrow.")
    try:
        if method == "text":
            result = analyze_text(*video)
        elif method == "local":
            result = ask_laptop(*video)
        elif method == "quick":
            thinking = "medium" if duration >= QUICK_THINKS_FROM_SECONDS else None
            result = {**direct(*video, model=QUICK_MODEL, thinking=thinking), "method": "quick"}
        elif method == "grounded":
            result = direct(*video, fallback=FALLBACK_MODEL, grounded=True)
        else:
            result = direct(*video, fallback=FALLBACK_MODEL)
    except BadVideo as error:  # ffmpeg could not measure it, so Gemini was never asked
        daily_limit.give_back(ip)
        raise HTTPException(400, str(error)) from error
    except NotImplementedError as error:
        daily_limit.give_back(ip)
        raise HTTPException(501, f"The {method} method isn't built yet.") from error
    except ModelError as error:
        if isinstance(error, ModelBusy):  # not the visitor's fault, so it doesn't count
            daily_limit.give_back(ip)
        log.error("Model error: %s", error)
        raise HTTPException(502, str(error)) from error
    except Exception as error:
        log.exception("Analysis crashed")
        raise HTTPException(500, "Something went wrong on our side.") from error
    return {key: result[key] for key in PUBLIC_KEYS if key in result}
