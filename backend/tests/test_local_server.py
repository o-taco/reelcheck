"""LOCAL on the website: Render (app.py) forwards reels to the laptop (local_server.py). No model loads."""
import json

import pytest
from fastapi.testclient import TestClient

import app as api
import local_server
from conftest import GOOD_ANSWER

SITE = {"Origin": "https://o-taco.github.io"}
RESULT = {**GOOD_ANSWER, "method": "local", "model": "gemma", "duration": 2.0, "seconds": 5.0,
          "raw_output": "private", "thoughts": "private"}


class Answer:
    """The laptop's answer: one JSON body (an error), or lines of JSON (status 200)."""
    def __init__(self, status, body=None, lines=()):
        self.status_code, self.body, self.lines, self.closed = status, body, lines, False
        self.headers = {"content-type": "application/json" if body is not None else "application/x-ndjson"}

    def json(self):
        return self.body

    def read(self):
        pass

    def iter_lines(self):
        yield from (json.dumps(line) for line in self.lines)

    def close(self):
        self.closed = True


SCORES = {"scores": GOOD_ANSWER["scores"], "seconds": 4.0, "model": "gemma"}


def lines_of(response):
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setattr(api, "daily_limit", api.DailyLimit())
    monkeypatch.setattr(api, "local_checked", {"at": -1e9, "on": False})
    monkeypatch.setenv("LOCAL_SECRET", "s3cret")
    return TestClient(api.app)


@pytest.fixture
def laptop(monkeypatch):
    """Stands in for the tunnel and the laptop. Set .answer, read .sent."""
    fake = type("Laptop", (), {"answer": Answer(200, lines=[SCORES, {"result": RESULT}]), "sent": []})()

    def open_laptop(path, ip=""):
        fake.sent.append(path.name)
        return type("Client", (), {"close": lambda self: None})(), fake.answer

    monkeypatch.setattr(api, "LOCAL_URL", "https://laptop.example")
    monkeypatch.setattr(api, "_open_laptop", open_laptop)
    monkeypatch.setattr(api.httpx2, "get", lambda url, headers, timeout: Answer(200, {"status": "ok"}))
    return fake


def send(web, reel):
    return web.post("/analyze", files={"file": ("reel.mp4", reel.read_bytes())}, data={"method": "local"}, headers=SITE)


def test_local_is_off_without_a_laptop(web, reel):
    response = send(web, reel)
    assert response.status_code == 502 and "laptop is on" in response.json()["detail"]
    assert sum(api.daily_limit.used.values()) == 0  # not the visitor's fault
    assert web.get("/health").json()["local"] is False


def test_the_scores_come_first_then_the_result(web, reel, laptop):
    response = send(web, reel)
    assert response.status_code == 200 and "ndjson" in response.headers["content-type"]
    first, last = lines_of(response)
    assert first == SCORES
    assert last["result"]["method"] == "local" and last["result"]["scores"] == GOOD_ANSWER["scores"]
    assert "raw_output" not in last["result"] and "thoughts" not in last["result"]
    assert laptop.sent == ["reel.mp4"] and laptop.answer.closed
    assert web.get("/health").json()["local"] is True


def test_the_password_goes_with_the_reel(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCAL_SECRET", "s3cret")
    monkeypatch.setattr(api, "LOCAL_URL", "https://laptop.example")
    sent = {}

    def send_request(client, request, stream):
        sent.update(url=str(request.url), password=request.headers["authorization"], stream=stream,
                    visitor=request.headers["x-visitor"])
        return Answer(200, lines=[])

    monkeypatch.setattr(api.httpx2.Client, "send", send_request)
    reel = tmp_path / "reel.mp4"
    reel.write_bytes(b"video")
    client, answer = api._open_laptop(reel, "203.0.113.7")
    client.close()
    visitor = sent.pop("visitor")
    assert sent == {"url": "https://laptop.example/analyze", "password": "Bearer s3cret", "stream": True}
    assert visitor == api._visitor("203.0.113.7") != api._visitor("203.0.113.8") and "203" not in visitor


def test_a_failure_after_the_scores_is_passed_on(web, reel, laptop):
    laptop.answer = Answer(200, lines=[SCORES, {"error": 502, "detail": "The local model did not return usable scores."}])
    assert lines_of(send(web, reel))[1] == {"error": 502, "detail": "The local model did not return usable scores."}


@pytest.mark.parametrize("status, detail, expected", [
    (400, "ffmpeg could not read this video.", 400),
    (503, "The local model is busy with another reel. Try again in a minute.", 502),
    (530, None, 502),  # the tunnel is up but the laptop's server isn't
])
def test_laptop_problems_become_plain_answers(web, reel, laptop, status, detail, expected):
    laptop.answer = Answer(status, body={"detail": detail} if detail else {})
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
    def analyze_local(path, url, on_scores, stop):
        on_scores(GOOD_ANSWER["scores"], 4.0)
        for visitor, newer in local_server.newest.copy().items():  # what if a newer reel came in now?
            if visitor.startswith("scrolled"):
                local_server.newest[visitor] = newer + 1000
        if stop():
            raise local_server.local_mllm.Stopped
        return dict(RESULT)

    monkeypatch.setattr(local_server.local_mllm, "analyze_local", analyze_local)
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
    first, last = lines_of(answer)
    assert first == {"scores": GOOD_ANSWER["scores"], "seconds": 4.0, "model": local_server.local_mllm.MODEL}
    assert last["result"]["scores"] == GOOD_ANSWER["scores"]
    assert "raw_output" not in last["result"] and "thoughts" not in last["result"]
    assert laptop_server.post("/analyze", files={"file": ("notes.txt", b"hi")}, headers=password).status_code == 400


def test_only_known_lines_and_public_fields_are_passed_on(web, reel, laptop):
    laptop.answer = Answer(200, lines=[{"hello": 1}, RESULT])  # RESULT alone: an older local_server.py
    assert lines_of(send(web, reel)) == [{"scores": GOOD_ANSWER["scores"], "seconds": 5.0, "model": "gemma"}]


def test_a_newer_reel_from_the_same_visitor_stops_the_older_one(laptop_server, reel):
    password = {"Authorization": "Bearer s3cret"}
    def post(visitor=None):
        headers = {**password, "X-Visitor": visitor} if visitor else password
        return lines_of(laptop_server.post("/analyze", files={"file": ("reel.mp4", reel.read_bytes())}, headers=headers))
    assert post("scrolled-on")[-1] == {"error": 409, "detail": local_server.STOPPED}
    assert "result" in post("stayed")[-1]  # nobody else sent a reel meanwhile
    assert "result" in post()[-1]  # no visitor id (an older Render): never stopped


@pytest.mark.parametrize("lines", [
    [SCORES, {"error": 409, "detail": "Stopped: a newer reel came in."}],  # the laptop stopped it
    [SCORES],  # the answer ended without a result (the visitor left)
])
def test_a_stopped_reel_doesnt_count(web, reel, laptop, lines):
    laptop.answer = Answer(200, lines=lines)
    send(web, reel)
    assert sum(api.daily_limit.used.values()) == 0


def test_a_finished_reel_counts(web, reel, laptop):
    send(web, reel)
    assert sum(api.daily_limit.used.values()) == 1
