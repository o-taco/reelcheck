# ReelCheck

ReelCheck finds persuasion techniques in short videos and shows where they happen. It scores four
things from 0 to 3: selective edits, loaded words, emotional cues and exaggeration. It rates the
technique, not whether the video is true.

We built two methods and compare both against human labels:

- **Direct**: one AI model watches and listens to the whole reel.
- **Text**: the reel is turned into a written script, and a text-only model scores the script. ffmpeg pulls frames, cut times
  and the audio; Gemini describes the sound and the frames without judging them; then Gemini
  scores only the written script, with the same rubric and prompt rules as Direct.
- **Zero-shot** (experiment, `zeroshot/`): no LLM and no API. Pretrained models (Whisper, OCR, CLAP,
  a propaganda-technique BERT, zero-shot NLI) plus simple rules, about 3-12 s per 30 s reel on a desktop CPU.
  It runs on our own computer only, never on the website's server: `zeroshot/serve.py` serves the website
  with its Text tab running zero-shot, and answers the extension's and the website's **Zero-shot** button
  (Render forwards those to the laptop, like Local). See `zeroshot/README.md` and "Zero-shot on the website" below.

Website: https://o-taco.github.io/reelcheck

On the website you can upload a video or paste a YouTube Shorts link. Instagram and TikTok links don't work,
so download those reels first. Links use the Direct method.

## Setup (Windows, PowerShell)

You need Python 3.12 and ffmpeg (`winget install Gyan.FFmpeg`, then reopen the terminal).

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r backend\requirements-dev.txt
Copy-Item .env.example .env
```

If PowerShell won't run the activate script, run
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.

Get a key at https://aistudio.google.com/apikey and put it in `.env`. Never commit that file.

## Run it

All commands run from `backend/` with the venv on.

```powershell
cd backend
python -m pytest                                              # tests, no API calls

