# Zero-training persuasion classifier: the ZERO-SHOT method (experiment)

This folder is separate from `backend/`. Nothing here deploys: it needs ~4 GB of RAM and the server
has 512 MB. To try it in the website, run `serve.py` and open http://localhost:7860 (over SSH, forward port
7860 first): there the Text tab runs zero-shot, and the other tabs go to the real server as usual. It scores each clip on 4 techniques with pretrained models
only: no fine-tuning, no LLM, no API.

**Speed** (i9-10900K CPU, no GPU, 30 s 1080p clips, measured 2026-12-22): 3-4 s for a clip without
music, 3-8 s for one with music and some speech, ~12 s for one with music under speech the whole way,
plus ~7 s of model loading once per run (8 test clips: 61 s before these changes, 43 s after). The
voice/music split (Demucs, ~6 s per 30 s) is the slowest step, so it runs only when CLAP hears music
and only on the parts where Silero VAD hears speech in the mix; `--separation always` splits the whole
clip, `never` skips it at some cost to emotional_framing. The video side runs in a thread alongside the
audio. `--workers N` transcribes N clips at once; on 8 clips it barely helped because each process
loads its own models, so it only pays off on big folders.

**With a GPU** (RTX 4060 laptop, 8 GB, models already loaded as in `serve.py`, measured 2026-12-23):
2.8 s for an 8 s reel, 4.9 s for 19 s, 11 s for 57 s, against 11, 24 and 44 s on that laptop's CPU.
Every model runs on the GPU when torch sees one, OCR too if `onnxruntime-gpu` is installed. On the GPU the
three text models are stored at half precision so everything fits in 8 GB next to other programs; on
4 reels that moved no score by more than 0.003 and changed no present/absent call. GPU and CPU
transcripts differ only on near-ties (one music window "tender" vs "sad"), so run every reel of a final
comparison on the same machine.

## Run on Windows (PowerShell)

`win.ps1` runs a script with the venv and keeps the ~6 GB of models in `../models/` (gitignored), not on C:.

    py -3.12 -m venv .venv
    .\.venv\Scripts\python -m pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu128
    .\.venv\Scripts\python -m pip install -r requirements.txt fastapi uvicorn httpx python-multipart
    .\.venv\Scripts\python -m pip uninstall -y onnxruntime
    .\.venv\Scripts\python -m pip install onnxruntime-gpu==1.23.2   # 1.24+ needs CUDA 13, torch cu128 is CUDA 12
    .\win.ps1 check_models.py
    .\win.ps1 serve.py                 # then open http://localhost:7860, Text tab

Without an NVIDIA GPU, install torch without `--index-url` and skip the two onnxruntime lines.

## Run (Linux)

    python3 -m venv --system-site-packages .venv      # reuses an installed torch
    .venv/bin/pip install -r requirements.txt
    .venv/bin/python check_models.py                  # every model loads and runs
    .venv/bin/python -m pytest tests -q               # rules, no models

    .venv/bin/python classify.py clips/ --out out/                      # -> out/scores.csv
    .venv/bin/python evaluate.py --labels . --components out/components.csv --out out/
    .venv/bin/python classify.py clips/ --out out/ --calibration out/calibration.json

    # as a third ReelCheck method, next to DIRECT and TEXT:
    .venv/bin/python classify.py ../reels --out out/reels --calibration out/calibration.json \
        --results ../backend/results/zeroshot
    cd ../backend && python compare.py --human ../labels/human.csv --methods results/direct results/text results/zeroshot

Calibrate on the labeler clips (`labels_*.csv`), never on the reels in `labels/human.csv`.
`reelcheck_results.py` maps the categories (selective_editing → selective_edits, loaded_language →
loaded_words, emotional_framing → emotional_cues) and turns a 0-1 score into 0-3: below the
threshold is 0, the rest is split into three equal bands. Present/absent follows the calibration;
the 1-3 levels are rough, so read F1 before kappa for this method.

`make_test_clips.py` makes 9 synthetic clips (espeak voice, flat colours, synthetic music) with labels
known by construction. They check that the pipeline runs end to end. They are not a measure of accuracy.

## Files

- `models.py`: every model id, pinned revision and loader.
- `transcribe.py`: clip → `cache/<clip_id>.json` (features and one timeline line per second).
- `score.py`: components for the 4 techniques.
- `classify.py`: `classify(folder) -> scores.csv`, plus `components.csv` and `evidence.jsonl`.
- `reelcheck_results.py`: the same scores in ReelCheck's result format (`--results`).
- `evaluate.py`: split-half evaluation, broken down by clip_type and dataset.
- `later/escalate.py`: parked. Qwen2.5-VL-3B for clips with a score near its threshold; written, never run,
  not wired in. `scores.csv` already lists each clip's uncertain techniques (`escalated` is always 0).

## Models (checked 2026-12-21)

| Use | Model | Revision | License |
|---|---|---|---|
| voice/music split | demucs `htdemucs` (demucs 4.1.0) | package checkpoint | MIT |
| speech detection | silero-vad 6.3 | package | MIT |
| words + times | Systran/faster-whisper-small (int8) | 536b066 | MIT |
| voice emotion | emotion2vec/emotion2vec_plus_base (funasr 1.4.30) | b318240 | emotion2vec model license |
| music mood | laion/clap-htsat-unfused | 8fa0f1c | Apache-2.0 |
| propaganda tokens | QCRI/PropagandaTechniquesAnalysis-en-BERT | tag v0.1.0 | MIT |
| meme persuasion | nishan-chatterjee/multilingual-persuasion-detection-from-text | 996e640 | **GPL-3.0, research only** |
| zero-shot NLI | MoritzLaurer/deberta-v3-base-zeroshot-v2.0 | 8e7e5af | MIT |
| on-screen text | rapidocr_onnxruntime | package | Apache-2.0 |
| escalation (not run) | Qwen/Qwen2.5-VL-3B-Instruct | 6628554 | Qwen research license |

transformers 4.57.6, torch 2.11.0, CPU only. The QCRI model code is copied into `models.py`
instead of being run as remote code.
