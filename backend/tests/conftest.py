"""Shared fixtures: small synthetic videos and a fake Gemini. No test touches the network."""
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
for name in ("DIRECT_MODEL", "DIRECT_FPS", "DIRECT_INLINE_MAX_MB", "DIRECT_THINKING",
             "DIRECT_FALLBACK_MODEL", "DIRECT_QUICK_MODEL", "LOCAL_FPS", "LOCAL_THINKING", "LOCAL_TILES", "LOCAL_IMAGE_TOKENS", "LOCAL_SECRET",
             "MAX_UPLOAD_MB", "MAX_VIDEO_SECONDS", "REELS_PER_IP_PER_DAY"):
    os.environ[name] = ""  # empty = use the default, and a local .env can't override it
os.environ["GEMINI_API_KEY"] = "fake-key"

from google import genai  # noqa: E402
from google.genai import types  # noqa: E402

import direct_mllm  # noqa: E402

GOOD_ANSWER = {
    "scores": {"selective_edits": 0, "loaded_words": 2, "emotional_cues": 1, "exaggeration": 0},
    "evidence": [
        {"category": "loaded_words", "start": 0.5, "end": 1.2, "channel": "transcript",
         "evidence": "\"They ALWAYS lie\""},
        {"category": "emotional_cues", "start": 1.0, "end": 1.5, "channel": "audio",
         "evidence": "bass drop"},
    ],
    "summary": "Uses charged words over a bass drop.",
}


class FakeGemini:
    """Stands in for genai.Client. `answers` are returned in order, the last one repeats;
    an exception in the list is raised instead."""

    def __init__(self, *answers, states=("PROCESSING", "ACTIVE")):
        self.answers = list(answers) or [json.dumps(GOOD_ANSWER)]
        self.states = list(states)
        self.requests, self.uploads, self.deleted = [], [], []
        self.models = SimpleNamespace(generate_content=self._generate)
        self.files = SimpleNamespace(
            upload=self._upload, get=lambda name: self._file(),
            delete=lambda name: self.deleted.append(name))

    def _generate(self, **request):
        self.requests.append(request)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(text=answer, usage_metadata=SimpleNamespace(
            prompt_token_count=100, candidates_token_count=20,
            thoughts_token_count=None, total_token_count=120))

    def _upload(self, file, config):
        self.uploads.append((len(file.read()), config.mime_type))
        return self._file()

    def _file(self):
        state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        return types.File(name="files/abc", uri="https://files/abc", state=state)


@pytest.fixture(autouse=True)
def no_network_no_waiting(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("a test tried to create a real Gemini client")
    monkeypatch.setattr(genai, "Client", blocked)
    monkeypatch.setattr(direct_mllm.time, "sleep", lambda seconds: None)


def make_video(path, seconds=2, size="160x120"):
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error",
         "-f", "lavfi", "-i", f"testsrc=duration={seconds}:size={size}:rate=10",
         "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
         "-pix_fmt", "yuv420p", "-shortest", str(path)], check=True)
    return path


@pytest.fixture(scope="session")
def reel(tmp_path_factory):
    return make_video(tmp_path_factory.mktemp("video") / "reel 😱.mp4")


@pytest.fixture(scope="session")
def long_reel(tmp_path_factory):
    return make_video(tmp_path_factory.mktemp("video") / "long.mp4", seconds=185, size="32x32")
