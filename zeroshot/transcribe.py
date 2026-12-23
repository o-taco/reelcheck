"""Turn each clip into a cached, second-by-second description (no scoring here).

Steps, reused from notebooks/persuasion_pipeline_timed.ipynb and made CPU-friendly:
  1. Demucs htdemucs voice / music split, only when CLAP hears music in the mix (Bandit v2 left out).
  2. Silero VAD -> has_speech. faster-whisper (int8) words with timestamps, only if there is speech.
  3. Voice tone per segment: loudness and pitch relative to the speaker, speech rate, emotion2vec+.
  4. Music: CLAP zero-shot mood in 5 s windows (same labels and prompts as the notebook), beat drops.
  5. Video: hard cuts (OpenCV histogram), motion, faces (Haar), on-screen text (RapidOCR) at 1 fps.
Writes cache/<clip_id>.json with the features and timeline lines such as
  [7s] CUT | VOICE (angry, loud, fast): "he destroyed them" | TEXT: "NEVER GIVE UP" | MUSIC: tense, drop | FACE: close-up

    python transcribe.py clips/ --cache cache
"""
import argparse
import glob
import json
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

import models

WINDOW_S = 30            # labels cover the first 30 s
MIN_SPEECH_S = 1.0
MOODS = ["happy", "funny", "sad", "tender", "exciting", "angry", "scary"]   # AudioSet music moods
TEMPLATES = ["This is a sound of {} music.", "a person talking with {} music in the background"]
NO_MUSIC_PROMPTS = ["This is a sound of speech with no music.", "a person talking with no music in the background"]
MUSIC_SILENCE_DBFS = -45.0
CUT_THRESHOLD = 0.5      # 1 - histogram correlation
MUSIC_GATE = 0.5         # auto mode runs Demucs when some window of the mix has P(music) >= this
OCR_SIDE = 960           # OCR and faces run on frames scaled so the long side is at most this
OCR_SKIP_DIFF = 1.5      # mean grey-level change (0-255, 160x284 copy) below which OCR is skipped
SPEECH_PAD_S = 0.5       # Demucs runs only on speech found in the mix, padded by this much
SPEECH_GAP_S = 2.0       # speech regions closer than this are separated together
TIMELINE_VERSION = 6     # bump to invalidate caches when the features change
ZOOM_MIN_SCALE = 1.12    # a frame that is this much bigger than the one before is a punch-in zoom


def clip_id(path):
    return os.path.splitext(os.path.basename(path))[0]


