# Local model log: an open model on our own laptop

We wanted a method that doesn't need Gemini: no API key, no daily quota, and a model we are allowed to
change. This log records how we chose it, how we tested it, what worked and what didn't.

All of this happened on December 21, 2026, on one laptop with an NVIDIA RTX 4060 (8 GB of graphics memory).
The code is `backend/local_mllm.py`, and the method is called **LOCAL**.

## 1. Choosing the model

We needed an open model that can watch *and* listen, is free to change (Apache 2.0), and fits in 8 GB.

| Model | Takes video + sound | Fits our laptop? |
|---|---|---|
| Qwen3-Omni 30B | Yes | No: needs 79 GB or more |
| Qwen2.5-Omni 7B | Yes | No: 31 GB for a 15-second video |
| Gemma 4 E4B, usual 4-bit version | Yes | No: 11 GB |
| **Gemma 4 E4B, 4.2 GB version for llama.cpp** | **Yes** | **Yes** |

We use the 4.2 GB version that Google trained to stay accurate when compressed ("QAT"). It runs in
llama.cpp, a small program that runs models locally. Our script starts llama.cpp, sends it the reel and
stops it at the end. The README says what to download.

**Gemma can't open a video file.** Its documented limits are 60 frames and 30 seconds of sound per piece.
So ffmpeg turns each reel into up to 60 still frames, each labeled with its time, and the sound in
30-second pieces. Longer reels get their 60 frames spread further apart.

**The prompt is word for word the same as Gemini's** (DIRECT's system prompt, built from `rubric.py`).
LOCAL only adds short labels such as "0.5 s:" before each frame. Otherwise we would be comparing
prompts, not models.

## 2. Checking it really sees and hears

On a kitten Short, we asked it to describe two frames and write out the speech, then compared that with
frames we pulled out ourselves.

- **Pictures:** mostly right. It got the gravel road, the grass and the caption "EXCUSE". It called the
  kitten a dog and read "OK" as "COOL".
- **Sound:** it wrote out the voiceover correctly.
- **But:** when scoring the same reel, it claimed "dramatic music", and asked directly, it said there was
  no music. **It sometimes invents evidence.**

## 3. First results

On the 5 Shorts we had labeled, it gave the same score as us **14 times out of 20 and was never more than
1 point off** (average kappa 0.58, where our target is 0.6). It gave three very different Shorts the same
scores, `1 1 2 1`, which can look decent on a small set without real judgment behind it.

On three reels we had earlier run through Gemini, LOCAL was close:

| Reel | LOCAL | Gemini 3.8 Flash |
|---|---|---|
| TATE | 1 2 3 2 | 0 1 2 2 |
| TRUMP | 1 1 2 0 | 0 1 2 0 |
| CLAUDE | 0 0 0 0 | 0 0 0 0 |

Scores are selective edits, loaded words, emotional cues and exaggeration. LOCAL gave too many 1s for
selective edits: its reasons were spoken words or a title card, not cuts.

## 4. Trying three settings

We tested these on **6 Shorts we had not labeled**, so we were not tuning on the reels we grade with.

| Setup | Average scores (4 categories) | Time per reel |
|---|---|---|
| 1 frame/s, no thinking (first version) | 0.5 1.2 2.0 0.7 | 15 s |
| **2 frames/s, no thinking (kept)** | 0.7 1.3 2.0 1.0 | 15 s |
| 2 frames/s, thinking | 0.7 1.7 2.0 **2.3** | 40 s |
| thinking + ffmpeg's cut list | 0.5 1.5 2.3 1.7 | 46 s |
| cut list, no thinking | 0.8 1.2 2.0 0.7 | 21 s |

