"""The ReelCheck result writer: levels, evidence, and that compare.py's format checks pass."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reelcheck_results as rr  # noqa: E402

CFG = {"recipe": {}, "thresholds": {"selective_editing": 0.5, "loaded_language": 0.4,
                                    "emotional_framing": 0.5, "exaggeration": 0.5}}


def test_level_bands():
    assert rr.level(0.39, 0.4) == 0
    assert rr.level(0.4, 0.4) == 1
    assert rr.level(0.65, 0.4) == 2
    assert rr.level(0.99, 0.4) == 3
    assert rr.level(1.0, 0.4) == 3
    assert rr.level(float("nan"), 0.4) == 0


def row_and_rec():
    rec = {"clip_id": "reel07", "video": {"duration": 12.0}}
    row = {"evidence": {
        "loaded_language": {"t": 3.0, "source": "caption", "text": "They are lying to you"},
        "exaggeration": None,
        "emotional_framing": {"moments": [{"start": 0, "end": 5, "channel": "audio", "what": "scary music"}]},
        "selective_editing": {"cut_times_mid_speech": [4.2], "starts_mid_speech": False, "ends_mid_speech": False,
                              "cuts": 1, "cuts_per_s": 0.08},
    }}
    return row, rec


def test_result_is_valid_and_has_evidence_for_every_positive():
    row, rec = row_and_rec()
    scores = {"selective_editing": 0.9, "loaded_language": 0.5, "emotional_framing": 0.6, "exaggeration": 0.1}
    r = rr.to_result(row, rec, scores, CFG, "abc", 3.0)
    assert r["valid"] and r["method"] == "zeroshot" and r["reel"] == "reel07"
    assert r["scores"] == {"selective_edits": 3, "loaded_words": 1, "emotional_cues": 1, "exaggeration": 0}
    assert {e["category"] for e in r["evidence"]} == {"selective_edits", "loaded_words", "emotional_cues"}
    assert not [w for w in r["warnings"] if "no evidence" in w]
    caption = [e for e in r["evidence"] if e["category"] == "loaded_words"][0]
    assert caption["channel"] == "visual"


def test_all_zero_has_no_evidence():
    row, rec = row_and_rec()
    r = rr.to_result(row, rec, dict.fromkeys(CFG["thresholds"], 0.0), CFG, "abc", 1.0)
    assert r["valid"] and r["evidence"] == [] and set(r["scores"].values()) == {0}
