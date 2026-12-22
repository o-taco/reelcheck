import pytest
from conftest import FakeGemini
from fastapi.testclient import TestClient
from google.genai import errors

import app as api
import direct_mllm

SITE = {"Origin": "https://o-taco.github.io"}


@pytest.fixture
def gemini(monkeypatch):
    fake = FakeGemini()
    monkeypatch.setattr(direct_mllm, "make_client", lambda: fake)
    monkeypatch.setattr(api, "daily_limit", api.DailyLimit())
    return fake


@pytest.fixture
def web(gemini):
    return TestClient(api.app)


def send(web, content, name="reel.mp4", method="direct", **headers):
    return web.post("/analyze", files={"file": (name, content)}, data={"method": method},
                    headers={**SITE, **headers})


def test_health(web):
    response = web.get("/health")
    assert response.status_code == 200 and response.json()["status"] == "ok"


def test_direct_200_hides_private_fields(web, reel):
    response = send(web, reel.read_bytes())
    assert response.status_code == 200
    body = response.json()
    assert body["scores"]["loaded_words"] == 2 and len(body["evidence"]) == 2
    assert "raw_output" not in body and "fake-key" not in response.text


def test_text_501_does_not_use_up_the_limit(web, reel):
    response = send(web, reel.read_bytes(), method="text")
    assert response.status_code == 501 and "isn't built yet" in response.json()["detail"]
    assert sum(api.daily_limit.used.values()) == 0


def test_bad_files_400(web, reel, long_reel, gemini):
    assert send(web, b"hello").status_code == 400
    assert send(web, b"hello", name="notes.txt").status_code == 400
    too_long = send(web, long_reel.read_bytes())
    assert too_long.status_code == 400 and "185 seconds" in too_long.json()["detail"]
    assert gemini.requests == [] and api.daily_limit.used == {}


@pytest.mark.parametrize("extra", [1, 5_000_000])  # caught by the endpoint / while uploading
def test_too_big_413_with_cors(web, extra):
    response = send(web, b"0" * (api.MAX_UPLOAD_BYTES + extra))
    assert response.status_code == 413 and "50 MB" in response.json()["detail"]
    assert response.headers["access-control-allow-origin"] == SITE["Origin"]


def test_model_failure_502(web, reel, gemini):
    gemini.answers = [RuntimeError("secret detail fake-key")]
    crashed = send(web, reel.read_bytes())
    assert crashed.status_code == 500 and "fake-key" not in crashed.text
    gemini.answers = ["nonsense"]
    response = send(web, reel.read_bytes())
    assert response.status_code == 502 and "nonsense" not in response.text
    assert response.headers["access-control-allow-origin"] == SITE["Origin"]


def test_daily_limit_429_cannot_be_dodged(web, reel, monkeypatch):
    monkeypatch.setattr(api, "REELS_PER_IP_PER_DAY", 2)
    content = reel.read_bytes()
    # The visitor fakes a new address on the left each time; the proxy adds the real one.
    codes = [send(web, content, **{"X-Forwarded-For": f"9.9.9.{i}, 8.8.8.8, 10.0.0.1"}).status_code
             for i in range(3)]
    assert codes == [200, 200, 429]
    assert send(web, content, **{"X-Forwarded-For": "8.8.4.4"}).status_code == 200


@pytest.mark.parametrize("forwarded, expected", [
    ("8.8.8.8", "8.8.8.8"),
    ("8.8.8.8, 10.0.0.1", "8.8.8.8"),
    ("8.8.8.8, 172.70.1.1, 10.0.0.1", "8.8.8.8"),           # Cloudflare in the middle
    ("9.9.9.9, 8.8.8.8, 172.70.1.1", "8.8.8.8"),            # faked address on the left
    ("2001:4860:1:2:3::4, 2606:4700::1", "2001:4860:1:2::/64"),
    ("garbage", "testclient"),
])
def test_visitor_ip(web, forwarded, expected):
    assert web.get("/health", headers={"X-Forwarded-For": forwarded}).json()["your_ip"] == expected


@pytest.mark.parametrize("origin, allowed", [
    ("https://o-taco.github.io", True), ("http://localhost:8000", True), ("http://127.0.0.1:5500", True),
    ("https://evil.example", False), ("http://localhost.evil.example", False),
])
def test_cors(web, origin, allowed):
    response = web.options("/analyze", headers={"Origin": origin, "Access-Control-Request-Method": "POST"})
    assert (response.headers.get("access-control-allow-origin") == origin) is allowed


def test_busy_models_502_does_not_use_up_the_limit(web, reel, gemini):
    gemini.answers = [errors.ServerError(503, {"error": {"message": "high demand"}})]
    response = send(web, reel.read_bytes())
    assert response.status_code == 502 and "overloaded" in response.json()["detail"]
    assert {r["model"] for r in gemini.requests} == {"gemini-3.8-flash", "gemini-3.6-flash"}
    assert sum(api.daily_limit.used.values()) == 0


def test_grounded_200(web, reel, gemini):
    response = send(web, reel.read_bytes(), method="grounded")
    assert response.status_code == 200 and response.json()["method"] == "grounded"
    assert "Software measured" in gemini.requests[0]["contents"].parts[1].text


def test_failed_measuring_400_does_not_use_up_the_limit(web, reel, gemini, monkeypatch):
    def too_slow(path):
        raise api.BadVideo("Measuring this video took too long. Try the Direct method.")
    monkeypatch.setattr(direct_mllm.measure, "measure", too_slow)
    response = send(web, reel.read_bytes(), method="grounded")
    assert response.status_code == 400 and "Direct" in response.json()["detail"]
    assert gemini.requests == [] and sum(api.daily_limit.used.values()) == 0


def test_quick_uses_the_small_model_and_its_own_count(web, reel, gemini, monkeypatch):
    monkeypatch.setattr(api, "REELS_PER_IP_PER_DAY", 1)
    content = reel.read_bytes()
    quick = send(web, content, method="quick")
    assert quick.status_code == 200 and quick.json()["method"] == "quick"
    assert gemini.requests[0]["model"] == quick.json()["model"] == "gemini-3.5-flash-lite"
    assert send(web, content).status_code == 200  # the careful check still fits in the limit
    assert send(web, content, method="quick").status_code == 429


def test_busy_quick_model_never_wakes_the_backup(web, reel, gemini):
    gemini.answers = [errors.ServerError(503, {"error": {"message": "high demand"}})]
    assert send(web, reel.read_bytes(), method="quick").status_code == 502
    assert {r["model"] for r in gemini.requests} == {"gemini-3.5-flash-lite"}
    assert sum(api.daily_limit.used.values()) == 0


@pytest.mark.parametrize("seconds, thinks", [(14.9, False), (15, True)])
def test_quick_thinks_only_on_longer_reels(web, reel, gemini, monkeypatch, seconds, thinks):
    monkeypatch.setattr(api, "probe_duration", lambda path: seconds)
    assert send(web, reel.read_bytes(), method="quick").status_code == 200
    thinking = gemini.requests[0]["config"].thinking_config
    assert (thinking is not None and thinking.thinking_level.value == "MEDIUM") is thinks
    send(web, reel.read_bytes())
    assert gemini.requests[1]["config"].thinking_config is None  # the careful check is unchanged


def test_info_is_health_under_a_name_ad_blockers_allow(web):
    assert web.get("/info").json()["status"] == "ok"  # EasyPrivacy blocks onrender.com/health
