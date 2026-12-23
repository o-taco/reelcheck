"""Load every model once and run a tiny input through it. Prints versions and load times.

    python check_models.py
"""
import importlib.metadata as md
import time

import numpy as np
import torch

import models


def timed(name, fn):
    t = time.time()
    try:
        out = fn()
        print(f"OK   {name:22s} {time.time() - t:6.1f}s  {out}")
    except Exception as e:  # noqa: BLE001
        print(f"FAIL {name:22s} {time.time() - t:6.1f}s  {e!r}"[:400])


def whisper():
    m = models.load_whisper()
    segs, info = m.transcribe(np.zeros(16000, dtype=np.float32), word_timestamps=True)
    return f"lang={info.language} segs={len(list(segs))}"


def vad():
    models.load_vad()
    return "silero loaded"


def emotion():
    m = models.load_emotion()
    if m is None:
        return "NOT AVAILABLE"
    r = m.generate(np.random.randn(16000).astype(np.float32) * 0.01, granularity="utterance",
                   extract_embedding=False)
    return f"labels={r[0]['labels']}"


def demucs():
    m = models.load_demucs()
    return f"sources={m.sources} sr={m.samplerate}"


def clap():
    m, p = models.load_clap()
    t = p.tokenizer(["angry music"], return_tensors="pt").to(models.DEVICE)
    with torch.no_grad():
        e = m.get_text_features(**t)
    return f"text emb {tuple(e.shape)}"


def propaganda():
    m, tok = models.load_propaganda()
    enc = tok(["These parasites destroyed our country."], return_tensors="pt").to(models.DEVICE)
    with torch.no_grad():
        tl, sl = m(enc["input_ids"], enc["attention_mask"])
    tags = [models.PROPAGANDA_TAGS[i] for i in tl[0].argmax(-1).tolist()]
    return f"P(prop)={torch.softmax(sl, -1)[0, 1]:.2f} tags={tags}"


def meme():
    m, tok, nodes = models.load_meme_persuasion()
    if m.config.num_labels != len(nodes):
        raise RuntimeError(f"{m.config.num_labels} outputs but {len(nodes)} hierarchy nodes")
    enc = tok(["These parasites destroyed our country."], return_tensors="pt").to(models.DEVICE)
    with torch.no_grad():
        p = torch.sigmoid(m(**enc).logits)[0]
    top = sorted(zip(nodes, p.tolist()), key=lambda x: -x[1])[:4]
    return "top=" + ", ".join(f"{n}:{v:.2f}" for n, v in top)


def nli():
    m, tok, ent = models.load_nli()
    enc = tok("These parasites destroyed our country.", "This text uses emotionally charged words.",
              return_tensors="pt").to(models.DEVICE)
    with torch.no_grad():
        p = torch.softmax(m(**enc).logits, -1)[0, ent]
    return f"entail={p:.2f} labels={m.config.id2label}"


if __name__ == "__main__":
    print("device:", models.DEVICE, "| torch", torch.__version__,
          "| transformers", md.version("transformers"), "| faster-whisper", md.version("faster-whisper"),
          "| funasr", md.version("funasr"), "| demucs", md.version("demucs"))
    for name, fn in [("whisper " + models.WHISPER[0], whisper), ("silero-vad", vad),
                     ("emotion2vec+", emotion), ("demucs " + models.DEMUCS, demucs),
                     ("clap", clap), ("qcri propaganda", propaganda),
                     ("meme persuasion", meme), ("nli", nli)]:
        timed(name, fn)
