# Speed log: from about 3 minutes to about 6 seconds

ReelCheck used to take 174 seconds to show scores for a 19-second reel. The first scores for that same reel
now take about 6 seconds. A slower, more careful check still runs behind them and replaces
them when it finishes.

All of this happened on December 20, 2026.

| Same 19-second reel | Time to first scores |
|---|---|
| Before: one model, then a backup (on our website) | 174 s |
| Gemini 3.8 Flash alone (our computer) | 108 s |
| Flash-Lite, no thinking (our computer) | 1.7 to 2.5 s |
| **Flash-Lite with medium thinking, what the site uses now (our computer)** | **5.4 to 9.2 s** |

The website adds upload time on top, and we haven't timed the new version there yet. The careful
check is not faster than before: it took 19 to 108 seconds in our tests, depending on the reel and on how
busy Google was.

## What we did

### 1. Measured before fixing
We first guessed that the AI's thinking or the video size was the problem. So we made the
server log how long each step takes. For the 174-second check it said:

- 136 s waiting for Gemini 3.8 Flash, which was overloaded and finally refused
- 38 s for the backup model to answer

The video was only 1.8 MB, and the model did little thinking. **Most of the time was spent waiting in
line**, so sending fewer frames or a smaller file would not have helped much.

### 2. Raced two models
Instead of waiting for the main model to refuse, the server now gives it 15 seconds, then asks a backup model too
and uses whichever answers first. This is called a *hedged request*.

It limits the worst waits, but it wasn't enough. When Google was very busy, the backup got
refused too.

### 3. Showed a quick look first
This was the big one. The website now sends each reel to two models at once:

- **Quick look:** Gemini 3.5 Flash-Lite, a small, fast model. Its scores show first.
- **Careful check:** Gemini 3.8 Flash. Its scores replace the quick ones. If it fails, the quick
  scores stay up.

We tested both on the same 3 reels, one run each:

| Reel | Length | Flash-Lite | 3.8 Flash |
|---|---|---|---|
| CLAUDE | 7 s | 4.5 s | 37 s |
| TATE | 19 s | 2.5 s | 108 s |
| TRUMP | 8 s | 4.3 s | 19 s |

Flash-Lite was about 15 times faster in total. The models gave the same score 9 times out of 12, and
the other 3 were one point apart.

### 4. Let it think, but only on longer reels
Flash-Lite often missed the sound in the 19-second reel, so we tried letting it think first, with 3 runs per
reel for each setting:

| | No thinking | Low | Medium |
|---|---|---|---|
| Pointed out sound in TATE | 1 of 3 runs | 1 of 3 | 3 of 3 |
| Gave CLAUDE all 0s, like 3.8 Flash | 3 of 3 runs | 0 of 3 | 1 of 3 |
| Same score as 3.8 Flash | 28 of 36 | 29 of 36 | 27 of 36 |

Low did no actual thinking. Medium noticed more sound, but also found techniques in CLAUDE, an
ordinary reel where 3.8 Flash found none. So the quick look uses medium thinking on reels of 15 seconds or more, and none on
shorter ones.

### 5. Two smaller fixes
- **Saved results:** a reel you already checked opens instantly in the same browser.
- **Dropped connections:** our code wasn't recognizing them, so it never retried. Now it does.

## What we gave up
- Each reel uses two AI checks instead of one, so we reach the free limits sooner.
- The scores can change when the careful ones arrive.
- Thinking made Flash-Lite less steady: on TATE, it scored selective edits 0, 1 and 2 in three runs.

## What we don't know yet
- **Whether the quick scores are right.** We only compared them with another AI model. We still need
  human labels to know which model is more accurate.
- **Whether this holds for other reels.** We tested 3, and the 15-second cutoff is a guess based on them.
- **How fast it is on a busy day.** Times depend on how overloaded Google is.
