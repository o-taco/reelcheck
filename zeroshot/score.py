"""Score cached transcriptions with off-the-shelf models. Nothing is trained.

Each technique gets several components between 0 and 1, kept as separate columns so the
evaluation can pick which one (or their mean) works, using only the threshold half:

  loaded_language   ll_qcri   QCRI propaganda BERT, P(Loaded_Language or Name_Calling) on any token
                    ll_meme   SemEval-2024 meme model, Loaded Language / Name calling (optional)
                    ll_nli    zero-shot NLI, "uses emotionally loaded words or insults"
  exaggeration      ex_qcri   QCRI P(Exaggeration,Minimisation) on any token
                    ex_meme   meme model, Exaggeration/Minimisation (optional)
                    ex_nli    zero-shot NLI, "exaggerates or makes an absolute claim"
  emotional_framing ef_nli    NLI on a plain-words description of the production cues below
                    ef_feat   rule: the production cues rubric.py lists that can be measured: intense music,
                              bass drops, volume swells, impact sounds, punch-in zooms, rapid cuts, flashing
                              or all-caps captions. Not slow-mo (no reliable rule). Not tone of voice or the
                              words: the rubric scores feeling pushed "beyond what is said".
                    (ef_meme, the meme model's Appeal to Emotions on the text, is still computed but no
                    longer in the recipe: it reads the words, which the rubric scores elsewhere.)
  selective_editing se_rule   rule: cuts inside continuous speech or words, clip starts/ends mid-speech,
                              music jumps at cuts. Not the cut rate: rubric.py lists rapid cuts as an
                              emotional cue, so it counts there.

Clip score for a text model = max over text units (transcript sentences and on-screen captions).
"""
import math
import re

import numpy as np
import torch

import models

LABELS = ["selective_editing", "loaded_language", "emotional_framing", "exaggeration"]
COMPONENTS = {
    "selective_editing": ["se_rule"],
    "loaded_language": ["ll_qcri", "ll_meme", "ll_nli"],
    "emotional_framing": ["ef_nli", "ef_feat"],
    "exaggeration": ["ex_qcri", "ex_meme", "ex_nli"],
}
# Default combination before any labels exist: mean of the available components.
H_LOADED = "This text uses emotionally loaded words or insults."
H_EXAG = "This text exaggerates or makes an absolute, overstated claim."
H_EMO = ("This video uses production choices such as dramatic music, bass drops, sound effects, "
         "zooms, rapid cuts or flashing captions to push strong feelings.")
RULES_VERSION = 2        # bump when a rule here changes: it is part of the results' config_id
BATCH = 16


# ------------------------------------------------------------------ text units
def _caseless(text):
    """Captions are often ALL CAPS; the cased models read that as acronyms."""
    return text.capitalize() if text.isupper() else text


def text_units(rec):
    """Transcript sentences (with their start time) plus each distinct on-screen caption."""
    units, cur, start = [], [], None
    for w in rec["speech"]["words"]:
        if start is None:
            start = w["start"]
        cur.append(w["w"])
        if re.search(r"[.!?]$", w["w"]):
            units.append({"t": start, "source": "speech", "text": " ".join(cur)})
            cur, start = [], None
    if cur:
        units.append({"t": start, "source": "speech", "text": " ".join(cur)})
    for o in rec["video"]["ocr"]:
        if len(o["text"].split()) >= 2:
            units.append({"t": o["t"], "source": "caption", "text": _caseless(o["text"])})
    return units


# ------------------------------------------------------------------ text models
@torch.no_grad()
def qcri_scores(texts):
    """-> (n, 2): per text, max over tokens of P(loaded or name-calling) and P(exaggeration)."""
    if not texts:
        return np.zeros((0, 2))
    model, tok = models.load_propaganda()
    tags = models.PROPAGANDA_TAGS
    ll = [tags.index("Loaded_Language"), tags.index("Name_Calling,Labeling")]
    ex = tags.index("Exaggeration,Minimisation")
    out = []
    for i in range(0, len(texts), BATCH):
        enc = tok(texts[i:i + BATCH], truncation=True, max_length=128, padding=True, return_tensors="pt")
        token_logits, _ = model(enc["input_ids"].to(models.DEVICE), enc["attention_mask"].to(models.DEVICE))
        p = token_logits.float().softmax(-1).cpu()
        real = enc["attention_mask"].bool() & (enc["input_ids"] != tok.cls_token_id) & (enc["input_ids"] != tok.sep_token_id)
        for k in range(len(p)):
            pk = p[k][real[k]]
            out.append([float(pk[:, ll].sum(-1).max()) if len(pk) else 0.0,
                        float(pk[:, ex].max()) if len(pk) else 0.0])
    return np.array(out)


