import json
import shutil
import threading

import httpx2
import pytest
from conftest import GOOD_ANSWER, FakeGemini
from google import genai
from google.genai import errors, types

import direct_mllm
from direct_mllm import ModelBusy, ModelError, analyze_direct, run_folder
from video import BadVideo


def api_error(code):
    kind = errors.ClientError if code < 500 else errors.ServerError
    return kind(code, {"error": {"message": "boom", "status": "X"}})


def test_small_video_is_sent_inline(reel):
    client = FakeGemini()
    result = analyze_direct(reel, client)
    request = client.requests[0]
    part = request["contents"].parts[0]
    assert part.inline_data.data == reel.read_bytes() and part.inline_data.mime_type == "video/mp4"
    assert part.video_metadata.fps == 4
    assert request["model"] == "gemini-3.8-flash"
    assert request["config"].temperature == 0
    assert request["config"].response_mime_type == "application/json"
    assert client.uploads == []
    assert result["scores"]["loaded_words"] == 2
    assert result["duration"] == pytest.approx(2, abs=0.2)
    assert result["tokens"] == {"input": 100, "output": 20, "thinking": 0, "total": 120}
    assert result["raw_output"]


def test_big_video_uses_files_api_and_is_deleted(reel, monkeypatch):
    monkeypatch.setenv("DIRECT_INLINE_MAX_MB", "0.000001")
    client = FakeGemini(states=["PROCESSING", "PROCESSING", "ACTIVE"])
    analyze_direct(reel, client)
    part = client.requests[0]["contents"].parts[0]
    assert part.file_data.file_uri == "https://files/abc" and part.inline_data is None
    assert part.video_metadata.fps == 4
    assert client.uploads == [(reel.stat().st_size, "video/mp4")]
    assert client.deleted == ["files/abc"]


@pytest.mark.parametrize("client", [
    FakeGemini(states=["PROCESSING", "FAILED"]),  # Google can't process it
    FakeGemini(api_error(400)),                   # the model call fails afterwards
])
def test_upload_is_deleted_on_failure(reel, monkeypatch, client):
    monkeypatch.setenv("DIRECT_INLINE_MAX_MB", "0.000001")
    with pytest.raises(ModelError):
        analyze_direct(reel, client)
    assert client.deleted == ["files/abc"]


@pytest.mark.parametrize("error", [api_error(429), api_error(503), httpx2.ConnectError("down"),
                                   httpx2.ReadTimeout("slow")])
def test_temporary_errors_are_retried(reel, error):
    client = FakeGemini(error, error, json.dumps({"scores": dict.fromkeys(direct_mllm.CATEGORY_IDS, 0)}))
    assert analyze_direct(reel, client)["valid"]
    assert len(client.requests) == 3


def test_retries_run_out(reel):
    client = FakeGemini(api_error(429))
    with pytest.raises(ModelError, match="quota"):
        analyze_direct(reel, client)
    assert len(client.requests) == direct_mllm.MAX_ATTEMPTS


def test_bad_request_is_not_retried(reel):
    client = FakeGemini(api_error(400))
    with pytest.raises(ModelError):
        analyze_direct(reel, client)
    assert len(client.requests) == 1


@pytest.mark.parametrize("answer", ["nonsense", None])
def test_unusable_answer_is_an_error_not_zeros(reel, answer):
    client = FakeGemini(answer)
    with pytest.raises(ModelError, match="usable"):
        analyze_direct(reel, client)
    assert len(client.requests) == 2


def test_not_a_video(tmp_path):
    fake = tmp_path / "fake.mp4"
    fake.write_text("hello")
    with pytest.raises(BadVideo):
        analyze_direct(fake, FakeGemini())


def test_playlist_disguised_as_video_is_refused(tmp_path, reel):
    shutil.copy(reel, tmp_path / "real.mp4")
    fake = tmp_path / "fake.mp4"
    fake.write_text("#EXTM3U\n#EXTINF:2,\nreal.mp4\n#EXT-X-ENDLIST\n")
    with pytest.raises(BadVideo):
        analyze_direct(fake, FakeGemini())


