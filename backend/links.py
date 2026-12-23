"""Instagram and TikTok reel links, for the phone's Share button (the website's share page).

Both Render and the laptop use reel_link(). It accepts only a reel's address and builds a fresh one from
its id, so nothing else a visitor types (another site, a local address, extra settings) reaches the
laptop's downloader.
"""
import re

PATTERNS = [
    # instagram.com/reel/ID, /reels/ID, /p/ID, /tv/ID, also with the account name in front
    (re.compile(r"^(?:https?://)?(?:www\.|m\.)?instagram\.com/(?:[\w.]+/)?(?:reels?|p|tv)/([\w-]{5,40})(?![\w-])"),
     "https://www.instagram.com/reel/{}/"),
    (re.compile(r"^(?:https?://)?(?:www\.|m\.)?tiktok\.com/@([\w.-]{1,40})/video/(\d{8,25})(?!\d)"),
     "https://www.tiktok.com/@{}/video/{}"),
    # the short links TikTok's Share button gives
    (re.compile(r"^(?:https?://)?(vm|vt)\.tiktok\.com/([\w]{5,20})(?!\w)"), "https://{}.tiktok.com/{}/"),
    (re.compile(r"^(?:https?://)?(?:www\.)?tiktok\.com/t/([\w]{5,20})(?!\w)"), "https://www.tiktok.com/t/{}/"),
]


def reel_link(link):
    """The reel's clean address, or None if this isn't an Instagram or TikTok reel link."""
    link = (link or "").strip()
    for pattern, clean in PATTERNS:
        match = pattern.match(link)
        if match:
            return clean.format(*match.groups())
    return None