@torch.no_grad()
def meme_scores(texts):
    """-> (n, 3): Loaded Language or Name calling, Exaggeration/Minimisation, Appeal to (Strong) Emotions."""
    if not texts:
        return np.zeros((0, 3))
    model, tok, nodes = models.load_meme_persuasion()
    idx = [nodes.index(n) for n in ("Loaded Language", "Name calling/Labeling",
                                    "Exaggeration/Minimisation", "Appeal to (Strong) Emotions")]
    out = []
    for i in range(0, len(texts), BATCH):
        enc = tok(texts[i:i + BATCH], truncation=True, max_length=128, padding=True, return_tensors="pt")
        p = torch.sigmoid(model(**{k: v.to(models.DEVICE) for k, v in enc.items()}).logits.float()).cpu().numpy()
        out += [[max(r[idx[0]], r[idx[1]]), r[idx[2]], r[idx[3]]] for r in p]
    return np.array(out, dtype=float)


@torch.no_grad()
def nli_scores(premises, hypothesis):
    if not premises:
        return np.zeros(0)
    model, tok, ent = models.load_nli()
    out = []
    for i in range(0, len(premises), BATCH):
        enc = tok(premises[i:i + BATCH], [hypothesis] * len(premises[i:i + BATCH]), truncation="only_first",
                  max_length=512, padding=True, return_tensors="pt")
        out += model(**{k: v.to(models.DEVICE) for k, v in enc.items()}).logits.float().softmax(-1)[:, ent].tolist()
    return np.array(out)


# ------------------------------------------------------------------ emotional framing
INTENSE_MUSIC = ("angry", "scary", "exciting", "sad")


def describe(rec):
    """A few plain sentences about the clip's production cues (not its words), as the NLI premise."""
    m, v = rec["music"], rec["video"]
    dur = max(1.0, min(v["duration"], 30))
    parts = []
    moods = [w["label"] for w in m["windows"] if w["label"] != "no music"]
    parts.append(f"The music sounds {', then '.join(dict.fromkeys(moods))}." if moods else "There is no music.")
    for key, what in (("drops", "The beat drops"), ("swells", "The sound swells"), ("hits", "A sound effect hits")):
        if m.get(key):
            parts.append(f"{what} {len(m[key])} time(s).")
    if v.get("zooms"):
        parts.append(f"The picture zooms in suddenly {len(v['zooms'])} time(s).")
    parts.append(f"There are {len(v['cuts'])} cuts in {dur:.0f} seconds.")
    if v["ocr"]:
        loud = sum(o["text"].isupper() for o in v["ocr"])
        parts.append(f"{len(v['ocr'])} different captions appear" + (f", {loud} in capital letters." if loud else "."))
    return " ".join(parts)


# How much each production cue adds, when it is fully there. Set from the rubric's list before any
# labels were looked at; evaluate.py calibrates the threshold on the total, not these.
CUE_WEIGHTS = {"music": 0.5, "rapid_cuts": 0.5, "drops": 0.4, "hits": 0.4, "zooms": 0.4,
               "swells": 0.3, "captions": 0.3}


def emotional_features(rec):
    """-> (score, info). Each cue is 0-1, combined so that any one strong cue counts and more cues
    count more (1 - product of what each leaves out). info["moments"] are the timed cues, strongest first."""
    m, v = rec["music"], rec["video"]
    dur = max(1.0, min(v["duration"], 30))
    moments = []                          # (strength, start, end, channel, what)
    music = 0.0
    for w in m["windows"]:
        if w["label"] == "no music":
            continue
        strength = sum(w["probs"].get(k, 0.0) for k in INTENSE_MUSIC)
        music = max(music, strength)
        if strength >= 0.3:
            moments.append((0.5 * strength, w["t0"], w["t1"], "audio", f"{w['label']} music"))
    for key, what in (("drops", "bass drop"), ("swells", "volume swell"), ("hits", "impact sound effect")):
        for t in m.get(key, []):
            moments.append((0.4, t, t + 1, "audio", what))
    for t in v.get("zooms", []):
        moments.append((0.4, t, t + 0.5, "visual", "punch-in zoom"))
    cut_rate = len([c for c in v["cuts"] if c < 30]) / dur
    if cut_rate > 0.5:
        moments.append((0.5 * min(1.0, cut_rate - 0.5), 0, dur, "visual", f"rapid cuts ({cut_rate:.1f} a second)"))
    caps_ocr = [o for o in v["ocr"] if o["text"].isupper() and len(o["text"].split()) >= 2]
    for o in caps_ocr:
        moments.append((0.3, o["t"], o["t"] + 1, "visual", f'all-caps caption "{o["text"][:60]}"'))
    caption_rate = len(v["ocr"]) / dur        # captions are read once a second: a new one most seconds flashes
    cues = {
        "music": min(1.0, music),
        "rapid_cuts": min(1.0, max(0.0, cut_rate - 0.5)),          # full at 1.5 cuts a second
        "drops": min(1.0, 0.5 * len(m.get("drops", []))),
        "hits": min(1.0, 0.34 * len(m.get("hits", []))),
        "zooms": min(1.0, 0.5 * len(v.get("zooms", []))),
        "swells": min(1.0, 0.5 * len(m.get("swells", []))),
        "captions": max(1.0 if caps_ocr else 0.0, min(1.0, max(0.0, caption_rate - 0.3) / 0.4)),
    }
    score = 1 - np.prod([1 - CUE_WEIGHTS[k] * x for k, x in cues.items()])
    moments.sort(key=lambda x: -x[0])
    return float(score), {**{k: round(x, 3) for k, x in cues.items()}, "cuts_per_s": round(cut_rate, 2),
                          "moments": [{"start": round(a, 2), "end": round(b, 2), "channel": c, "what": w}
                                      for _, a, b, c, w in moments[:3]]}


