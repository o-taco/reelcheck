"""Turns outside datasets into one shape, with our categories instead of theirs.

Every dataset becomes a list of "pieces": a bit of text that a synthetic reel will say or show, with the
phrases a human marked, already in our categories:

    {"id": "semeval2021-train-154", "source": "semeval2021", "split": "train",
     "kind": "caption",                       # caption: shown on screen. speech: said by the voice.
     "text": "PATHETIC ...",
     "marks": [{"category": "loaded_words", "start": 0, "end": 8, "quote": "PATHETIC"}]}

Pieces have no scores. A reel is made of several pieces plus effects, so its scores are worked out when the
reel is built (labels.py), from everything in it.

Only techniques that match our rubric are kept (MAPPING). The rest (Doubt, Slogans, Whataboutism...) are
dropped: they aren't in our rubric, so a piece with only those counts as 0 for us, which is right.

    python sources.py ../datasets/semeval2021 --out ../datasets/pieces.jsonl
"""
import argparse
import json
from pathlib import Path

# Their technique -> our category. Both partners should agree on this table (README, "Training data").
MAPPING = {
    # SemEval 2020 (news), 2021 (memes) and 2023 (news) spell these a little differently.
    "Loaded Language": "loaded_words",
    "Loaded_Language": "loaded_words",
    "Name calling/Labeling": "loaded_words",
    "Name_Calling,Labeling": "loaded_words",
    "Name_Calling-Labeling": "loaded_words",
    "Exaggeration/Minimisation": "exaggeration",
    "Exaggeration,Minimisation": "exaggeration",
    "Exaggeration-Minimisation": "exaggeration",
}
# Not mapped on purpose: "Appeal to fear/prejudice" is about the words, but our emotional_cues is about
# production (music, zooms, sound effects). No dataset labels that, so labels.py makes it with ffmpeg.

SEMEVAL2021_FILES = {"train": "training_set_task2.txt", "dev": "dev_set_task2.txt", "test": "test_set_task2.txt"}


def semeval2021(folder):
    """The memes of SemEval-2021 Task 6, subtask 2 (text with marked phrases). Their text becomes captions."""
    pieces = []
    for split, name in SEMEVAL2021_FILES.items():
        for meme in json.loads((Path(folder) / name).read_text(encoding="utf-8")):
            text = meme["text"].strip()
            shift = len(meme["text"]) - len(meme["text"].lstrip())  # the marks count from the unstripped text
            marks = [{"category": MAPPING[label["technique"]], "start": label["start"] - shift,
                      "end": label["end"] - shift, "quote": label["text_fragment"]}
                     for label in meme.get("labels", []) if label["technique"] in MAPPING]
            marks = [fixed for mark in marks if (fixed := place(mark, text))]
            pieces.append({"id": f"semeval2021-{split}-{meme['id']}", "source": "semeval2021", "split": split,
                           "kind": "caption", "text": text, "marks": merge(marks)})
    return pieces


def place(mark, text):
    """The mark, with start and end where its quote really is. A few labels in the datasets are a
    character or two off; the quote is what the annotator meant. None if the quote isn't in the text."""
    if text[mark["start"]:mark["end"]] == mark["quote"]:
        return mark
    places = [i for i in range(len(text)) if text.startswith(mark["quote"], i)]
    if not mark["quote"] or not places:
        return None
    start = min(places, key=lambda i: abs(i - mark["start"]))
    return {**mark, "start": start, "end": start + len(mark["quote"])}


def merge(marks):
    """One mark per phrase and category: "PATHETIC" marked as both Loaded Language and Name Calling
    is one loaded word, not two. Overlapping marks of the same category become one."""
    merged = []
    for mark in sorted(marks, key=lambda m: (m["category"], m["start"], -m["end"])):
        last = merged[-1] if merged else None
        if last and last["category"] == mark["category"] and mark["start"] < last["end"]:
            if mark["end"] > last["end"]:  # partly overlapping: stretch the first
                last["quote"] += mark["quote"][last["end"] - mark["start"]:]
                last["end"] = mark["end"]
            continue
        merged.append(dict(mark))
    return sorted(merged, key=lambda m: (m["start"], m["category"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("semeval2021", help="folder with SemEval-2021 Task 6's *_task2.txt files")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    pieces = semeval2021(args.semeval2021)
    with open(args.out, "w", encoding="utf-8") as out:
        for piece in pieces:
            out.write(json.dumps(piece, ensure_ascii=False) + "\n")
    for split in SEMEVAL2021_FILES:
        chosen = [p for p in pieces if p["split"] == split]
        counts = {c: sum(m["category"] == c for p in chosen for m in p["marks"]) for c in ("loaded_words", "exaggeration")}
        print(f"{split}: {len(chosen)} pieces, marks {counts}")


if __name__ == "__main__":
    main()
