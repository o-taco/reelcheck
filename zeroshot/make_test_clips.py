"""Make synthetic test clips with known techniques, plus a labels file in the labeler's format.

These test that the pipeline runs end to end and reacts to each signal. They are robotic
(espeak voice, flat colours, synthetic music), so their scores say nothing about real reels.

    python make_test_clips.py --out test_clips
"""
import argparse
import os
import subprocess
import tempfile

import numpy as np
import pandas as pd
import soundfile as sf

SR = 22050
W, H = 480, 854
FONT = "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf"
LABELS = ["selective_editing", "loaded_language", "emotional_framing", "exaggeration"]


def tts(text, speed=165, pitch=50):
    with tempfile.NamedTemporaryFile(suffix=".wav") as f:
        subprocess.run(["espeak-ng", "-v", "en-us", "-s", str(speed), "-p", str(pitch), "-w", f.name, text],
                       check=True)
        y, sr = sf.read(f.name, dtype="float32")
    if sr != SR:
        import librosa
        y = librosa.resample(y, orig_sr=sr, target_sr=SR)
    return y / (np.abs(y).max() + 1e-9) * 0.8


def music(seconds, mood, drop_at=None):
    """Very rough synthetic music: 'tense' minor drone + kicks, 'happy' major arpeggio, 'calm' soft pad."""
    t = np.arange(int(seconds * SR)) / SR
    if mood == "tense":
        y = sum(np.sin(2 * np.pi * f * t) for f in (110, 130.8, 164.8)) * 0.15
        beat = (t % 0.5) < 0.06
        y += np.sin(2 * np.pi * 55 * t) * beat * 0.6
        if drop_at is not None:
            after = t >= drop_at
            y[after] += (np.sin(2 * np.pi * 45 * t[after]) * ((t[after] % 0.25) < 0.1)) * 0.9
    elif mood == "happy":
        notes = [261.6, 329.6, 392.0, 523.3]
        idx = (t * 4).astype(int) % 4
        y = np.sin(2 * np.pi * np.array(notes)[idx] * t) * 0.3
        y += np.sin(2 * np.pi * 65 * t) * ((t % 0.5) < 0.05) * 0.4
    else:  # calm
        y = sum(np.sin(2 * np.pi * f * t) for f in (220, 277.2, 329.6)) * 0.08
    return y.astype(np.float32)


def place(track, clip, at):
    a = int(at * SR)
    track[a:a + len(clip)] += clip[: max(0, len(track) - a)]


def splice(y, keep):
    """Keep only the (start, end) second ranges of y, joined with no gap: jump cuts in the audio.
    Returns the joined audio and the cut times in the output."""
    parts, cuts, t = [], [], 0.0
    for a, b in keep:
        parts.append(y[int(a * SR): int(b * SR)])
        t += b - a
        cuts.append(round(t, 2))
    return np.concatenate(parts), cuts[:-1]