# ------------------------------------------------------------------ selective editing
def editing_features(rec):
    words = rec["speech"]["words"]
    cuts = [c for c in rec["video"]["cuts"] if c < 30]
    dur = max(1.0, min(rec["video"]["duration"], 30))
    mid_word = mid_speech = shifts = 0
    bad_cuts = []                     # times of cuts inside speech, for evidence
    for c in cuts:
        before = [w["label"] for w in rec["music"]["windows"] if w["t0"] <= c - 1 < w["t1"]]
        after = [w["label"] for w in rec["music"]["windows"] if w["t0"] <= c + 1 < w["t1"]]
        if before and after and before[0] != after[0]:
            shifts += 1
        if any(w["start"] + 0.05 < c < w["end"] - 0.05 for w in words):
            mid_word += 1
            mid_speech += 1          # a cut inside a word is inside continuous speech too
            bad_cuts.append(c)
            continue
        for a, b in zip(words, words[1:]):
            # speech runs across the cut: a word ends just before it and the next starts just after,
            # with no pause and no sentence end in between
            if a["end"] <= c + 0.2 and b["start"] >= c - 0.2 and b["start"] - a["end"] < 0.35 \
                    and not re.search(r"[.!?]$", a["w"]):
                mid_speech += 1
                bad_cuts.append(c)
                break
    vad = rec["speech"]["vad"]
    start_mid = bool(rec["speech"]["has_speech"] and vad and vad[0]["start"] < 0.25)
    end_mid = bool(rec["speech"]["has_speech"] and vad and vad[-1]["end"] > dur - 0.25
                   and words and not re.search(r"[.!?]$", words[-1]["w"]))
    rate = len(cuts) / dur                # reported only: rapid cuts count as an emotional cue (rubric.py)
    raw = 1.0 * mid_speech + 0.5 * mid_word + 0.4 * start_mid + 0.4 * end_mid + 0.2 * shifts
    return 1 - math.exp(-raw), {"cuts": len(cuts), "cuts_per_s": round(rate, 2), "cuts_mid_speech": mid_speech,
                                "cuts_mid_word": mid_word, "starts_mid_speech": start_mid,
                                "ends_mid_speech": end_mid, "music_shift_at_cut": shifts,
                                "cut_times_mid_speech": bad_cuts}


# ------------------------------------------------------------------ all clips
def score_records(recs, use_meme=True):
    """-> list of dicts: components, final scores, and evidence for each clip."""
    models.use_threads()
    units = [text_units(r) for r in recs]
    flat = [u["text"] for us in units for u in us]
    q = qcri_scores(flat)
    me = meme_scores(flat) if use_meme else None
    nl = nli_scores(flat, H_LOADED)
    ne = nli_scores(flat, H_EXAG)
    nemo = nli_scores([describe(r) for r in recs], H_EMO)
    rows, k = [], 0
    for r, us, emo_nli in zip(recs, units, nemo):
        sl = slice(k, k + len(us))
        k += len(us)

        def top(arr):
            """Max over this clip's text units (NaN if the model was skipped, 0 if there is no text)."""
            if arr is None:
                return np.nan
            return float(arr[sl].max()) if len(us) else 0.0

        def best_unit(*arrays):
            """The text unit the models agree on most: evidence for the score."""
            arrays = [a[sl] for a in arrays if a is not None and len(us)]
            if not arrays:
                return None
            return us[int(np.argmax(np.mean(arrays, axis=0)))]

        comp = {
            "ll_qcri": top(q[:, 0] if len(q) else q), "ex_qcri": top(q[:, 1] if len(q) else q),
            "ll_meme": top(None if me is None else me[:, 0]), "ex_meme": top(None if me is None else me[:, 1]),
            "ef_meme": top(None if me is None else me[:, 2]),
            "ll_nli": top(nl), "ex_nli": top(ne), "ef_nli": float(emo_nli),
        }
        comp["ef_feat"], ef_info = emotional_features(r)
        comp["se_rule"], se_info = editing_features(r)
        evidence = {
            "loaded_language": best_unit(q[:, 0] if len(q) else None, None if me is None else me[:, 0], nl),
            "exaggeration": best_unit(q[:, 1] if len(q) else None, None if me is None else me[:, 1], ne),
            "emotional_framing": ef_info,
            "selective_editing": se_info,
        }
        final = {l: float(np.nanmean([comp[c] for c in COMPONENTS[l]])) for l in LABELS}
        rows.append({"clip_id": r["clip_id"], "components": comp, "scores": final, "evidence": evidence,
                     "has_speech": r["speech"]["has_speech"], "n_text_units": len(us)})
    return rows
