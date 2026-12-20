# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

- Judges at a high school AI Olympiad camp, watching the two partners demo it on a laptop or projector.
- Friends and other visitors who open the link, usually on a phone, and check a reel of their own.

Both matter equally.

## Product Purpose

ReelCheck shows which persuasion techniques a short video (Reel, TikTok) uses, and where in the video
they happen. A visitor uploads a reel and gets four scores from 0 to 3 (selective edits, loaded words,
emotional cues, exaggeration), a one-line summary, and timestamped evidence tied to words, sound or
visuals. Success is a visitor understanding in seconds *how* the reel is trying to move them.

## Positioning

It rates technique, not truth, and favors no political side. It is also a research project: two
methods (one model watching the video directly vs. a text-only model reading a script of it) are
compared against human labels.

## Operating Context

- A single upload and a wait of 10 to 60 seconds, sometimes about a minute more while the free server wakes up.
- Errors (too big, too long, limit reached, model down) are shown in plain words.
- Visitors are teenagers and camp judges; the copy is plain and short.

## Capabilities and Constraints

- One static HTML file on GitHub Pages, no build step. The backend is a FastAPI service on Render.
- The text method is not built yet and answers "not built yet".
- Limits: 50 MB, 180 seconds, 30 reels per visitor per day.

## Brand Commitments

- Name: ReelCheck.
- Accent blue `#004aad` and warm off-white `#f4f2ec` are chosen by the team and stay.
- The current page reads as AI-generated to the team: generic centered layout, bland typography, too much copy.

## Evidence on Hand

No real results, users or testimonials yet. Don't invent accuracy numbers or claims.

## Product Principles

- Show the evidence, not just a verdict: every score points to a moment in the reel.
- Technique, not truth; no side.
- Short words. A teenager should get it without reading paragraphs.
- Honest about being an AI that makes mistakes.
