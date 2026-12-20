import json

import pytest
from conftest import GOOD_ANSWER

from rubric import CATEGORY_IDS, OUTPUT_FORMAT, rubric_text, score_vector, validate_result

ZEROS = {c: 0 for c in CATEGORY_IDS}


def with_evidence(**changes):
    item = {"category": "loaded_words", "start": 1, "end": 2, "channel": "transcript", "evidence": "x"}
    return {"scores": {**ZEROS, "loaded_words": 1}, "evidence": [{**item, **changes}], "summary": ""}


def test_prompt_mentions_every_category():
    for cid in CATEGORY_IDS:
        assert cid in rubric_text() and cid in OUTPUT_FORMAT


def test_good_answer_is_clean():
    result = validate_result(json.dumps(GOOD_ANSWER), 2)
    assert result["valid"] and result["warnings"] == [] and len(result["evidence"]) == 2
    assert score_vector(result) == [0, 2, 1, 0]


@pytest.mark.parametrize("raw", [
    "", "not json", "{", "}{", "null", "[]", "[1, 2]", "42", None, 7, b"\xff", "[" * 100_000,
    '{"scores": []}', '{"scores": {"loaded_words": NaN}}', {"scores": None, "evidence": 5},
    {"scores": {c: True for c in CATEGORY_IDS}}, {"scores": {c: float("inf") for c in CATEGORY_IDS}},
    {"scores": {c: 10 ** 400 for c in CATEGORY_IDS}},
])
def test_bad_output_never_raises_and_is_not_valid(raw):
    result = validate_result(raw, 10)
    assert result["scores"] == ZEROS
    assert not result["valid"] and result["warnings"]


def test_fenced_json_is_read():
    raw = "Here you go:\n```json\n" + json.dumps(GOOD_ANSWER) + "\n```"
    assert score_vector(validate_result(raw, 2)) == [0, 2, 1, 0]


def test_scores_are_clamped():
    scores = dict(zip(CATEGORY_IDS, [9, -2, "2", 1.2]))
    result = validate_result({"scores": scores}, 10)
    assert score_vector(result) == [3, 0, 2, 1] and result["valid"]


def test_one_missing_score_is_not_valid():
    assert not validate_result({"scores": {"loaded_words": 1}})["valid"]


@pytest.mark.parametrize("changes", [
    {"category": "nope"}, {"category": ["list"]}, {"channel": "smell"}, {"evidence": "  "},
    {"start": "soon"}, {"start": None}, {"start": -1}, {"start": 3, "end": 2}, {"start": 11, "end": 12},
])
def test_bad_evidence_is_dropped(changes):
    result = validate_result(with_evidence(**changes), 10)
    assert result["evidence"] == []
    assert any("dropped" in w for w in result["warnings"])
    assert "loaded_words: score 1 with no evidence" in result["warnings"]


def test_timestamps_are_repaired():
    item = validate_result(with_evidence(start="0:08", end=99), 10)["evidence"][0]
    assert (item["start"], item["end"]) == (8, 10)
