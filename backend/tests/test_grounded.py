import json
import subprocess

import pytest
from conftest import FakeGemini

import check_evidence
import direct_mllm
import measure
from direct_mllm import analyze_direct, config_id, run_folder


@pytest.fixture(scope="module")
def eventful_reel(tmp_path_factory):
    """6 s: hard cut at 3 s; a quiet tone, silence from 2 s to 4 s, then a loud tone."""
    path = tmp_path_factory.mktemp("events") / "events.mp4"
    sound = "sin(2*PI*300*t)*(0.05*lt(t,2)+0.7*gte(t,4))"
    subprocess.run(["ffmpeg", "-y", "-v", "error",
                    "-f", "lavfi", "-i", "testsrc=duration=3:size=160x120:rate=10",
                    "-f", "lavfi", "-i", "color=red:duration=3:size=160x120:rate=10",
                    "-f", "lavfi", "-i", f"aevalsrc='{sound}':d=6",
                    "-filter_complex", "[0][1]concat=n=2:v=1[v]", "-map", "[v]", "-map", "2:a",
                    "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def test_measures_the_real_events(eventful_reel):
    found = measure.measure(eventful_reel)
    assert found["cuts"] == [pytest.approx(3.0, abs=0.15)]
    assert found["jumps"] == [pytest.approx(4.0, abs=0.15)]
    assert found["silences"] == [(pytest.approx(2.0, abs=0.15), pytest.approx(4.0, abs=0.15))]


def test_reel_without_sound(tmp_path, reel):
    silent = tmp_path / "silent.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(reel), "-an", "-c", "copy", str(silent)], check=True)
    assert measure.measure(silent) == {"cuts": [], "jumps": [], "silences": []}


def test_long_lists_are_shortened():
    text = measure.as_prompt({"cuts": list(range(100)), "jumps": [], "silences": [(1, 2.5)]})
    assert "(first 60 of 100)" in text and "jumps: none found" in text and "1.0-2.5 s" in text


def test_grounded_only_adds_the_list(eventful_reel):
    client = FakeGemini()
    plain, grounded = analyze_direct(eventful_reel, client), analyze_direct(eventful_reel, client, grounded=True)
    first, second = client.requests
    prompts = [r["contents"].parts[1].text for r in client.requests]
    assert prompts[1].startswith(prompts[0]) and "Cuts: 3.0 s" in prompts[1]
    assert first["config"] == second["config"]  # same system prompt and settings
    assert (plain["method"], grounded["method"]) == ("direct", "grounded")
    assert plain["config_id"] == config_id("gemini-3.8-flash", 4.0) != grounded["config_id"]


def test_both_racing_models_get_the_list(eventful_reel, monkeypatch):
    from test_direct import api_error
    client = FakeGemini(api_error(503), client_answer())
    result = analyze_direct(eventful_reel, client, fallback="backup", grounded=True)
    assert result["model"] == "backup" and result["method"] == "grounded"
    assert all("Cuts: 3.0 s" in r["contents"].parts[1].text for r in client.requests)


def client_answer():
    from conftest import GOOD_ANSWER
    return json.dumps(GOOD_ANSWER)


def test_grounded_needs_the_sound(reel):
    with pytest.raises(ValueError):
        analyze_direct(reel, FakeGemini(), audio=False, grounded=True)


def test_cut_check_refuses_grounded_results(reel, tmp_path, capsys):
    out = tmp_path / "grounded"
    assert run_folder(reel, out, client=FakeGemini(), grounded=True)[0] == 1
    assert check_evidence.main([str(out), str(reel.parent)]) == 1
    assert "was given the list" in capsys.readouterr().err