- **Thinking: off.** It took almost 3 times as long and scored jokes as exaggeration ("my piss just
  frozen mid-stream", "I'm going to ruin all your furniture"), though the rubric says obvious jokes don't
  count. It can still be turned on with `LOCAL_THINKING=on`.
- **2 frames per second: kept.** It's harmless, but with the 60-frame cap it only changes reels shorter
  than 30 seconds.
- **ffmpeg's cut list: an option (`--grounded`).** Without thinking it changed little; with thinking it
  made scores jump around.

On our 5 labeled Shorts, the new default changed one score, to match our label (kappa 0.58 → 0.67). One
score on 5 reels is a small sign at most.

## 5. News reels

We took the two most recent Instagram reels from two outlets in each of five groups (left, lean left,
center, lean right, right): 20 reels. They were saved under shuffled names, so the labeler didn't show
the outlet. We labeled 7 of them.

**LOCAL did much worse on news: average kappa 0.15**, compared with 0.67 on Shorts.

- **Selective edits:** we gave 0 to all 7, and it gave 1 to 5 of them. It treats ordinary news editing
  as "removing context".
- **Exaggeration:** worse than chance (kappa −0.21).
- **A default answer:** it gave `1 2 2 1` to 6 of the 20 news reels.

**By political group, there was no left-to-right trend** in LOCAL's scores or in our 7 labels. Center
scored lowest, but its reels were a panel discussion and clips about a car and careers, so that likely
reflects the topics, not politics. With 4 reels per group and a model this unreliable on news, this
**isn't a result about bias by stance**. The finding is that LOCAL looks fine on entertainment Shorts
but over-scores news.

## 6. Where the time goes

For a 60-frame news reel, about 13 seconds to the scores:

| Step | Time |
|---|---|
| ffmpeg pulling out frames and sound | ~4 s |
| Picture + sound encoder | ~4 s |
| The 42 language layers, reading ~10,000 tokens | ~2 s |
| Writing the 4 scores | ~0.5 s |
| Writing the evidence and summary | up to ~8 s more |

We found the layer time by sending a text-only prompt of similar length: the layers read about 4,700
tokens per second.

This ruled out three ideas:

- **Removing layers** (which worked in our earlier VQA research): cutting a quarter of them would save
  about 0.5 s out of 13. Here, unlike VQA, the picture encoder is the expensive part.
- **A smaller Gemma (E2B)**, for the same reason.
- **Compressing it further:** it's already 4-bit. Going lower only shrinks the 2-second part and usually
  costs accuracy.

## 7. What made it faster

### Scores first
The shared output format already puts the scores before the evidence. So we stream the answer and take
the scores the moment they're written. The prompt and the output are unchanged, and **the scores were
exactly the same on all 4 reels we checked**:

| Reel | Before | Scores ready now |
|---|---|---|
| news01 (81 s) | 23.4 s | 13.0 s |
| news02 (177 s) | 23.5 s | 14.3 s |
| news13 (15 s) | 8.1 s | 5.2 s |
| short02 (44 s) | 14.6 s | 9.7 s |

`--scores-only` stops writing at that point, for fast batch runs.

### Fewer, smaller frames
Scores only, on 3 reels:

| Frames × detail per frame | Total time | Scores that changed |
|---|---|---|
| 60 × 140 tokens | 25.2 s | (baseline) |
| 60 × 70 | 21.1 s | none |
| 30 × 140 | 18.6 s | news05 |
| 16 × 70 | 13.3 s | news05 |

So 70 tokens per frame is now the default. These reels included labeled ones, but we compared against
the model's own full answer, not our labels.

Scores barely changing with a quarter of the frames suggests **Gemma relies mostly on the sound and words,
not the pictures**. That fits it being bad at selective edits.

## 8. A two-step check (cascade)

The idea comes from how large platforms check posts: a cheap check first, and a careful one only when the
cheap one is unsure.

- **Quick look:** 16 frames, scores only.
- **Sure enough?** llama.cpp reports how likely the model thought each score was. If every score is at
  least `SURE` likely, the quick scores are kept.
- **Otherwise:** the full 60-frame run with evidence.

Two bugs to know about. llama.cpp only reports real likelihoods when it is also asked for the runner-up
answers; otherwise everything reads 1.0. And our first code read the space before each number as the
score.

We set `SURE = 0.8`, then ran the quick look and the full run on all 34 reels. `check_cascade.py` shows,
for each level, how many reels stop after the quick look and how often those quick scores match the full run:

| SURE | Settled by the quick look | Quick = full (all 4 scores) | Average time |
|---|---|---|---|
| 0.5 | 26 of 34 | 18 of 26 | 9.1 s |
| 0.6 | 12 of 34 | 9 of 12 | 15.6 s |
| 0.7 | 3 of 34 | 3 of 3 | 19.3 s |
| 0.8 | 1 of 34 | 1 of 1 | 19.9 s |
| Full run alone | (none) | (none) | 14.8 s |

**The cascade didn't pay off with this model, because the model is almost never sure.** On 33 of the
34 reels, its least-sure score was below 75%, and on 20 of them below 60%. At 0.8, nearly every reel
needs both runs, so the cascade is slower than the full run alone. Only at 0.5 is it faster, and then
8 of 26 quick answers differ from the full run.

The quick look alone takes 5.2 s on average. Against our 12 labeled reels, it scored kappa 0.32, compared
with 0.40 for the full run, and the two agreed with each other at kappa 0.70. Both are far below our
0.6 target on news.

The model's low likelihoods may come from the rubric itself: choosing between "mild" and "clear" is hard
for people too. A cascade only helps if the cheap step is sometimes sure, so it needs a more confident
model first, for example one fine-tuned on our labels.

## 9. Reading the video faster

We timed each step on news01 (81 s, Instagram):

| Step | Before | Change | After |
|---|---|---|---|
| Frames | 3.5 s: ffmpeg decodes all 2,423 frames to keep 60 | Quick look only: read just the keyframes | 0.7 s |
| Sound | 1.3 s: ffmpeg runs once per 30 s piece | Read once, cut in Python, while the frames are read | 0.3 s, mostly hidden |

**Keyframes** are the full pictures a video stores every few seconds; the frames between them are only
changes. Reading only keyframes skips almost all decoding. This is used only for the quick look, and only
for VP9 (Instagram):
- Instagram stores a keyframe every 5 s, whatever happens on screen. Only 18 of 139 cuts on the news reels
  landed on one, so **cuts between keyframes are missed**. That's why the full run doesn't use it.
- YouTube's H.264 decodes about 3 times faster anyway, and with H.264 the keyframe times ffmpeg reports
  came out wrong (B-frames), so YouTube reels decode normally.
- Fewer than 8 keyframes (short reels): normal decoding.

Things that didn't help: decoding on the graphics card (2.3 s), more threads, smaller frames, jumping
straight to each keyframe (slower, ~2–3 s).

**A Windows bug we hit.** Running the two ffmpeg programs from Python threads made about 1 in 10 reels
stall for 5 s. It never happened in bash. Starting the sound program in the background, without threads,
fixed it: 0 stalls in 120 tries.

**Results on 34 reels:**

| | Before | After |
|---|---|---|
| Quick look, Instagram reels | 6.0 s (max 10.2) | **3.5 s** (max 4.9) |
| Quick look, YouTube reels | 4.3 s | 3.8 s |
| Quick look matches the full run on all 4 scores | 23 of 34 | 26 of 34 |
| Full run, time to scores | 9.5 s (max 33.7) | **7.6 s** (max 12.6) |

**The sound change alone moved 3 of 34 full-run scores.** The sound pieces are identical except for
rounding in a few samples, yet news02 went from 0 1 0 1 to 1 2 2 1. That moved the full run's kappa against
our 12 labels from 0.40 to 0.30. It doesn't mean the new run is worse: it shows how unstable the
model's scores are, and how little 12 reels can tell apart. We kept the change rather than choose a
version by its score on the labeled reels.

### Can Gemma read faster?

We timed only the reading step (llama.cpp's "prompt processing") on news01, ~6,500 tokens:

| Part | Time |
|---|---|
| Rubric and instructions (~1,000 tokens) | 0.5 s |
| 60 frames | 3.6 s, ~60 ms each |
| 81 s of sound | 1.2 s |

- Flash attention and bigger batches: no change.
- **Each picture costs about the same, whatever its size.** 4 frames tiled into one picture: 15 tiles at the
  same detail took 2.5 s instead of 3.6 s; at a quarter of the detail, 1.1 s. See "Tiles" below.
- An identical reel sent again is read in 0.04 s (llama.cpp keeps what it read). The rubric alone wasn't
  reused when the frames after it changed, at least with our settings.

### Tiles: four frames to a picture

`LOCAL_TILES=4` puts frames 2 by 2 in one picture (ffmpeg's `tile` filter), and the text before each
picture gives its four times. `LOCAL_IMAGE_TOKENS` sets the detail. On the 34 reels, against the full
run as it is now:

| Version | Same 4 scores as the full run | Time to scores (average / max) | Kappa, 12 labeled reels |
|---|---|---|---|
| Full run, 60 frames (now) | (itself) | 7.6 s / 12.6 s | 0.30 |
| 15 tiles, same detail (280 tokens) | 19 of 34 | 6.9 s / 11.7 s | 0.23 |
| 15 tiles, quarter detail (70 tokens) | 18 of 34 | 5.4 s / 10.1 s | 0.24 |
| Quick look, 16 frames (now) | 26 of 34 | 3.6 s / 4.9 s | 0.30 |
| Quick look, 4 tiles | 16 of 34 | 4.7 s / 30.3 s | 0.25 |

**Tiles change the scores far more than they save time.** At the same detail they save 0.7 s, yet 15 of
34 reels get different scores. Selective edits go up on average (0.68 → 0.85) and its kappa falls from
0.29 to 0.05. The edges between frames probably look like cuts, and nothing in a tile marks where one
frame ends. The quick look got slower, not faster (one reel took 30 s, possibly the laptop pausing). We
kept tiles off (`LOCAL_TILES=1`). A border between frames might help, but it's not tried.

## What we don't know yet

- **Whether any of this is right.** We have 12 labeled reels and only one labeler. The cascade was checked
  against the model's own full answer, not against people.
- **Whether LOCAL can be fixed on news.** Fine-tuning (LoRA) is the tool for accuracy, but it needs a few
  hundred labeled reels.
- **How Gemini does on the same news reels.** We haven't run DIRECT on them.

## For the browser extension later

ffmpeg's 4 seconds disappear, because the browser has already decoded the frames it's playing. Reading
the reel in chunks *while it plays* lets llama.cpp keep what it has read, so the scores could arrive
1–2 seconds after the video ends. It only works on a computer with a suitable graphics card.
