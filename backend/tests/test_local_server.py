"""LOCAL on the website: Render (app.py) forwards reels to the laptop (local_server.py). No model loads."""
import pytest
from fastapi.testclient import TestClient

import app as api
import local_server
from conftest import GOOD_ANSWER

SITE = {"Origin": "https://o-taco.github.io"}
RESULT = {**GOOD_ANSWER, "method": "local", "model": "gemma", "duration": 2.0, "seconds": 5.0,
          "raw_output": "private", "thoughts": "private"}


class Answer:
    def __init__(self, status, body):
        self.status_code, self.body = status, body
        self.headers = {"content-type": "application/json"}

    def json(self):
        return self.body


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setattr(api, "daily_limit", api.DailyLimit())
    monkeypatch.setattr(api, "local_checked", {"at": -1e9, "on": False})
    monkeypatch.setenv("LOCAL_SECRET", "s3cret")
    return TestClient(api.app)


@pytest.fixture
def laptop(monkeypatch):
    """Stands in for the tunnel and the laptop. Set .answer, read .sent."""
    fake = type("Laptop", (), {"answer": Answer(200, RESULT), "sent": []})()

    def post(url, files, headers, timeout):
        fake.sent.append((url, headers))
        return fake.answer

    monkeypatch.setattr(api, "LOCAL_URL", "https://laptop.example")
    monkeypatch.setattr(api.httpx2, "post", post)
    monkeypatch.setattr(api.httpx2, "get", lambda url, headers, timeout: Answer(200, {"status": "ok"}))
    return fake


def send(web, reel):
    return web.post("/analyze", files={"file": ("reel.mp4", reel.read_bytes())}, data={"method": "local"}, headers=SITE)


def test_local_is_off_without_a_laptop(web, reel):
    response = send(web, reel)
    assert response.status_code == 502 and "laptop is on" in response.json()["detail"]
    assert sum(api.daily_limit.used.values()) == 0  # not the visitor's fault
    assert web.get("/health").json()["local"] is False


def test_the_reel_goes_to_the_laptop_with_the_password(web, reel, laptop):
    response = send(web, reel)
    assert response.status_code == 200
    body = response.json()
    assert body["method"] == "local" and body["scores"] == GOOD_ANSWER["scores"]
    assert "raw_output" not in body and "thoughts" not in body
    assert laptop.sent == [("https://laptop.example/analyze", {"Authorization": "Bearer s3cret"})]
    assert web.get("/health").json()["local"] is True


@pytest.mark.parametrize("status, detail, expected", [
    (400, "ffmpeg could not read this video.", 400),
    (503, "The local model is busy with another reel. Try again in a minute.", 502),
    (530, None, 502),  # the tunnel is up but the laptop's server isn't
])
def test_laptop_problems_become_plain_answers(web, reel, laptop, status, detail, expected):
    laptop.answer = Answer(status, {"detail": detail} if detail else {})
    response = send(web, reel)
    assert response.status_code == expected
    assert response.json()["detail"] == (detail or api.LOCAL_OFF)


def test_youtube_links_need_the_file_for_local(web):
    response = web.post("/analyze", data={"method": "local", "link": "https://youtube.com/shorts/abc", "seconds": 10},
                        headers=SITE)
    assert response.status_code == 400 and "needs the video file" in response.json()["detail"]


@pytest.fixture
def laptop_server(monkeypatch):
    """local_server.py without its lifespan, so llama.cpp never starts."""
    monkeypatch.setenv("LOCAL_SECRET", "s3cret")
    monkeypatch.setitem(local_server.model, "url", "http://fake")
    monkeypatch.setattr(local_server.local_mllm, "analyze_local", lambda path, url: dict(RESULT))
    return TestClient(local_server.app)


def test_the_laptop_refuses_anyone_without_the_password(laptop_server, reel):
    for headers in ({}, {"Authorization": "Bearer wrong"}):
        assert laptop_server.get("/health", headers=headers).status_code == 401
        answer = laptop_server.post("/analyze", files={"file": ("reel.mp4", reel.read_bytes())}, headers=headers)
        assert answer.status_code == 401


def test_the_laptop_scores_and_keeps_private_fields(laptop_server, reel):
    password = {"Authorization": "Bearer s3cret"}
    assert laptop_server.get("/health", headers=password).json() == {"status": "ok"}
    answer = laptop_server.post("/analyze", files={"file": ("reel.mp4", reel.read_bytes())}, headers=password)
    assert answer.status_code == 200 and answer.json()["scores"] == GOOD_ANSWER["scores"]
    assert "raw_output" not in answer.json() and "thoughts" not in answer.json()
    assert laptop_server.post("/analyze", files={"file": ("notes.txt", b"hi")}, headers=password).status_code == 400
