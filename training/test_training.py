"""python -m pytest training (from the repo root). No datasets needed: small made-up examples."""
import json

import labels
import sources
from rubric import validate_result


def test_the_level_rule():
    assert [labels.level(points) for points in (0, 1, 1.5, 2, 3, 3.5, 4, 9)] == [0, 1, 1, 2, 2, 2, 3, 3]


def test_an_answer_passes_the_same_checks_as_a_model_answer():
    answer = labels.answer([
        {"category": "loaded_words", "start": 2, "end": 4, "evidence": "\"PATHETIC\" on screen"},
        {"category": "loaded_words", "start": 5, "end": 6, "evidence": "\"coward\" on screen"},
        {"category": "emotional_cues", "start": 0, "end": 20, "weight": 3, "evidence": "Ominous music throughout"},
    ], "Insults on screen over ominous music.")
    result = validate_result(json.dumps(answer), duration=20)
    assert result["valid"] and result["warnings"] == []
    assert result["scores"] == {"selective_edits": 0, "loaded_words": 2, "emotional_cues": 2, "exaggeration": 0}
    assert {e["channel"] for e in result["evidence"]} == {"transcript", "audio"}


def test_one_phrase_marked_as_two_techniques_counts_once():
    marks = [{"category": "loaded_words", "start": 0, "end": 8, "quote": "PATHETIC"},
             {"category": "loaded_words", "start": 0, "end": 8, "quote": "PATHETIC"},
             {"category": "loaded_words", "start": 4, "end": 12, "quote": "ETIC and"},
             {"category": "exaggeration", "start": 0, "end": 8, "quote": "PATHETIC"}]
    merged = sources.merge(marks)
    assert [(m["category"], m["start"], m["end"], m["quote"]) for m in merged] == [
        ("exaggeration", 0, 8, "PATHETIC"), ("loaded_words", 0, 12, "PATHETIC and")]


def test_a_mark_a_little_off_is_moved_to_its_quote():
    text = "WHEN TRUMP IS REELECTED THERE WILL BE BLOOD!"
    mark = {"category": "loaded_words", "start": 23, "end": 43, "quote": "THERE WILL BE BLOOD!"}  # really 24
    assert sources.place(mark, text)["start"] == 24
    assert sources.place({**mark, "quote": "not in it"}, text) is None
