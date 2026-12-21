"""YouTube Shorts links. Gemini opens them itself, so we never download the video."""
import re

import httpx2

from video import BadVideo

SHORT_LINK = re.compile(
    r"(?:https?://)?(?:(?:www\.|m\.)?youtube\.com/(?:shorts/|watch\?(?:.*&)?v=)|youtu\.be/)"
    r"([\w-]{11})(?![\w-])", re.ASCII)


def short_id(link):
    """The 11-character video ID in a YouTube link. Raises BadVideo for any other link."""
    match = SHORT_LINK.match(link.strip())
    if not match:
        raise BadVideo("Only YouTube Shorts links work. For Instagram or TikTok, "
                       "download the reel and upload the file.")
    return match[1]


def check_is_short(video_id):
    """Ask YouTube whether this really is a Short. Raises BadVideo if not.

    Shorts are at most 3 minutes, so this keeps hour-long videos from using up our Gemini
    quota. YouTube answers 200 for a Short, redirects a normal video to its watch page,
    and answers 404 if there is no such video.
    """
    try:
        status = httpx2.head(f"https://www.youtube.com/shorts/{video_id}", timeout=10).status_code
    except httpx2.TransportError:
        status = None
    if status == 404:
        raise BadVideo("That Short doesn't exist or was removed.")
    if status == 303:
        raise BadVideo("That's a normal YouTube video. Only Shorts work here.")
    if status != 200:
        raise BadVideo("We couldn't check that link with YouTube. Upload the video file instead.")


def watch_url(video_id):
    """The link in the form Google's documentation uses."""
    return f"https://www.youtube.com/watch?v={video_id}"