python direct_mllm.py ..\reels\reel01.mp4                     # one reel, prints JSON
python direct_mllm.py ..\reels --out results\direct --runs 3  # whole folder, 3 times each
python text_method.py ..\reels\reel01.mp4                    # same for the text method,
python text_method.py ..\reels --out results\text --runs 3    # its JSON includes the script
```

Finished reels are cached, so you can stop and rerun without paying twice. Changing a model,
the fps or a prompt reruns everything.

To try the website, use two terminals, then open http://localhost:8000:

```powershell
python -m uvicorn app:app --port 7860       # in backend/
python -m http.server 8000 -d docs          # in the main folder
```

## Label reels

1. Put the videos in `reels/` with simple names: `reel01.mp4`, `reel02.mp4`.
2. Each person copies `labels/template.csv` to their own file, such as `labels/raymond.csv`.
3. Watch each reel twice, the second time with attention to cuts and sound. Score every category:
   0 not present, 1 mild or brief, 2 clear or deliberate, 3 heavy and drives the reel. The full
   definitions are in `backend/rubric.py`. If you can't decide between two scores, pick the lower one.
4. Label alone. Don't look at each other's scores or the model's scores first.
5. Check how well you agree:
   `python compare.py --agreement ..\labels\a.csv ..\labels\b.csv`.
   If kappa is below 0.6, talk about the rubric definitions, then label again.
6. Talk through the reels you scored differently and save the agreed scores as `labels/human.csv`.

Use some reels for improving prompts and keep the others for the final comparison. Testing on the
reels you tuned on makes the results look better than they are.

## Compare

```powershell
python compare.py --human ..\labels\human.csv --methods results\direct results\text results\zeroshot
python compare.py --consistency results\direct
```

- **kappa**: agreement beyond luck. Big misses count more. 1 is perfect, 0 is luck, our target is 0.6.
- **F1**: how well a method spots that a technique is there at all (score 1 or more).
- **MAE**: how many points off it is on average.

With only a few reels these numbers jump around a lot, so always report how many reels you used.

## The grounded method

Plain Direct makes Gemini find every cut and sound change by itself. Grounded measures them first with ffmpeg
(cuts, sudden loudness jumps, silences), then gives Gemini the list along with the video. Everything else is
the same, so the comparison shows whether the measurements help:

```powershell
python direct_mllm.py ..\reels --out results\grounded --grounded
python compare.py --human ..\labels\human.csv --methods results\direct results\grounded
```

## The local method

An open model (Gemma 4 E4B) scores the reels on your own computer: no API key, no quota, and we could fine-tune
it later. It needs an NVIDIA GPU with about 8 GB of memory. It can't open videos, so ffmpeg gives it still frames
(2 per second, 60 at most) and the sound in 30-second pieces. The prompt is the same as Direct's.
`--grounded` also gives it ffmpeg's list of cuts and sound changes, like the grounded method. Thinking is off:
`$env:LOCAL_THINKING = "on"` turns it on, but on 6 test Shorts it took 3 times as long and scored jokes as exaggeration.

Set it up once. Everything goes in `models/`, which git ignores:

1. Download two files from [this page](https://huggingface.co/unsloth/gemma-4-e4b-it-qat-GGUF/tree/main) into
   `models/`: `gemma-4-E4B-it-qat-UD-Q4_K_XL.gguf` (4.2 GB) and `mmproj-F16.gguf` (1 GB).
2. From [llama.cpp's releases](https://github.com/ggml-org/llama.cpp/releases/tag/b13581), download the two
   `win-cuda-12.4-x64` zips (one starts with `llama`, one with `cudart`) and unzip both into `models/llama.cpp/`.

```powershell
python local_mllm.py ..\reels --out results\local
python compare.py --human ..\labels\human.csv --methods results\direct results\local
python local_mllm.py ..\reels --out results\local_fast --scores-only    # stops after the scores: same scores, no evidence
```

Each result says when the scores were ready (`scores_seconds`) and when it finished (`seconds`).

`--cascade` takes a quick look with 16 frames first (on Instagram reels, only keyframes: faster, but it can miss cuts), and does the full run only when the model is less than 80% sure
of a score. How we tested all this is in `LOCAL_LOG.md`.

### The local method on the website

The website's **Local** button works only while the laptop runs Gemma. Render can't run the model, so it sends
the reel to the laptop through a tunnel, with a password. When the laptop is off, the button is greyed out.

Once:

1. Install [Tailscale](https://tailscale.com/download) (free) and sign in. Run
   `tailscale funnel --bg 7861` and approve Funnel when it asks. This prints a fixed
   `https://<computer>.<name>.ts.net` address, and Funnel stays on after restarts.
2. Put that address in Render as `LOCAL_URL`.
3. Put a long random password in `.env` as `LOCAL_SECRET=...`, and the same one in Render
   (Environment, `LOCAL_SECRET`). Never commit or share it.

Each time (plug the laptop in: on battery the graphics card is about twice as slow), from `backend/`:

```powershell
python local_server.py      # Gemma loads; the button turns on within about 30 seconds
```

Close the window to turn Local off again. `tailscale funnel --https=443 off` closes the address for good.

The laptop scores one reel at a time. A second visitor waits up to a minute, then gets "busy".

### Zero-shot on the website

The **Zero-shot** button (website, extension, phone) works while `zeroshot/serve.py` runs on the laptop. With
`LOCAL_SECRET` in `.env`, serve.py also listens on 127.0.0.1:7862, behind the same password, and Render forwards
Zero-shot reels to `LOCAL_URL` + `/zeroshot`. Once, put that path on the tunnel:

```powershell
tailscale funnel --bg --set-path /zeroshot http://127.0.0.1:7862
```

Then, each time, from `zeroshot/`: `.\win.ps1 serve.py`. Render needs nothing new (set `ZEROSHOT_URL` only if
Zero-shot lives at another address). On the laptop itself the extension asks serve.py directly. Zero-shot isn't
calibrated yet, so Wrapped says which method checked each reel and can print a receipt for one method alone.