def test_folder_caching(reel, tmp_path, monkeypatch, capsys):
    reels, out = tmp_path / "reels", tmp_path / "out"
    reels.mkdir()
    shutil.copy(reel, reels / "a.mp4")
    (reels / "broken.mp4").write_text("hello")
    (reels / "notes.txt").write_text("ignored")
    client = FakeGemini()

    assert run_folder(reels, out, 2, client) == (2, 0, 2, 240)  # keeps going past broken.mp4
    assert sorted(p.name for p in out.iterdir()) == ["a.run1.json", "a.run2.json"]
    saved = json.loads((out / "a.run2.json").read_text(encoding="utf-8"))
    assert saved["reel"] == "a" and saved["run"] == 2

    assert run_folder(reels, out, 2, client) == (0, 2, 2, 0)
    assert len(client.requests) == 2

    monkeypatch.setenv("DIRECT_FPS", "2")  # new config, so the cache no longer counts
    assert run_folder(reels, out, 1, client)[:2] == (1, 0)
    assert "loaded_words=2" in capsys.readouterr().out


def test_same_name_different_extension_is_refused(tmp_path):
    for name in ("a.mp4", "a.mov"):
        (tmp_path / name).touch()
    with pytest.raises(ValueError, match="share a name"):
        run_folder(tmp_path, tmp_path / "out", client=FakeGemini())


def test_cli_prints_json(reel, monkeypatch, capsys):
    monkeypatch.setattr(direct_mllm, "make_client", FakeGemini)
    assert direct_mllm.main([str(reel)]) == 0
    assert json.loads(capsys.readouterr().out)["method"] == "direct"


def test_busy_model_switches_to_the_fallback(reel):
    client = FakeGemini(api_error(503), json.dumps(GOOD_ANSWER))
    result = analyze_direct(reel, client, fallback="backup")
    assert [r["model"] for r in client.requests] == ["gemini-3.8-flash", "backup"]
    assert result["model"] == "backup"
    assert result["config_id"] == direct_mllm.config_id("backup", 4.0)


def test_lost_connection_is_caught_with_the_real_library(reel, monkeypatch):
    """Uses Google's real client on a closed local port, to notice if it changes its web library."""
    monkeypatch.undo()  # the fixture blocks real clients; this one can only reach this computer
    monkeypatch.setattr(direct_mllm.time, "sleep", lambda seconds: None)
    client = genai.Client(api_key="fake-key", http_options=types.HttpOptions(
        base_url="http://127.0.0.1:1", timeout=300))
    with pytest.raises(ModelBusy, match="Could not reach"):
        analyze_direct(reel, client)


def slow_client(slow_model):
    """A client where one model hangs until the test releases it."""
    client, release = FakeGemini(), threading.Event()
    answer = client.models.generate_content

    def generate(**request):
        if request["model"] == slow_model:
            release.wait(10)
        return answer(**request)

    client.models.generate_content = generate
    return client, release


def test_slow_model_loses_the_race(reel, monkeypatch):
    monkeypatch.setattr(direct_mllm, "HEDGE_SECONDS", 0.05)
    client, release = slow_client("gemini-3.8-flash")
    result = analyze_direct(reel, client, fallback="backup")
    release.set()
    assert result["model"] == "backup"


def test_main_model_can_still_win_the_race(reel, monkeypatch):
    monkeypatch.setattr(direct_mllm, "HEDGE_SECONDS", 0.05)
    client, release = slow_client("backup")
    answer = client.models.generate_content
    asked_backup = threading.Event()

    def generate(**request):
        if request["model"] == "backup":
            asked_backup.set()
        else:
            assert asked_backup.wait(10)  # the main model answers only after the race has started
        return answer(**request)

    client.models.generate_content = generate
    result = analyze_direct(reel, client, fallback="backup")
    release.set()
    assert result["model"] == "gemini-3.8-flash"


def test_fast_main_model_never_wakes_the_backup(reel):
    client = FakeGemini()
    assert analyze_direct(reel, client, fallback="backup")["model"] == "gemini-3.8-flash"
    assert len(client.requests) == 1


def test_fallback_is_not_used_for_bad_requests(reel):
    client = FakeGemini(api_error(400))
    with pytest.raises(ModelError):
        analyze_direct(reel, client, fallback="backup")
    assert len(client.requests) == 1


def test_command_line_never_switches_models(reel, tmp_path):
    client = FakeGemini(api_error(503))
    assert run_folder(reel, tmp_path, client=client)[2] == 1
    assert {r["model"] for r in client.requests} == {"gemini-3.8-flash"}
