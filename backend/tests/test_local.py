"""LOCAL method, with a fake llama.cpp. No model is loaded."""
import json
import subprocess
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import local_mllm
from conftest import GOOD_ANSWER, make_video
from direct_mllm import SYSTEM_PROMPT, ModelError


@pytest.fixture
def fake_model(monkeypatch):
    """Answers every request with `answer` and keeps the requests."""
    fake = SimpleNamespace(answer=json.dumps(GOOD_ANSWER), requests=[], starts=0, chance=0.99)

    def chat(url, body, watch):
        """Hands out the answer a few characters at a time, like llama.cpp's stream."""
        fake.requests.append(body)
        fake.written = ""
        for start in range(0, len(fake.answer), 7):
            fake.written = fake.answer[:start + 7]
            if watch(fake.written):
                break
        chances = [(fake.written[:i], ch, fake.chance) for i, ch in enumerate(fake.written)]
        return fake.written, {"input": 100, "output": 20, "total": 120}, "", chances

    @contextmanager
    def server(thinking="off", image_tokens=70):
        fake.starts += 1
        yield "http://fake"

    monkeypatch.setattr(local_mllm, "_chat", chat)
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


def test_scores_are_known_before_the_evidence(reel, fake_model):
    result = local_mllm.analyze_local(reel, "http://fake")
    assert result["scores_seconds"] is not None and result["evidence"]


def test_scores_only_stops_writing_and_keeps_the_same_scores(reel, fake_model):
    result = local_mllm.analyze_local(reel, "http://fake", scores_only=True)
    assert result["scores"] == GOOD_ANSWER["scores"]
    assert '"evidence"' not in fake_model.written  # it stopped before the evidence
    assert result["evidence"] == [] and result["warnings"] == []
    assert result["config_id"] != local_mllm.analyze_local(reel, "http://fake")["config_id"]


def test_confidence_is_the_chance_of_each_score(reel, fake_model):
    fake_model.chance = 0.7
    result = local_mllm.analyze_local(reel, "http://fake", quick=True)
    assert result["confidence"] == {c: 0.7 for c in GOOD_ANSWER["scores"]}


def test_cascade_keeps_a_sure_quick_look(reel, fake_model):
    result = local_mllm.analyze_cascade(reel, "http://fake")
    assert result["stage"] == "quick" and len(fake_model.requests) == 1
    frames = sum(p["type"] == "image_url" for p in fake_model.requests[0]["messages"][1]["content"])
    assert frames == min(local_mllm.QUICK_FRAMES, 4)  # the 2 s test reel has 4 frames at 2 per second


def test_cascade_looks_properly_when_unsure(tmp_path, fake_model):
    reel = make_video(tmp_path / "r.mp4", seconds=40)
    fake_model.chance = 0.5
    result = local_mllm.analyze_cascade(reel, "http://fake")
    assert result["stage"] == "full" and result["evidence"]
    frames = [sum(p["type"] == "image_url" for p in r["messages"][1]["content"]) for r in fake_model.requests]
    assert frames == [local_mllm.QUICK_FRAMES, 60]


def test_confidence_skips_the_space_before_a_score():
    chances = [('{"scores": {"selective_edits":', " ", 1.0), ('{"scores": {"selective_edits": ', "1", 0.66)]
    assert local_mllm._confidence(chances) == {"selective_edits": 0.66}


def keyframe_video(path, codec):
    """10 s with a keyframe every 0.5 s: 20 of them, more than the quick look keeps."""
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=duration=10:size=160x120:rate=10",
                    "-pix_fmt", "yuv420p", "-c:v", codec, "-g", "5", "-keyint_min", "5", "-deadline", "realtime",
                    str(path)], check=True)
    return path


def test_the_quick_look_of_a_vp9_reel_reads_keyframes_with_their_times(tmp_path):
    reel = keyframe_video(tmp_path / "vp9.mp4", "libvpx-vp9")
    message = local_mllm.build_message(reel, 10, fps=2, max_frames=16, keyframes=True)
    assert kinds(message).count("image_url") == 16
    assert words(message).startswith(local_mllm.INTRO + " 0.0 s: 0.5 s: 1.0 s: 1.5 s: 2.5 s:")  # 20 spread over 16
    assert "This reel has no sound." in words(message)


