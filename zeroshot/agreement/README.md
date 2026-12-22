# Method agreement on reels clip_050-clip_067 (no human labels)

Scores 0-3 per category, one run each, first 30 s for zero-shot. Written by `make_report.py`;
per-reel scores are in `scores.csv`. clip_051 is not in English, a known limit of the local methods.

## Reels scored

- **zeroshot**: 17 reels (pretrained models, no LLM)
- **local**: 17 reels (gemma-4-E4B-it-qat-UD-Q4_K_XL.gguf)
- **direct**: 2 reels (gemini-3.8-flash)
- **direct_36**: 5 reels (gemini-3.6-flash)
- **grounded**: 4 reels (gemini-3.8-flash)
- **text**: 1 reels (gemini-3.8-flash)

## Mean level per category

| method | selective_edits | loaded_words | emotional_cues | exaggeration |
|---|---|---|---|---|
| zeroshot | 0.59 | 0.41 | 0.18 | 0.06 |
| local | 0.18 | 0.41 | 1.41 | 0.47 |
| direct | 0.00 | 0.00 | 0.50 | 0.50 |
| direct_36 | 0.00 | 0.00 | 0.80 | 0.40 |
| grounded | 0.00 | 0.00 | 0.50 | 0.25 |
| text | 0.00 | 0.00 | 1.00 | 0.00 |

## Pairwise agreement (reels both methods scored)

Cells: exact match / within 1 / weighted kappa. Pairs with fewer than 5 shared reels are left out.

| pair | n | selective_edits | loaded_words | emotional_cues | exaggeration |
|---|---|---|---|---|---|
| zeroshot vs local | 17 | 0.65 / 0.82 / 0.09 | 0.47 / 0.82 / -0.11 | 0.06 / 0.71 / 0.10 | 0.76 / 0.88 / 0.17 |
| zeroshot vs direct_36 | 5 | 0.60 / 0.60 / 0.00 | 0.60 / 0.80 / 0.00 | 0.40 / 1.00 / 0.44 | 0.80 / 1.00 / 0.55 |
| local vs direct_36 | 5 | 0.80 / 1.00 / 0.00 | 0.60 / 0.80 / 0.00 | 0.60 / 1.00 / 0.69 | 0.60 / 0.80 / 0.55 |

## Notes

- direct (gemini-3.8-flash), grounded and text stopped early: the free Gemini tier allows 20 requests a day
  per model, and 503 "overloaded" retries used some of them. direct_36 is direct on gemini-3.6-flash, also partial.
- Zero-shot and Local (Gemma 4 E4B via the website's laptop) scored all 17 reels. They agree barely better
  than chance (kappa about 0.1). Gemma gives almost every reel emotional_cues 1; zero-shot discounts emotion
  when no one speaks and flags selective_edits more often.
- Thresholds of zero-shot are uncalibrated (0.5). Human labels were left out on purpose.
