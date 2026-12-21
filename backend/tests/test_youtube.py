from types import SimpleNamespace

import httpx2
import pytest
from test_app import SITE, gemini, web  # noqa: F401  (fixtures)

import app as api
import youtube
from video import BadVideo

ID = "SiiamXn0DH8"
LINK = f"https://www.youtube.com/shorts/{ID}"


@pytest.fixture(autouse=True)
def answer(monkeypatch):
    """A fake YouTube: set answer.status, or answer.error to be raised."""
    fake = SimpleNamespace(status=200, error=None, asked=[])

    def head(url, timeout):
        fake.asked.append(url)
        if fake.error:
            raise fake.error
        return SimpleNamespace(status_code=fake.status)
    monkeypatch.setattr(youtube.httpx2, "head", head)
    return fake


def send(web, link=LINK, seconds=20, method="direct"):  # noqa: F811
    return web.post("/analyze", data={"link": link, "seconds": seconds, "method": method}, headers=SITE)


@pytest.mark.parametrize("link", [
    LINK, f" {LINK}?si=abc ", f"youtube.com/shorts/{ID}", f"https://m.youtube.com/shorts/{ID}/",
    f"https://youtu.be/{ID}?si=x", f"https://www.youtube.com/watch?v={ID}&t=3",
    f"https://www.youtube.com/watch?app=desktop&v={ID}",
])
def test_links_that_work(link):
    assert youtube.short_id(link) == ID


@pytest.mark.parametrize("link", [
    "https://www.instagram.com/reel/abc/", "https://www.tiktok.com/@a/video/1", "hello",
    f"https://evil.example/https://youtu.be/{ID}", f"https://youtube.com.evil.example/shorts/{ID}",
    f"https://youtu.be/{ID}extra", "https://www.youtube.com/@YouTube",
])
def test_other_links_are_refused(link):
    with pytest.raises(BadVideo, match="Instagram"):
        youtube.short_id(link)


def test_link_goes_to_gemini_without_a_file(web, gemini, answer):  # noqa: F811
    response = send(web, seconds=1)
    assert response.status_code == 200
    body = response.json()
    assert body["method"] == "direct" and body["duration"] == 1
    assert "raw_output" not in body
    part, prompt = gemini.requests[0]["contents"].parts
    assert part.file_data.file_uri == f"https://www.youtube.com/watch?v={ID}"
    assert part.inline_data is None and part.video_metadata.fps == 4
    assert "1.0 seconds" in prompt.text
    assert gemini.uploads == [] and answer.asked == [LINK]


@pytest.mark.parametrize("seconds, thinks", [(14, False), (20, True)])
def test_quick_look_works_on_links(web, gemini, seconds, thinks):  # noqa: F811
    response = send(web, seconds=seconds, method="quick")
    assert response.status_code == 200 and response.json()["method"] == "quick"
    assert gemini.requests[0]["model"] == "gemini-3.5-flash-lite"
    assert (gemini.requests[0]["config"].thinking_config is not None) is thinks


@pytest.mark.parametrize("status, message", [
    (303, "normal YouTube video"), (404, "doesn't exist"), (429, "Upload"), (302, "Upload")])
def test_not_a_short_never_reaches_gemini(web, gemini, answer, status, message):  # noqa: F811
    answer.status = status
    response = send(web)
    assert response.status_code == 400 and message in response.json()["detail"]
    assert gemini.requests == [] and api.daily_limit.used == {}


def test_youtube_is_down(web, gemini, answer):  # noqa: F811
    answer.error = httpx2.ConnectError("down")
    assert send(web).status_code == 400 and gemini.requests == []


@pytest.mark.parametrize("change", [
    {"method": "grounded"}, {"method": "text"}, {"seconds": 182}, {"seconds": 0}, {"seconds": "nan"},
    {"link": "https://www.tiktok.com/@a/video/1"},
])
def test_bad_link_requests_400(web, gemini, answer, change):  # noqa: F811
    assert send(web, **change).status_code == 400
    assert gemini.requests == [] and answer.asked == [] and api.daily_limit.used == {}


def test_nothing_sent_400(web):  # noqa: F811
    assert web.post("/analyze", data={"method": "direct"}).status_code == 400