### Share from your phone (Android)

The website installs as an app, and then shows up in Instagram's and TikTok's **Share** menu. Sharing a reel
sends its link; Render passes it to the laptop, which downloads the reel with `yt-dlp` (those sites block
servers like Render) and checks it with Local. So it works only while `local_server.py` runs.

1. On the laptop, once, from `backend/` with the venv on: `pip install -r requirements-local.txt`.
2. On the phone, open the website in Chrome, tap the menu, **Add to Home screen**, **Install**.
3. In Instagram, tap **Share** on a reel, then **ReelCheck** (it may be under **More** the first time).

Pasting an Instagram or TikTok link into the website works too, with Local. `backend/links.py` accepts only
real reel links and rebuilds them from their id, so the laptop never downloads anything else. If Instagram
wants a login, export its cookies from a browser to a `cookies.txt` (outside the repo) and put its path in
`.env` as `YTDLP_COOKIES=...`. Never commit that file: it signs in as you. The downloaded reel is deleted when
the check ends, like uploads.

## The browser extension

`extension/` puts a **ReelCheck** button on Instagram, TikTok and YouTube Shorts (Chrome or Edge). It's about
30 KB, because it uses the same server as the website: Gemini, or Local while the laptop is on.

To install it: open `chrome://extensions`, turn on **Developer mode**, click **Load unpacked** and pick the
`extension` folder. After changing a file, click the reload arrow on its card and reload the reel's tab.

How it works:

- These sites stream reels in pieces, but the data the page loads about each reel also lists a normal video file.
  `media.js` runs inside the page and notes those addresses. When you press **Check this reel**, `background.js`
  downloads the file and sends it right away, so results can land while the reel is still playing (Local:
  about 20 s for a 48 s reel).
- If it can't find or download the file, it falls back to recording the reel while it plays from the start,
  with sound (even muted), until it loops. Then you wait the reel's length plus the check.
- YouTube Shorts with Gemini skip both: the server takes the link, like the website does.
- **Auto (Local or Zero-shot)**: every reel is checked, and the next ones in the feed are checked *before you
  reach them* (the page's data lists the reels it has loaded, in order), so results are ready the moment a reel
  starts. It uses whichever of the two is picked (Gemini costs money per reel, so never Gemini). Scroll on and a
  check that's no longer wanted stops, here and on the laptop (`local_server.py` and `serve.py` keep only each
  visitor's newest reel; Zero-shot can only stop a reel before it starts or between its two steps). It never records, so a reel whose file can't be found is skipped; a reel that
  failed is tried again after 30 s.
- **Check ahead** (2, 5 or 10 reels, in the panel): how far past the reel on screen Auto checks. More is ready
  sooner on long reels, but means more downloads, and work wasted on reels you skip. It only reaches reels the
  page has loaded, and the laptop does one at a time (about 10 s each), so fast scrolling outruns any setting.
- **The overlay** (`overlay.js`) draws on the playing reel: score chips in the corner, a timeline of flagged
  stretches along the bottom, and when a flagged moment plays, a note beside the video with a line pointing in.
  Emotional cues in the sound give the whole video a thick border and a SOUND tag. It uses the website's look
  (paper, ink, hard edges), works with the panel closed and never blocks clicks. Untick **Show notes and the
  timeline on the video** to hide it: Auto keeps checking, and results still go to the panel and to Wrapped.
- **On the laptop itself**, put `LOCAL_SECRET` in the panel's *Laptop settings*: the extension then talks to
  `local_server.py` on 127.0.0.1 directly, which skips Render (faster, and no daily limit).
- **Your feed, wrapped** (`wrapped.html`): every reel checked, printed as a receipt one part per tap (tap, Space
  or the right arrow; the left side or left arrow goes back), each part on its own colour. It shows spreads, not
  just the biggest numbers: how many reels sat at each level per category, your feed's mix (each reel counted once,
  for the trick it used most) and the feed type that comes from it, the top trick's quotes, how points per reel
  spread from 0 to 12 (middle reel, middle half), and the average through the day in 3 hour blocks. At the end it
  tears off, and a 1080x1920 share card downloads. `wrapped.html?example` prints made-up reels, labelled as an
  example, for demos. Only scores, evidence and summaries are kept, never the videos or their addresses.
  Downloaded reels are only held in memory while they're sent, and the laptop deletes its copy when the check
  ends, so no files pile up.
