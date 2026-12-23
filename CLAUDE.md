# ReelCheck

A high school AI Olympiad camp project by two partners. It detects persuasion and bias
techniques in short videos (Reels, TikToks) with two competing methods, scored on the same
rubric and compared against human labels.

- **DIRECT** (`backend/direct_mllm.py`, the repo owner's): one multimodal model watches and listens to the reel.
- **TEXT** (`backend/text_method.py`, Raymond's): ffmpeg pulls frames, hard-cut times and audio;
  Gemini describes the sound and the frames (never sees the rubric); the merged, channel-tagged
  script is scored by a text-only call.

Planned later: score vectors → k-means clusters → a shareable "FYP Wrapped" feed profile.

## Map

- `backend/rubric.py`: the shared contract. Categories, prompt text, `validate_result`, `score_vector`.
- `backend/video.py`: ffprobe helper and allowed file types.
- `backend/youtube.py`: reads YouTube Shorts links and asks YouTube whether they really are Shorts.
- `backend/links.py`: Instagram and TikTok reel links (the phone's Share button, Local only). Rebuilt from their id;
  the laptop downloads them with yt-dlp (`requirements-local.txt`), never Render.
- `backend/app.py`: FastAPI. Runs on Render's free plan (Docker, root directory `backend`), holds the API key.
- `backend/compare.py`: kappa, F1, MAE. No sklearn, on purpose.
- `backend/measure.py` + `direct_mllm.py --grounded`: the **GROUNDED** method. ffmpeg measures cuts, loudness
  jumps and silences, and Gemini gets the list with the normal prompt. Its own `config_id` and results folder.
- `backend/local_mllm.py`: the **LOCAL** method. Gemma 4 E4B on this computer through llama.cpp, with DIRECT's
  prompt. Frames and sound pieces instead of a video file. Render can't run it.
- `backend/local_server.py`: runs on the laptop for the website's Local button. `app.py` forwards the reel to
  `LOCAL_URL` (a fixed Tailscale Funnel address) with `LOCAL_SECRET`; anything without that password gets 401. Never log
  or commit `LOCAL_SECRET`, and never bind the laptop server to anything but 127.0.0.1.
- `labeler/label_app.html`: marks and scores reels by hand. Its `labels_<name>.csv` works in `compare.py`.
- `backend/check_evidence.py`: experiment. Do claimed cuts match real cuts found by ffmpeg, beyond chance?
  Never on GROUNDED, which is told where the cuts are.
- `direct_mllm.py --no-audio`: experiment. Same prompt, silent video; its own `config_id` and results folder.
- `docs/index.html`: the whole website. One file, no build step, served by GitHub Pages. Its look (the
  "ratings card" direction) is recorded in `.impeccable/surfaces/` and `DESIGN.md`.
- `extension/`: Chrome extension, a ReelCheck button on Instagram, TikTok and YouTube Shorts. `media.js` finds each
  reel's real file address in the data the page loads, and `background.js` downloads it and sends it to the same
  server (CORS lets only the website call it from a page). If that fails, `content.js` records the reel while it
  plays, and `webm.js` writes in the length Chrome's recordings leave out. Its auto-check (Local only) checks each reel
  as it plays; `local_server.py` stops a visitor's older reel when their newer one comes in (`X-Visitor`).
- `labels/`: human label CSVs. `results/`, `reels/` and `models/` are gitignored.
- `zeroshot/`: ZERO-SHOT method, an experiment (not the Gemma LOCAL method). Pretrained models + rules, no LLM, no API, own venv
  (`zeroshot/.venv`). Too heavy for the server: never import it from `backend/`. `app.py` only forwards
  `method=zeroshot` to `serve.py` on the laptop (port 7862, behind `LOCAL_SECRET`, tunnel path `/zeroshot`). `classify.py --results`
  writes the shared result format for `compare.py`. Its thresholds must be calibrated (`evaluate.py`)
  on clips that are not in the final comparison.

## Commands (PowerShell, from `backend/`, with the venv on)

    python -m pytest
    python -m uvicorn app:app --port 7860 --reload
    python direct_mllm.py ../reels --out results/direct --runs 3
    python text_method.py ../reels --out results/text --runs 3
    python compare.py --human ../labels/human.csv --methods results/direct results/text

## Rules

- **Don't call the real Gemini API unless the user says so.** It costs money. Tests use `FakeGemini`
  in `tests/conftest.py`.
- Never print, log, commit or return the API key. `raw_output` never leaves the server: the API
  sends only `PUBLIC_KEYS`.
- Changes to `rubric.py` affect both methods and the human labels. Both partners agree first.
  Any change to prompt text changes `config_id`, so every reel gets re-run.
- Both methods use `rubric_text()`, `SCORING_RULES` and `OUTPUT_FORMAT` unchanged. Otherwise the
  comparison measures prompts, not methods.
- `valid: False` from `validate_result` means the zeros are placeholders. Never save or compare them.
- Don't tune prompts on the same labeled reels used for the final comparison.
- The rubric scores technique, not truth, and favors no political side.
- Error messages in `ModelError`, `BadVideo` and `HTTPException` are shown to visitors: plain words,
  no internals.
- Keep it simple. Both partners should be able to read and explain every file.

## Gotchas

- GROUNDED decodes the whole video, which is slow on Render's 0.1 CPU. See "measuring" in the timing line.
- The website saves finished results in the visitor's browser (localStorage, by file hash and method). After
  a prompt change, old saved results still show until someone clicks "Check it again".
- Gemini samples video at 1 fps by default, which misses fast cuts. We set `DIRECT_FPS=4`.
- `DIRECT_THINKING` (low/medium/high) changes speed and `config_id`. Each analysis logs a timing line
  (how long the upload and each model took) to stderr, which shows in Render's Logs tab.
- Gemini is often overloaded and can take a minute to say so (503). After 15 s the website also asks
  `DIRECT_FALLBACK_MODEL` and uses the first answer (`_race`). The command line never does, so research results all come from one model. Rerun the command to fill in failed reels.
- The website sends each reel twice at once: `method=quick` (`DIRECT_QUICK_MODEL`, a small model, seconds) and
  the careful check, whose scores replace the quick ones. Quick scores are never saved, and have their own
  daily count. It thinks (medium) only on reels of 15 s or more. QUICK is a website feature, not a research method.
- Pasted YouTube Shorts links go to Gemini as links (`analyze_short`), so nothing is downloaded. Website only,
  and only for DIRECT and the quick look: GROUNDED and TEXT need the file. The page's YouTube player gives the
  length, which it only knows once playing, so the page plays the Short muted for a moment. Normal YouTube videos
  are refused, because Gemini may bill the sound of a whole long video even when asked for a clip.
- google-genai uses `httpx2`, not `httpx`. Catch `httpx2` errors, or dropped connections go unnoticed.
- Gemini's request limit is 20 MB after base64, so files over 14 MB go through the Files API.
- `temperature=0` is deprecated and may be ignored by newer Gemini models. Measure repeatability
  with `--runs` and `--consistency`.
- The daily limit is kept in memory, so it resets when the server restarts. Render's free plan
  restarts it after every 15 idle minutes.
- `GET /health` (also `/info`, which the page uses because EasyPrivacy blocks `onrender.com/health`) returns `your_ip`, the address the daily limit counts. If different visitors see the
  same one, `client_ip()` needs fixing.
- LOCAL on the laptop (60-frame reel): ffmpeg ~4 s, picture + sound encoder ~4 s, the 42 language layers only ~2 s,
  scores ~0.5 s, evidence up to ~8 s. So cutting layers or a smaller Gemma barely helps; fewer frames does.
  Each picture costs ~60 ms whatever its size. Instagram's VP9 is slow to decode: the quick look reads only its
  keyframes (`KEYFRAME_CODECS`). Don't run ffmpeg from Python threads: on Windows it sometimes stalled 5 s.
- The server has 512 MB of RAM and 0.1 CPU: don't load models like Whisper on it, call an API.
- The text method's describers must describe, not judge. If they see the rubric, the text method
  stops being a separate method.
- Pushing to `main` with changes in `backend/` deploys right away.