def test_other_reels_decode_normally_in_the_quick_look(tmp_path):
    reel = keyframe_video(tmp_path / "keys.mp4", "libx264")  # its keyframe times would come out wrong
    message = local_mllm.build_message(reel, 10, fps=2, max_frames=16, keyframes=True)
    assert words(message).startswith(local_mllm.INTRO + " 0.0 s: 0.6 s: 1.2 s:")  # 16 frames, evenly


def test_too_few_keyframes_means_normal_frames(tmp_path):
    reel = tmp_path / "few.mp4"  # VP9 with 1 keyframe
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=duration=2:size=160x120:rate=10",
                    "-c:v", "libvpx-vp9", "-deadline", "realtime", str(reel)], check=True)
    message = local_mllm.build_message(reel, 2, fps=2, max_frames=16, keyframes=True)
    assert kinds(message) == ["image_url"] * 4
    assert "1.5 s:" in words(message)


def test_sound_pieces_add_up_to_the_whole_sound(tmp_path):
    reel = make_video(tmp_path / "long.mp4", seconds=65, size="32x32")
    pieces = local_mllm._sound(local_mllm._start_sound(reel, tmp_path), 65, tmp_path)
    assert [(start, end) for start, end, _ in pieces] == [(0, 30), (30, 60), (60, 65)]
    lengths = []
    for _, _, piece in pieces:
        with local_mllm.wave.open(str(piece)) as sound:
            lengths.append(sound.getnframes() / sound.getframerate())
    assert lengths[:2] == [30, 30] and abs(lengths[2] - 5) < 0.1


def test_tiles_put_four_frames_in_each_picture_with_their_times(tmp_path):
    reel = make_video(tmp_path / "ten.mp4", seconds=10)
    message = local_mllm.build_message(reel, 10, fps=1, tiles=4)  # 10 frames: pictures of 4, 4 and 2
    assert kinds(message) == ["image_url"] * 3 + ["input_audio"]
    assert words(message).startswith(local_mllm.TILED_INTRO + " 0.0, 1.0, 2.0, 3.0 s: 4.0, 5.0, 6.0, 7.0 s: 8.0, 9.0 s:")


def test_tiles_have_their_own_config_and_detail(monkeypatch):
    before = local_mllm.config_id(**local_mllm.settings())
    monkeypatch.setenv("LOCAL_TILES", "4")
    tiled = local_mllm.settings()
    assert tiled["image_tokens"] == 280  # the same detail for each frame
    assert local_mllm.config_id(**tiled) != before
    monkeypatch.setenv("LOCAL_IMAGE_TOKENS", "70")
    assert local_mllm.config_id(**local_mllm.settings()) not in (before, local_mllm.config_id(**tiled))
    monkeypatch.setenv("LOCAL_TILES", "3")
    with pytest.raises(ValueError):
        local_mllm.settings()


def test_on_scores_hears_the_scores_before_the_evidence(reel, fake_model):
    heard = []
    local_mllm.analyze_local(reel, "http://fake", on_scores=lambda scores, seconds: heard.append((scores, fake_model.written)))
    scores, written_so_far = heard[0]
    assert scores == GOOD_ANSWER["scores"] and '"evidence"' not in written_so_far


def test_stop_cuts_the_model_off_once_the_scores_are_out(reel, fake_model):
    heard = []
    with pytest.raises(local_mllm.Stopped):
        local_mllm.analyze_local(reel, "http://fake", stop=lambda: bool(heard),
                                 on_scores=lambda scores, seconds: heard.append(scores))
    assert '"summary"' not in fake_model.written  # it stopped writing, not just ignored the rest


def test_stop_before_the_model_starts_skips_it(reel, fake_model):
    with pytest.raises(local_mllm.Stopped):
        local_mllm.analyze_local(reel, "http://fake", stop=lambda: True)
    assert fake_model.requests == []
