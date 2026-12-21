"""LOCAL method, with a fake llama.cpp. No model is loaded."""
import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import local_mllm
from conftest import GOOD_ANSWER, make_video
from direct_mllm import SYSTEM_PROMPT, ModelError


@pytest.fixture
def fake_model(monkeypatch):
    """Answers every request with `answer` and keeps the requests."""
    fake = SimpleNamespace(answer=json.dumps(GOOD_ANSWER), requests=[], starts=0)

    def post(url, timeout, json):
        fake.requests.append(json)
        body = {"choices": [{"message": {"content": fake.answer}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}}
        return SimpleNamespace(status_code=200, json=lambda: body)

    @contextmanager
    def server(thinking="off"):
        fake.starts += 1
        yield "http://fake"

    monkeypatch.setattr(local_mllm.httpx2, "post", post)
    monkeypatch.setattr(local_mllm, "running_server", server)
    return fake


def kinds(message):
    return [part["type"] for part in message if part["type"] != "text"]


def words(message):
    return " ".join(part["text"] for part in message if part["type"] == "text")


def test_asks_the_same_question_as_direct(reel, fake_model):
    result = local_mllm.analyze_local(reel, "http://fake")
    system, user = fake_model.requests[0]["messages"]
    assert system["content"] == SYSTEM_PROMPT
    assert user["content"][-1]["text"].endswith("Score it.")
    assert result["method"] == "local" and result["scores"] == GOOD_ANSWER["scores"]


def test_long_reels_are_spread_over_60_frames_and_30_second_sounds(tmp_path):
    reel = make_video(tmp_path / "long.mp4", seconds=70)
    message = local_mllm.build_message(reel, 70, fps=2)
    assert kinds(message).count("image_url") == 60
    assert kinds(message).count("input_audio") == 3
    assert "Sound from 60 to 70.0 s:" in words(message)
    assert "68.8 s:" in words(message)  # the last frame is near the end


def test_unusable_answers_are_errors(reel, fake_model):
    fake_model.answer = "I cannot score this"
    with pytest.raises(ModelError):
        local_mllm.analyze_local(reel, "http://fake")


def test_saved_results_are_reused(reel, fake_model, tmp_path):
    assert local_mllm.run([reel], tmp_path) == 0
    assert local_mllm.run([reel], tmp_path) == 0
    assert fake_model.starts == 1 and len(fake_model.requests) == 1


def test_a_bad_reel_does_not_stop_the_others(reel, fake_model, tmp_path):
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"not a video")
    assert local_mllm.run([bad, reel], tmp_path / "out") == 1
    assert (tmp_path / "out" / f"{reel.stem}.run1.json").exists()


def test_grounded_adds_the_measurements_and_has_its_own_config(reel, fake_model, monkeypatch):
    monkeypatch.setattr(local_mllm.measure, "measure", lambda path: {"cuts": [1.2], "jumps": [], "silences": []})
    result = local_mllm.analyze_local(reel, "http://fake", grounded=True)
    question = fake_model.requests[0]["messages"][1]["content"][-1]["text"]
    assert "Cuts: 1.2 s" in question and result["method"] == "local_grounded"
    assert result["config_id"] != local_mllm.analyze_local(reel, "http://fake")["config_id"]


def test_settings_change_the_config(monkeypatch):
    before = local_mllm.config_id(**local_mllm.settings())
    monkeypatch.setenv("LOCAL_THINKING", "on")
    assert local_mllm.config_id(**local_mllm.settings()) != before
    monkeypatch.setenv("LOCAL_FPS", "9")
    with pytest.raises(ValueError):
        local_mllm.settings()
