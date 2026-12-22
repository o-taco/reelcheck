"""Escalation: ask a local multimodal model about one clip. Used only for clips whose score sits
near a threshold, so it runs on a small share of clips.

Qwen2.5-VL-3B-Instruct sees ~8 frames from the first 30 s plus the cached timeline (speech, captions,
music, cuts) and the 4 definitions, and answers with a probability for each technique.

    python escalate.py clip.mp4 --cache cache     # try it on one clip
"""
import argparse
import functools
import json
import re

import cv2
import numpy as np
import torch
from PIL import Image

import sys, os; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import models
import transcribe
from score import LABELS

VLM = ("Qwen/Qwen2.5-VL-3B-Instruct", "66285546d2b821cf421d4f5eb2576359d3770cd3")
N_FRAMES, FRAME_SIDE = 8, 336

DEFINITIONS = """\
Persuasion techniques change how you see information without changing the facts.
- selective_editing: cuts or edits that change meaning (out-of-context clips, cut mid-sentence, reaction inserts).
- loaded_language: emotionally charged words ("destroyed", "parasites") in speech or on-screen text.
- emotional_framing: music, tone or visuals that push a feeling about something (a product, group, idea or claim). A vibe with no target does not count.
- exaggeration: overstated or absolute claims ("this changes everything", "100% of doctors").
Score the technique, not whether the claims are true, and favor no political side."""


@functools.cache
def load_vlm():
    from transformers import AutoModelForImageTextToText, AutoProcessor
    dtype = torch.float16 if models.DEVICE == "cuda" else torch.bfloat16
    model = AutoModelForImageTextToText.from_pretrained(VLM[0], revision=VLM[1], torch_dtype=dtype).to(models.DEVICE).eval()
    return model, AutoProcessor.from_pretrained(VLM[0], revision=VLM[1])


def frames(path):
    cap = cv2.VideoCapture(path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    n = min(int(cap.get(cv2.CAP_PROP_FRAME_COUNT)), int(transcribe.WINDOW_S * fps))
    out = []
    for i in np.linspace(0, max(0, n - 1), N_FRAMES).astype(int):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(i))
        ok, f = cap.read()
        if ok:
            img = Image.fromarray(cv2.cvtColor(f, cv2.COLOR_BGR2RGB))
            img.thumbnail((FRAME_SIDE, FRAME_SIDE))
            out.append((i / fps, img))
    cap.release()
    return out


def prompt(rec):
    timeline = "\n".join(l for l in rec["timeline"] if not l.endswith("] -"))
    return (f"{DEFINITIONS}\n\nTimeline of the clip (one line per second; VOICE is what is said, TEXT is on-screen "
            f"text, CUT is a hard cut):\n{timeline or 'nothing detected'}\n\n"
            "Using the frames and the timeline, give the probability (0 to 1) that each technique is present. "
            'Answer with JSON only, like {"selective_editing": 0.1, "loaded_language": 0.8, '
            '"emotional_framing": 0.4, "exaggeration": 0.6}')


def parse(text):
    out = {}
    for l in LABELS:
        m = re.search(rf'"?{l}"?\s*:\s*([01](?:\.\d+)?)', text)
        if not m:
            return None
        out[l] = float(m.group(1))
    return out


@torch.no_grad()
def ask(path, rec, max_new_tokens=80):
    """-> {technique: probability}, or None if the answer can't be read."""
    model, proc = load_vlm()
    content = []
    for t, img in frames(path):
        content += [{"type": "text", "text": f"[{t:.1f}s]"}, {"type": "image", "image": img}]
    content.append({"type": "text", "text": prompt(rec)})
    inputs = proc.apply_chat_template([{"role": "user", "content": content}], add_generation_prompt=True,
                                      tokenize=True, return_dict=True, return_tensors="pt").to(model.device)
    gen = model.generate(**inputs, max_new_tokens=max_new_tokens, do_sample=False)
    text = proc.batch_decode(gen[:, inputs["input_ids"].shape[1]:], skip_special_tokens=True)[0]
    return parse(text)


if __name__ == "__main__":
    import time
    ap = argparse.ArgumentParser()
    ap.add_argument("clip")
    ap.add_argument("--cache", default="cache")
    a = ap.parse_args()
    rec = transcribe.transcribe(a.clip, a.cache)
    t = time.time()
    print(json.dumps(ask(a.clip, rec)), f"({time.time() - t:.0f}s)")
