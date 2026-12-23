"""Model-free tests: rules, text units, thresholds, OCR filter. Run: python -m pytest tests -q"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import evaluate  # noqa: E402
import score  # noqa: E402
import transcribe  # noqa: E402


def rec(words=(), cuts=(), ocr=(), vad=None, windows=(), duration=10.0, segments=None):
    words = [{"w": w, "start": s, "end": e, "p": 1.0} for w, s, e in words]
    if vad is None:
        vad = [{"start": words[0]["start"], "end": words[-1]["end"]}] if words else []
    if segments is None:
        segments = [{"start": words[0]["start"], "end": words[-1]["end"], "text": " ".join(w["w"] for w in words),
                     "emotion": None}] if words else []
    return {"clip_id": "x", "speech": {"has_speech": bool(words), "words": words, "vad": vad, "segments": segments},
            "music": {"windows": list(windows), "drops": []},
            "video": {"duration": duration, "cuts": list(cuts), "ocr": list(ocr), "faces": {}}}


SENTENCE = [("I", 1.0, 1.2), ("said", 1.25, 1.5), ("the", 1.55, 1.7), ("plan", 1.75, 2.1),
            ("was", 2.15, 2.4), ("bad.", 2.45, 2.9)]


def test_no_cuts_no_editing():
    s, info = score.editing_features(rec(SENTENCE))
    assert s == 0 and info["cuts"] == 0


def test_cut_inside_word_counts_as_mid_speech():
    s, info = score.editing_features(rec(SENTENCE, cuts=[1.9]))
    assert info["cuts_mid_word"] == 1 and info["cuts_mid_speech"] == 1 and s > 0.7


def test_cut_between_words_mid_sentence():
    _, info = score.editing_features(rec(SENTENCE, cuts=[1.52]))
    assert info["cuts_mid_word"] == 0 and info["cuts_mid_speech"] == 1


def test_cut_after_sentence_end_is_fine():
    words = SENTENCE + [("Next", 3.6, 3.9), ("one.", 3.95, 4.2)]
    s, info = score.editing_features(rec(words, cuts=[3.3]))
    assert info["cuts_mid_speech"] == 0 and s == 0


def test_text_units_split_sentences_and_add_captions():
    words = [("Hello", 0.1, 0.3), ("there.", 0.35, 0.6), ("Bye", 1.0, 1.2)]
    us = score.text_units(rec(words, ocr=[{"t": 2.0, "text": "WAKE UP NOW"}, {"t": 3.0, "text": "LOL"}]))
    assert [u["text"] for u in us] == ["Hello there.", "Bye", "Wake up now"]
    assert us[2]["source"] == "caption"


def test_emotional_cues_need_no_target():
    """The rubric scores production choices; a music-only vibe edit is not damped any more."""
    windows = [{"t0": 0, "t1": 5, "label": "scary", "probs": {"scary": 0.9}}]
    no_target, _ = score.emotional_features(rec(windows=windows))
    with_target, _ = score.emotional_features(rec(windows=windows, ocr=[{"t": 1, "text": "they lied"}]))
    assert no_target > 0.4 and abs(no_target - with_target) < 0.05


def test_rapid_cuts_are_an_emotional_cue_not_an_edit():
    cuts = [i * 0.5 for i in range(1, 20)]          # 2 cuts a second, no speech
    edit, _ = score.editing_features(rec(cuts=cuts))
    emo, info = score.emotional_features(rec(cuts=cuts))
    assert edit < 0.1 and emo > 0.4 and info["rapid_cuts"] == 1.0


def test_loudness_events():
    sr = 1000
    quiet, loud = np.full(4 * sr, 0.02, np.float32), np.full(3 * sr, 0.2, np.float32)
    drops = transcribe.loudness_events(np.concatenate([quiet, loud]), sr)
    assert drops["drops"] == [4.0] and not drops["swells"]
    ramp = (0.02 * 10 ** (np.linspace(0, 16, 4 * sr) / 20)).astype(np.float32)   # +16 dB over 4 s
    swell = transcribe.loudness_events(np.concatenate([quiet, ramp, np.full(sr, ramp[-1])]), sr)
    assert swell["swells"] and not swell["drops"]
    bang = np.concatenate([quiet, np.full(int(0.1 * sr), 0.5, np.float32), quiet])
    assert transcribe.loudness_events(bang, sr)["hits"] == [4.0]


def test_zoom_scale_sees_a_punch_in():
    import cv2
    rng = np.random.default_rng(0)
    img = cv2.GaussianBlur((rng.random((640, 360)) * 255).astype(np.uint8), (5, 5), 0)
    big = cv2.resize(img, None, fx=1.25, fy=1.25)
    y, x = (big.shape[0] - 640) // 2, (big.shape[1] - 360) // 2
    assert abs(transcribe.zoom_scale(img, big[y:y + 640, x:x + 360]) - 1.25) < 0.05
    assert abs(transcribe.zoom_scale(img, img) - 1.0) < 0.02


def test_best_threshold_sits_between_classes():
    y = np.array([0, 0, 1, 1])
    s = np.array([0.1, 0.2, 0.6, 0.9])
    t = evaluate.best_threshold(y, s)
    assert 0.2 < t < 0.6


def test_auc():
    assert evaluate.auc(np.array([0, 1]), np.array([0.2, 0.8])) == 1.0
    assert np.isnan(evaluate.auc(np.array([1, 1]), np.array([0.2, 0.8])))


def test_ocr_filter():
    assert transcribe.keep_ocr("NEVER GIVE UP", 0.9)
    assert not transcribe.keep_ocr("298:E0:00:00", 0.9)
    assert not transcribe.keep_ocr("@someone", 0.95)
    assert not transcribe.keep_ocr("TikTok", 0.99)
    assert not transcribe.keep_ocr("NEVER GIVE UP", 0.5)


def test_same_text_handles_ocr_flicker():
    assert transcribe.same_text("NEED THIS", "YOU NEED THIS")
    assert not transcribe.same_text("YOU NEED THIS", "LIMITED STOCK")