def read_audio(path, sr, channels=1, seconds=WINDOW_S):
    """Decode with ffmpeg straight to float32 (no torchaudio needed)."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-t", str(seconds), "-vn", "-ac", str(channels),
                          "-ar", str(sr), "-f", "f32le", "-"], capture_output=True, check=True).stdout
    y = np.frombuffer(raw, dtype=np.float32)
    return y.reshape(-1, channels).T if channels > 1 else y


def dbfs(y):
    return float(20 * np.log10(np.sqrt(np.mean(np.square(y))) + 1e-9)) if len(y) else -120.0


# ------------------------------------------------------------------ 1. separation
def speech_regions(mix16):
    """(start, end) seconds where Silero VAD hears speech in the plain mix, padded and merged."""
    from silero_vad import get_speech_timestamps
    import torch
    if not len(mix16):
        return []
    segs = get_speech_timestamps(torch.from_numpy(mix16), models.load_vad(), sampling_rate=16000,
                                 return_seconds=True)
    regions = []
    for g in segs:
        a, b = max(0.0, g["start"] - SPEECH_PAD_S), g["end"] + SPEECH_PAD_S
        if regions and a - regions[-1][1] < SPEECH_GAP_S:
            regions[-1][1] = b
        else:
            regions.append([a, b])
    return [tuple(r) for r in regions]


def separate(path, use_demucs=False, regions=None):
    """-> voice at 16 kHz, music at 48 kHz (both mono numpy).

    With regions, Demucs runs only inside them (speech found in the mix): outside them the voice
    is silence and the music is the plain mix. 30 s of Demucs costs ~6 s on CPU, so a reel that
    talks for 10 s saves about two thirds of it."""
    import librosa
    if not use_demucs:
        mix16 = read_audio(path, 16000)
        return mix16, read_audio(path, 48000)
    import torch
    from demucs.apply import apply_model
    model = models.load_demucs()
    sr = model.samplerate
    wav = read_audio(path, sr, channels=2)
    if wav.size == 0:
        return np.zeros(0, np.float32), np.zeros(0, np.float32)
    x = torch.from_numpy(np.ascontiguousarray(wav))
    ref = x.mean(0)
    mean, std = ref.mean(), ref.std() + 1e-8
    names = model.sources
    voice = np.zeros(x.shape[-1], np.float32)
    music = ref.numpy().copy()
    spans = [(0, x.shape[-1])] if regions is None else \
        [(int(a * sr), min(x.shape[-1], int(b * sr))) for a, b in regions]
    spans = [(a, b) for a, b in spans if b - a >= sr // 10]
    if spans:
        # one Demucs call on the regions glued together: each call pads to a 7.8 s segment,
        # so separate calls on short regions would waste most of their time on padding
        glued = torch.cat([x[:, a:b] for a, b in spans], dim=1)
        with torch.inference_mode():
            # no overlap: seams don't matter for features, 35% faster
            est = apply_model(model, ((glued - mean) / std)[None].to(models.DEVICE), split=True,
                              overlap=0.0, progress=False)[0]
        est = (est * std + mean).cpu().numpy()          # (sources, 2, n)
        vocals = est[names.index("vocals")].mean(0)
        rest = sum(est[i] for i, n in enumerate(names) if n != "vocals").mean(0)
        k = 0
        for a, b in spans:
            voice[a:b], music[a:b] = vocals[k:k + b - a], rest[k:k + b - a]
            k += b - a
    return (librosa.resample(voice, orig_sr=sr, target_sr=16000).astype(np.float32),
            librosa.resample(music, orig_sr=sr, target_sr=48000).astype(np.float32))


# ------------------------------------------------------------------ 2-3. speech + tone
def speech_features(voice16):
    from silero_vad import get_speech_timestamps
    import torch
    segs = get_speech_timestamps(torch.from_numpy(voice16), models.load_vad(), sampling_rate=16000,
                                 return_seconds=True) if len(voice16) else []
    speech_s = sum(s["end"] - s["start"] for s in segs)
    rec = {"has_speech": bool(speech_s >= MIN_SPEECH_S), "speech_seconds": round(speech_s, 2),
           "vad": segs, "segments": [], "words": []}
    if not rec["has_speech"]:
        return rec
    whisper_segs, _ = models.load_whisper().transcribe(
        voice16, language="en", word_timestamps=True, vad_filter=True, beam_size=1,
        condition_on_previous_text=False,
        temperature=0.0, compression_ratio_threshold=None)   # no re-decoding retries: reels repeat lines on purpose
    for s in whisper_segs:
        words = [{"w": w.word.strip(), "start": round(w.start, 2), "end": round(w.end, 2),
                  "p": round(w.probability, 2)} for w in (s.words or []) if w.word.strip()]
        if not words:
            continue
        rec["segments"].append({"start": words[0]["start"], "end": words[-1]["end"], "text": s.text.strip()})
        rec["words"] += words
    add_tone(rec, voice16)
    return rec


EMOTIONS = ["angry", "disgusted", "fearful", "happy", "neutral", "other", "sad", "surprised"]


def add_tone(rec, voice16):
    """Per segment: loudness / pitch relative to this speaker, speech rate, emotion2vec+ probabilities."""
    import librosa
    sr = 16000
    f0 = librosa.yin(voice16, fmin=70, fmax=400, sr=sr, frame_length=1024, hop_length=320) if len(voice16) > 2048 else np.zeros(0)
    f0_t = np.arange(len(f0)) * 320 / sr
    seg_db, seg_f0 = [], []
    for s in rec["segments"]:
        y = voice16[int(s["start"] * sr): int(s["end"] * sr)]
        seg_db.append(dbfs(y))
        f = f0[(f0_t >= s["start"]) & (f0_t < s["end"])]
        seg_f0.append(float(np.median(f)) if len(f) else np.nan)
    med_db = np.median(seg_db) if seg_db else 0.0
    med_f0 = np.nanmedian(seg_f0) if np.isfinite(seg_f0).any() else np.nan
    emo = models.load_emotion()
    for s, db, f in zip(rec["segments"], seg_db, seg_f0):
        n_words = sum(1 for w in rec["words"] if s["start"] <= w["start"] < s["end"] + 0.01)
        s["loud_db_rel"] = round(db - med_db, 1)
        s["pitch_rel"] = round(f / med_f0, 2) if np.isfinite(f) and np.isfinite(med_f0) else None
        s["rate_wps"] = round(n_words / max(0.3, s["end"] - s["start"]), 2)
        s["emotion"] = None
        if emo is not None:
            y = voice16[int(s["start"] * sr): int(s["end"] * sr)]
            if len(y) >= sr // 2:
                r = emo.generate(y.astype(np.float32), granularity="utterance", extract_embedding=False)[0]
                probs = {lab.split("/")[-1]: float(p) for lab, p in zip(r["labels"], r["scores"])}
                s["emotion"] = {e: round(probs.get(e, 0.0), 3) for e in EMOTIONS}


# ------------------------------------------------------------------ 4. music
def music_features(music48):
    import torch
    sr, win, hop = 48000, 5.0, 2.5
    out = {"windows": [], "drops": [], "swells": [], "hits": []}
    if len(music48) < sr:
        return out
    model, proc = models.load_clap()
    names = MOODS + ["no music"]
    prompts = [t.format(m) for m in MOODS for t in TEMPLATES] + NO_MUSIC_PROMPTS
    with torch.no_grad():
        tin = proc.tokenizer(prompts, padding=True, return_tensors="pt").to(models.DEVICE)
        T = torch.nn.functional.normalize(_emb(model.get_text_features(**tin), "text_embeds"), dim=-1)
        T = T.view(len(names), len(TEMPLATES), -1)
        W, H = int(win * sr), int(hop * sr)
        starts = list(range(0, max(1, len(music48) - W + 1), H)) or [0]
        wins = [music48[s:s + W] for s in starts]
        fe = proc.feature_extractor(wins, sampling_rate=sr, return_tensors="pt").to(models.DEVICE)
        A = torch.nn.functional.normalize(_emb(model.get_audio_features(**fe), "audio_embeds"), dim=-1)
        scale = model.logit_scale_a.exp() if hasattr(model, "logit_scale_a") else 100.0
        probs = (scale * torch.einsum("wd,ltd->wlt", A, T).mean(-1)).softmax(-1).cpu().numpy()
    for s, w, p in zip(starts, wins, probs):
        level = dbfs(w)
        label = "no music" if level < MUSIC_SILENCE_DBFS else names[int(p.argmax())]
        out["windows"].append({"t0": round(s / sr, 2), "t1": round((s + len(w)) / sr, 2), "label": label,
                               "dbfs": round(level, 1), "probs": {n: round(float(v), 3) for n, v in zip(names, p)}})
    out.update(loudness_events(music48, sr))
    return out


def levels(y, sr, step):
    """Loudness (dBFS) of each `step`-second piece of y."""
    n = int(sr * step)
    return np.array([dbfs(y[i:i + n]) for i in range(0, len(y) - n + 1, n)])


def spaced(times, gap):
    """Keep times at least `gap` seconds after the last one kept."""
    kept = []
    for t in times:
        if not kept or t - kept[-1] > gap:
            kept.append(t)
    return kept


def loudness_events(y, sr):
    """Times (s) of three rubric cues in the music / non-voice track:
    drops:  a 0.5 s piece jumps >= 8 dB above the previous 2 s and stays up for 1 s (a bass drop);
    swells: the sound grows >= 6 dB over 2 s in small steps, none of them >= 4 dB (a volume swell);
    hits:   a 0.05 s piece is >= 12 dB above the 0.5 s before it, over sound that is not silence, and fades
            by 6 dB within 0.8 s: a short bang, whoosh or boom (an impact sound effect)."""
    lev = levels(y, sr, 0.5)
    drops, swells = [], []
    for i in range(4, len(lev) - 1):
        before = lev[i - 4:i].mean()
        if lev[i] <= MUSIC_SILENCE_DBFS:
            continue
        if lev[i] - before >= 8 and lev[i + 1] - before >= 6:
            drops.append(round(i * 0.5, 1))
        elif lev[i] - lev[i - 4] >= 6 and np.diff(lev[i - 4:i + 1]).max() < 4 and lev[i - 4] > MUSIC_SILENCE_DBFS:
            swells.append(round(i * 0.5, 1))
    fine = levels(y, sr, 0.05)
    hits = []
    for j in range(10, len(fine) - 16):
        before = fine[j - 10:j].mean()
        if before > MUSIC_SILENCE_DBFS - 5 and fine[j] - before >= 12 and fine[j + 1:j + 17].min() <= fine[j] - 6:
            hits.append(round(j * 0.05, 2))
    drops = spaced(drops, 2)
    swells = [t for t in spaced(swells, 3) if all(abs(t - d) > 1 for d in drops)]   # a drop is not also a swell
    return {"drops": drops, "swells": swells, "hits": spaced(hits, 1)}


def _emb(x, key):
    import torch
    if isinstance(x, torch.Tensor):
        return x
    v = getattr(x, key, None)
    return v if v is not None else x.pooler_output


# ------------------------------------------------------------------ 5. video
_FACE = None


def same_text(a, b):
    import difflib
    a, b = a.lower(), b.lower()
    return a in b or b in a or difflib.SequenceMatcher(None, a, b).ratio() >= 0.7


def keep_ocr(text, conf):
    """Drop low-confidence boxes, timecodes/numbers, @handles and platform watermarks."""
    low = text.lower()
    return (conf >= 0.7 and sum(ch.isalpha() for ch in text) >= 3 and not low.startswith("@")
            and "tiktok" not in low and "instagram" not in low)


_ORB = None


def zoom_scale(prev, cur):
    """How much bigger `cur` looks than `prev` (grey frames of one shot), from matched ORB points.
    1.0 means no zoom; None if too few points match to tell."""
    global _ORB
    if _ORB is None:
        _ORB = cv2.ORB_create(500)
    k1, d1 = _ORB.detectAndCompute(prev, None)
    k2, d2 = _ORB.detectAndCompute(cur, None)
    if d1 is None or d2 is None or len(k1) < 20 or len(k2) < 20:
        return None
    matches = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True).match(d1, d2)
    if len(matches) < 20:
        return None
    a = np.float32([k1[m.queryIdx].pt for m in matches])
    b = np.float32([k2[m.trainIdx].pt for m in matches])
    m, inliers = cv2.estimateAffinePartial2D(a, b, ransacReprojThreshold=3.0)
    if m is None or inliers.sum() < 15:
        return None
    return float(np.hypot(m[0, 0], m[1, 0]))


def video_features(path):
    global _FACE
    if _FACE is None:
        _FACE = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    reader = models.load_ocr()
    cap = cv2.VideoCapture(path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    prev_h = prev_g = prev_mid = last_ocr_g = None
    cuts, motion, faces, ocr, zooms = [], {}, {}, [], []
    i = 0
    while True:
        ok, f = cap.read()
        t = i / fps
        if not ok or t >= WINDOW_S:
            break
        small = cv2.resize(f, (160, 284))
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        h = cv2.calcHist([hsv], [0, 1], None, [32, 32], [0, 180, 0, 256])
        cv2.normalize(h, h)
        g = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)
        mid = cv2.cvtColor(cv2.resize(f, (360, 640)), cv2.COLOR_BGR2GRAY)
        if prev_h is not None:
            cut = 1 - cv2.compareHist(prev_h, h, cv2.HISTCMP_CORREL) > CUT_THRESHOLD
            if cut and (not cuts or t - cuts[-1] > 0.3):
                cuts.append(round(t, 2))
            change = float(np.abs(g - prev_g).mean())
            motion.setdefault(int(t), []).append(change)
            # punch-in zoom: the picture jumps a lot but its colours stay (same shot, not a cut).
            # Only big jumps are checked, so this costs little.
            if not cut and change >= 8:
                scale = zoom_scale(prev_mid, mid)
                if scale and (scale >= ZOOM_MIN_SCALE or scale <= 1 / ZOOM_MIN_SCALE) \
                        and (not zooms or t - zooms[-1] > 0.5):
                    zooms.append(round(t, 2))
        prev_h, prev_g, prev_mid = h, g, mid
        if i % max(1, int(round(fps))) == 0:      # 1 fps: faces + on-screen text, on a smaller copy
            scale = min(1.0, OCR_SIDE / max(f.shape[:2]))
            frame = cv2.resize(f, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else f
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            found = _FACE.detectMultiScale(gray, 1.2, 5, minSize=(30, 30))
            area = max((w * hh for (_, _, w, hh) in found), default=0) / (gray.shape[0] * gray.shape[1])
            faces[int(t)] = {"n": int(len(found)), "max_area": round(float(area), 3)}
            # OCR is the slowest video step: skip it when the picture has barely changed since the last read
            if last_ocr_g is None or np.abs(g - last_ocr_g).mean() >= OCR_SKIP_DIFF:
                last_ocr_g = g
                res, _ = reader(frame, use_cls=False)
                text = " ".join(r[1] for r in (res or []) if keep_ocr(r[1], float(r[2]))).strip()
                if text:
                    ocr.append({"t": round(t, 1), "text": text})
        i += 1
    duration = cap.get(cv2.CAP_PROP_FRAME_COUNT) / fps
    cap.release()
    # keep on-screen text only when it changes (OCR flickers between frames, so compare loosely)
    dedup = []
    for o in ocr:
        if not any(same_text(o["text"], d["text"]) for d in dedup[-3:]):
            dedup.append(o)
        elif len(o["text"]) > len(dedup[-1]["text"]) and same_text(o["text"], dedup[-1]["text"]):
            dedup[-1]["text"] = o["text"]       # keep the most complete reading
    return {"duration": round(float(duration), 2), "fps": round(fps, 2), "cuts": cuts,
            "motion": {k: round(float(np.mean(v)), 2) for k, v in motion.items()},
            "faces": faces, "ocr": dedup, "zooms": zooms}


# ------------------------------------------------------------------ timeline
def tone_tags(seg):
    tags = []
    if seg.get("emotion"):
        top = max(seg["emotion"], key=seg["emotion"].get)
        if top not in ("neutral", "other") and seg["emotion"][top] >= 0.4:
            tags.append(top)
    if seg.get("loud_db_rel", 0) >= 4:
        tags.append("loud")
    if seg.get("pitch_rel") and seg["pitch_rel"] >= 1.2:
        tags.append("high")
    if seg.get("rate_wps", 0) >= 3.5:
        tags.append("fast")
    return tags


def timeline(rec):
    n_sec = max(1, int(np.ceil(min(rec["video"]["duration"] or WINDOW_S, WINDOW_S) - 1e-6)))
    ev = {t: {} for t in range(n_sec)}

    def add(t, kind, val):
        if t is not None and 0 <= t < n_sec:
            ev[int(t)].setdefault(kind, []).append(val)

    for c in rec["video"]["cuts"]:
        add(c, "CUT", "")
    for seg in rec["speech"]["segments"]:
        words = [w for w in rec["speech"]["words"] if seg["start"] <= w["start"] <= seg["end"]]
        tags = tone_tags(seg)
        for w in words:
            add(w["start"], "VOICE", (w["w"], tuple(tags)))
    for o in rec["video"]["ocr"]:
        add(o["t"], "TEXT", o["text"])
    prev = None
    for w in rec["music"]["windows"]:
        if w["label"] != prev:
            add(w["t0"], "MUSIC", w["label"])
            prev = w["label"]
    for d in rec["music"]["drops"]:
        add(d, "MUSIC", "drop")
    for d in rec["music"].get("swells", []):
        add(d, "MUSIC", "swell")
    for d in rec["music"].get("hits", []):
        add(d, "SOUND", "hit")
    for z in rec["video"].get("zooms", []):
        add(z, "ZOOM", "")
    for t, f in rec["video"]["faces"].items():
        if f["max_area"] >= 0.08:
            add(int(t), "FACE", "close-up")
    lines = []
    for t in range(n_sec):
        parts = []
        e = ev[t]
        if "CUT" in e:
            parts.append("CUT")
        if "VOICE" in e:
            tags = sorted({tag for _, tg in e["VOICE"] for tag in tg})
            words = " ".join(w for w, _ in e["VOICE"])
            parts.append(f"VOICE ({', '.join(tags)}): \"{words}\"" if tags else f"VOICE: \"{words}\"")
        if "TEXT" in e:
            parts.append("TEXT: " + " / ".join(f"\"{x}\"" for x in e["TEXT"]))
        if "MUSIC" in e:
            parts.append("MUSIC: " + ", ".join(e["MUSIC"]))
        if "SOUND" in e:
            parts.append("SOUND: hit")
        if "ZOOM" in e:
            parts.append("ZOOM")
        if "FACE" in e:
            parts.append("FACE: close-up")
        lines.append(f"[{t}s] " + (" | ".join(parts) or "-"))
    return lines


# ------------------------------------------------------------------ driver
def transcribe(path, cache_dir, separation="auto"):
    """separation: "auto" splits voice from music only when CLAP hears music in the mix,
    "always" (the whole clip) or "never". In auto mode Demucs runs only where the plain mix has
    speech, and not at all if it has none. Demucs costs ~6 s per 30 s on CPU; without it, music under
    loud speech is missed and the speech models hear the music."""
    out = f"{cache_dir}/{clip_id(path)}.json"
    if os.path.exists(out):
        rec = json.load(open(out))
        if rec.get("version") == TIMELINE_VERSION:
            return rec
    models.use_threads()
    timings = {}

    def timed_video():
        t0 = time.time()
        v = video_features(path)
        timings["video"] = time.time() - t0
        return v

    # The video side (OpenCV, OCR) runs in a thread while the audio models work: both release the GIL
    pool = ThreadPoolExecutor(max_workers=1)
    video_job = pool.submit(timed_video)
    t = time.time()
    voice16, music48 = separate(path, use_demucs=False)       # the plain mix
    music = music_features(music48)
    music_prob = max((1 - w["probs"]["no music"] for w in music["windows"]), default=0.0)
    split = separation == "always" or (separation == "auto" and music_prob >= MUSIC_GATE)
    timings["music"] = time.time() - t
    regions = None
    if split:
        t = time.time()
        # "always" separates the whole clip (for checking); "auto" only where the mix has speech
        regions = None if separation == "always" else speech_regions(voice16)
        if regions is None or regions:                        # no speech in the mix: nothing to pull out, keep the mix
            voice16, music48 = separate(path, use_demucs=True, regions=regions)
            music = music_features(music48)
        else:
            split = False
        timings["separate"] = time.time() - t
    t = time.time()
    speech = speech_features(voice16)
    timings["speech"] = time.time() - t
    video = video_job.result()
    pool.shutdown()
    rec = {"version": TIMELINE_VERSION, "clip_id": clip_id(path), "separator": "demucs" if split else "none",
           "demucs_regions": [[round(a, 2), round(b, 2)] for a, b in regions] if split and regions else [],
           "music_prob_in_mix": round(music_prob, 3),
           "speech": speech, "music": music, "video": video,
           "timings_s": {k: round(v, 2) for k, v in timings.items()}}
    rec["timeline"] = timeline(rec)
    os.makedirs(cache_dir, exist_ok=True)
    with open(out + ".tmp", "w") as f:
        json.dump(rec, f)
    os.replace(out + ".tmp", out)
    return rec


def list_clips(folder):
    return sorted(p for ext in ("mp4", "mov", "webm", "mkv") for p in glob.glob(f"{folder}/*.{ext}"))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--cache", default="cache")
    ap.add_argument("--separation", choices=["auto", "always", "never"], default="auto")
    a = ap.parse_args()
    for p in list_clips(a.folder):
        r = transcribe(p, a.cache, a.separation)
        print(r["clip_id"], r["timings_s"])
        print("\n".join(r["timeline"]))