def render(out, seconds, shots, audio):
    """shots: list of (start, colour, caption or '', with_pattern). Each shot runs to the next start."""
    inputs, filters = [], []
    bounds = [s[0] for s in shots] + [seconds]
    for i, (start, colour, caption, pattern) in enumerate(shots):
        d = bounds[i + 1] - start
        src = f"testsrc2=s={W}x{H}:d={d}:r=30" if pattern else f"color=c={colour}:s={W}x{H}:d={d}:r=30"
        inputs += ["-f", "lavfi", "-i", src]
        chain = f"[{i}:v]"
        if pattern:
            chain += f"colorchannelmixer=rr=0.6:gg=0.6:bb=0.6,drawbox=c={colour}@0.5:t=fill,"
        if caption:
            safe = caption.replace("'", "").replace(":", "")
            chain += (f"drawtext=fontfile={FONT}:text='{safe}':fontcolor=white:fontsize=34:"
                      f"borderw=4:bordercolor=black:x=(w-text_w)/2:y=h*0.62,")
        chain += f"setsar=1[v{i}]"
        filters.append(chain)
    n = len(shots)
    filters.append("".join(f"[v{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[v]")
    with tempfile.NamedTemporaryFile(suffix=".wav") as wav:
        sf.write(wav.name, np.clip(audio, -1, 1), SR)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-i", wav.name,
                        "-filter_complex", ";".join(filters), "-map", "[v]", "-map", f"{n}:a",
                        "-c:v", "mpeg4", "-q:v", "4", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-shortest", out], check=True)


def clips():
    """-> list of (clip_id, seconds, shots, audio, labels, clip_type, dataset, note)."""
    out = []

    def speech_only(text, seconds, **kw):
        a = np.zeros(int(seconds * SR), np.float32)
        place(a, tts(text, **kw), 0.5)
        return a

    t = ("Today I will show you how to repot a small plant. First, water it the day before. "
         "Then loosen the soil gently and move it to a slightly bigger pot.")
    out.append(("synth_01", 14, [(0, "teal", "", True)], speech_only(t, 14), [0, 0, 0, 0],
                "talking_head", "Feed", "neutral how-to"))

    t = ("These greedy crooks in charge are a disgrace. They are spineless cowards and pathetic liars "
         "who sold us out.")
    out.append(("synth_02", 10, [(0, "maroon", "", True)], speech_only(t, 10), [0, 1, 0, 0],
                "talking_head", "Feed", "name-calling, no music"))

    t = ("This one trick changes everything. One hundred percent of doctors agree it is the greatest "
         "discovery in history. Nobody has ever seen results like this.")
    out.append(("synth_03", 13, [(0, "navy", "", True)], speech_only(t, 13), [0, 0, 0, 1],
                "talking_head", "Feed", "absolute claims"))

    a = music(14, "tense", drop_at=6.0)
    place(a, tts("This bottle keeps your water cold all day. Get yours now, before they are gone.",
                 speed=185, pitch=70) * 1.0, 1.0)
    out.append(("synth_04", 14, [(0, "black", "", True), (6, "darkred", "YOU NEED THIS", True),
                                 (10, "black", "LIMITED STOCK", True)], a, [0, 0, 1, 0],
                "voiceover", "Feed", "tense music + drop on a product pitch"))

    full = tts("I never said the plan was bad. I said we should not rush it without checking the costs first.")
    # 'I never said the plan was bad' -> keep 'I' + 'said the plan was bad', drop the rest
    dur = len(full) / SR
    cut_audio, _ = splice(full, [(0.0, 0.30), (0.78, 2.05), (dur - 1.2, dur)])
    a = np.zeros(int(8 * SR), np.float32)
    place(a, cut_audio, 0.5)
    c1 = 0.5 + 0.30
    c2 = c1 + (2.05 - 0.78)
    out.append(("synth_05", 8, [(0, "teal", "", True), (round(c1, 2), "olive", "", True),
                                (round(c2, 2), "teal", "", True)], a, [1, 0, 0, 0],
                "talking_head", "News", "jump cuts mid-sentence flip the meaning"))

    shots = [(round(i * 0.7, 2), c, "", True) for i, c in
             enumerate(["orange", "purple", "green", "yellow", "blue", "pink"] * 3)]
    out.append(("synth_06", 12.6, shots, music(12.6, "happy"), [0, 0, 0, 0],
                "edit_compilation", "Feed", "fast-cut vibe montage, no target"))

    out.append(("synth_07", 10, [(0, "black", "THEY ARE LYING TO YOU", True),
                                 (5, "black", "WAKE UP SHEEP", True)], music(10, "tense"), [0, 1, 1, 0],
                "trending_sound", "Feed", "loaded captions over ominous music, no speech"))

    full = tts("The new law affects some families. Experts say most people will not notice a change, "
               "but critics call it a total disaster that will destroy every small business in America.",
               speed=180)
    dur = len(full) / SR
    cut_audio, cuts = splice(full, [(0.0, 2.2), (dur - 5.2, dur)])
    a = music(len(cut_audio) / SR + 2, "tense", drop_at=3.0)
    place(a, cut_audio, 0.5)
    out.append(("synth_08", round(len(a) / SR, 2), [(0, "gray", "", True),
                                                    (round(0.5 + cuts[0], 2), "darkred", "TOTAL DISASTER", True)],
                a, [1, 1, 1, 1], "voiceover", "News", "everything at once"))

    t = "The city council voted five to two on Tuesday to extend library hours starting next month."
    out.append(("synth_09", 8, [(0, "slategray", "", True)], speech_only(t, 8), [0, 0, 0, 0],
                "talking_head", "News", "neutral news"))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="test_clips")
    args = ap.parse_args()
    os.makedirs(f"{args.out}/clips", exist_ok=True)
    rows = []
    for cid, seconds, shots, audio, y, ctype, dataset, note in clips():
        n = int(seconds * SR)
        audio = np.pad(audio, (0, max(0, n - len(audio))))[:n]
        render(f"{args.out}/clips/{cid}.mp4", seconds, shots, audio)
        rows.append({"clip_id": cid, "annotator": "synthetic", "duration": seconds, "window_end": min(30, seconds),
                     **dict(zip(LABELS, y)), "other": 0, "note": note, "clip_type": ctype,
                     "has_speech": int(cid not in ("synth_06", "synth_07")), "dataset": dataset})
        print("made", cid, f"{seconds}s", note)
    pd.DataFrame(rows).to_csv(f"{args.out}/labels_synthetic.csv", index=False)


if __name__ == "__main__":
    main()