- Chrome's recordings leave out how long they are, and the server needs that, so `webm.js` writes it in.
- The page can't talk to our server (CORS lets in only the website), so `background.js` sends the reel.

Tested in headless Chrome on a local page: the file finder picked the right reel and size from Instagram-shaped
data; news13 recorded as 14.9 s with sound, and Local gave the recording the same scores as the original mp4.
If Instagram or TikTok change how their data looks, the finder stops finding files and every check records.

## Experiments

These test what the model really pays attention to. Use the same reels for each.

**Does it use the sound?** Run the reels again with the audio removed, then compare the two runs:

```powershell
python direct_mllm.py ..\reels --out results\direct_noaudio --no-audio
python compare.py --human ..\labels\human.csv --methods results\direct results\direct_noaudio
```

If emotional cues barely drop without sound, the model wasn't really listening.

**Does it miss fast cuts?** Run with `$env:DIRECT_FPS = "1"` into `results\direct_fps1`, then compare the
same way. Run `Remove-Item Env:DIRECT_FPS` afterwards.

**Are its cuts real?** ffmpeg finds the actual cuts, and this checks every cut the model claimed against them:

```powershell
python check_evidence.py results\direct ..\reels
```

It prints how many claimed cuts match a real one, and how many would match by luck alone. Only the
first number being much higher than the second means the model is really watching for cuts.
Don't run this on grounded results: that method is told where the cuts are.

## Deploy

The website runs on GitHub Pages and the backend on Render's free plan.

### 1. GitHub

With the [GitHub CLI](https://cli.github.com) signed in, from the main folder:

```powershell
git init -b main
git add .
git status          # check that .env and videos are NOT listed
git commit -m "ReelCheck"
gh repo create reelcheck --public --source . --push
```

### 2. Render (backend)

1. Sign in at https://dashboard.render.com with GitHub.
2. **New → Web Service**, connect GitHub and pick the `reelcheck` repo.
3. Fill in the form:
   - Language: **Docker**
   - Branch: `main`
   - Root Directory: `backend`
   - Dockerfile Path: leave the default (`./Dockerfile`, relative to the root directory)
   - Instance type: **Free**
   - Environment variable: `GEMINI_API_KEY`, your key
   - Advanced → Health Check Path: `/health`
4. Click **Deploy web service** and wait for the build.
5. Open `https://<your-service>.onrender.com/health`. It should say `"status":"ok"`.
6. Open the same page on a phone using mobile data. `your_ip` should be different from the one on your
   computer. If it's the same, the daily limit is counting everyone as one person.

### 3. GitHub Pages (website)

1. In `docs/index.html`, set `SERVER_URL` to your Render address, without a slash at the end.
2. Commit and push:

   ```powershell
   git add docs/index.html
   git commit -m "Connect the website to the backend"
   git push
   ```

3. In the repo on GitHub: **Settings → Pages → Deploy from a branch**, branch `main`, folder `/docs`,
   **Save**. After a minute or two the site is at https://o-taco.github.io/reelcheck.

From then on, every push to `main` updates the website, and Render redeploys when `backend/` changed.

### Good to know

- The free server sleeps after 15 idle minutes and takes about a minute to wake. Open the site a couple
  of minutes before a demo.
- The daily limit is per visitor and resets when the server restarts. Also set a spending limit on the
  Gemini key's project in Google AI Studio.
