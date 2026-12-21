import json
import subprocess

import pytest
from conftest import FakeGemini

import check_evidence
from direct_mllm import analyze_direct, config_id, run_folder


def streams(path):
    done = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
                           "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    return done.stdout.split()


def test_no_audio_sends_a_silent_copy(reel, tmp_path):
    client = FakeGemini()
    result = analyze_direct(reel, client, audio=False)
    sent = tmp_path / "sent.mp4"
    sent.write_bytes(client.requests[0]["contents"].parts[0].inline_data.data)
    assert streams(reel) == ["video", "audio"] and streams(sent) == ["video"]
    assert result["method"] == "direct_noaudio" and result["audio"] is False
    assert result["reel"] == reel.stem


def test_no_audio_is_cached_separately(reel, tmp_path):
    assert config_id("m", 4) != config_id("m", 4, audio=False)
    client = FakeGemini()
    run_folder(reel, tmp_path, client=client)
    assert run_folder(reel, tmp_path, client=client, audio=False)[0] == 1  # not "cached"


@pytest.fixture(scope="session")
def cut_reel(tmp_path_factory):
    """4 seconds: a test pattern, then a hard cut to plain red at 2.0 s."""
    path = tmp_path_factory.mktemp("cut") / "cut.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error",
                    "-f", "lavfi", "-i", "testsrc=duration=2:size=160x120:rate=10",
                    "-f", "lavfi", "-i", "color=red:duration=2:size=160x120:rate=10",
                    "-filter_complex", "[0][1]concat=n=2:v=1", "-pix_fmt", "yuv420p", str(path)],
                   check=True)
    return path


def test_finds_the_real_cut(cut_reel):
    cuts = check_evidence.find_cuts(cut_reel)
    assert len(cuts) == 1 and cuts[0] == pytest.approx(2.0, abs=0.15)


def test_chance():
    # A 1 s window in a 10 s reel with one cut at 5 s: positions 3.5 to 5.5 hit, about 2 of 9 s.
    assert check_evidence.chance([5.0], 1, 10) == pytest.approx(21 / 91)


def test_check_report(cut_reel, tmp_path, capsys):
    results = tmp_path / "results"
    results.mkdir()
    claim = {"category": "selective_edits", "channel": "visual", "evidence": "cut"}
    (results / "cut.run1.json").write_text(json.dumps({
        "reel": "cut", "duration": 4.0,
        "evidence": [{**claim, "start": 1.9, "end": 2.1}, {**claim, "start": 3.6, "end": 3.6}],
    }))
    assert check_evidence.main([str(results), str(cut_reel.parent)]) == 0
    out = capsys.readouterr().out
    assert "1 of 2 claimed cuts (50%) match a real cut" in out


def test_thinking_level(reel, monkeypatch, capsys):
    client = FakeGemini()
    analyze_direct(reel, client)
    assert client.requests[0]["config"].thinking_config is None  # default: leave it to the model
    monkeypatch.setenv("DIRECT_THINKING", "Low")
    result = analyze_direct(reel, client)
    assert client.requests[1]["config"].thinking_config.thinking_level == "LOW"
    assert result["thinking"] == "low"
    assert result["config_id"] == config_id("gemini-3.8-flash", 4.0, thinking="low") != config_id("gemini-3.8-flash", 4.0)
    assert "gemini-3.8-flash 0s" in capsys.readouterr().err  # the timing line for the server log


def test_bad_thinking_level(reel, monkeypatch):
    monkeypatch.setenv("DIRECT_THINKING", "minimal")  # Gemini 3.8 Flash refuses this one
    with pytest.raises(ValueError):
        analyze_direct(reel, FakeGemini())
