"""Video file helpers shared by both methods and the API."""
import json
import math
import subprocess

# The MIME names Gemini documents (note video/mov rather than video/quicktime).
MIME_TYPES = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/mov",
    ".webm": "video/webm",
}


class BadVideo(ValueError):
    """The file is not a video we can read. The message is safe to show users."""


def probe_duration(path):
    """Length in seconds, from ffprobe. Raises BadVideo if it isn't a video."""
    command = [
        "ffprobe", "-v", "error",
        # Uploads are untrusted: refuse playlist formats that point at other files or URLs.
        "-protocol_whitelist", "file",
        "-format_whitelist", "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm",
        "-show_entries", "format=duration:stream=codec_type",
        "-of", "json", "-i", str(path),
    ]
    try:
        done = subprocess.run(command, capture_output=True, timeout=30)
    except FileNotFoundError:
        raise RuntimeError("ffprobe not found. Install ffmpeg and reopen the terminal.") from None
    except subprocess.TimeoutExpired:
        raise BadVideo("This video could not be read.") from None
    if done.returncode != 0:
        raise BadVideo("This file could not be read as a video.")
    info = json.loads(done.stdout)
    if not any(s.get("codec_type") == "video" for s in info.get("streams", [])):
        raise BadVideo("This file has no video in it.")
    try:
        duration = float(info["format"]["duration"])
    except (ValueError, KeyError):
        duration = 0
    if not math.isfinite(duration) or duration <= 0:
        raise BadVideo("Could not work out how long this video is.")
    return duration
