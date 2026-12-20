import json
import math

import pytest

import compare
from compare import f1_present, load_csv, mean_abs_error, quadratic_kappa
from rubric import CATEGORY_IDS

HEADER = "reel," + ",".join(CATEGORY_IDS) + "\n"


@pytest.mark.parametrize("a, b, expected", [
    ([1, 2, 3], [1, 2, 3], 1.0),
    # Worked by hand: squared differences sum to 1; by chance we'd expect 5/3. 1 - 1/(5/3) = 0.4
    ([1, 2, 1], [1, 2, 2], 0.4),
    # Squared differences sum to 2, expected 56/7 = 8. 1 - 2/8 = 0.75
    ([1, 2, 3, 1, 2, 2, 3], [1, 2, 3, 1, 2, 3, 2], 0.75),
    ([0, 3], [3, 0], -1.0),
    ([0, 0, 0], [0, 1, 2], 0.0),
])
def test_kappa_known_values(a, b, expected):
    assert quadratic_kappa(a, b) == pytest.approx(expected)
    assert quadratic_kappa(b, a) == pytest.approx(expected)


def test_kappa_undefined():
    assert math.isnan(quadratic_kappa([], []))
    assert math.isnan(quadratic_kappa([0, 0], [0, 0]))


def test_f1_and_mae():
    # 1 hit, 1 false alarm, 1 miss: 2*1 / (2 + 2)
    assert f1_present([2, 0, 1, 0], [1, 3, 0, 0]) == 0.5
    assert math.isnan(f1_present([0, 0], [0, 0]))
    assert mean_abs_error([0, 1, 3], [1, 1, 1]) == 1


def test_load_csv(tmp_path):
    path = tmp_path / "labels.csv"
    path.write_text(HEADER + "Reel01.mp4,0,1,2,3\nreel02,,,,\n", encoding="utf-8-sig")
    assert load_csv(path) == {"reel01": [0, 1, 2, 3]}


@pytest.mark.parametrize("text", [
    HEADER + "a,0,1,,3\n", HEADER + "a,0,1,4,3\n", HEADER + "a,0,0,0,0\na.mp4,0,0,0,0\n", "reel,other\na,1\n",
])
def test_bad_csv_is_an_error(tmp_path, text):
    path = tmp_path / "labels.csv"
    path.write_text(text)
    with pytest.raises(ValueError):
        load_csv(path)


def save(folder, reel, run, vector, config="c1"):
    folder.mkdir(exist_ok=True)
    (folder / f"{reel}.run{run}.json").write_text(json.dumps(
        {"reel": reel, "run": run, "scores": dict(zip(CATEGORY_IDS, vector)), "config_id": config}))


def test_reports(tmp_path, capsys):
    human = tmp_path / "human.csv"
    human.write_text(HEADER + "a,0,1,2,0\nb,1,2,1,0\nc,3,0,0,0\n")
    direct, text = tmp_path / "direct", tmp_path / "text"
    for reel, vector in {"a": [0, 1, 2, 0], "b": [1, 2, 1, 0], "c": [3, 0, 0, 0]}.items():
        save(direct, reel, 1, vector)
        save(text, reel, 1, [0, 0, 0, 0])
    save(direct, "a", 2, [1, 1, 2, 0])
    save(direct, "b", 2, [1, 2, 1, 0], config="c2")

    assert compare.main(["--human", str(human), "--methods", str(direct), str(text)]) == 0
    out = capsys.readouterr().out
    for title in ("direct vs human", "text vs human", "direct vs text (head to head)"):
        assert title in out
    assert "mixes 2 configs" in out and "n/a" in out

    assert compare.main(["--consistency", str(direct)]) == 0
    out = capsys.readouterr().out
    assert "2 reels, 2 runs" in out and "50%" in out

    assert compare.main(["--agreement", str(human), str(human)]) == 0
    assert "1.00" in capsys.readouterr().out
    assert compare.main(["--consistency", str(text)]) == 1
