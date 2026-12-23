---
name: ReelCheck
description: See which persuasion techniques a short video uses, and where.
colors:
  ground: "#f4f2ec"
  paper: "#fffdf8"
  ink: "#141414"
  muted: "#57534b"
  blue: "#004aad"
  blue-dark: "#00387f"
  error: "#a4161a"
  channel-words: "#7c3aed"
  channel-sound: "#c2410c"
  channel-visuals: "#0f8a6a"
typography:
  display:
    fontFamily: "Archivo, Arial Narrow, Arial, sans-serif"
    fontSize: "clamp(32px, 4vw, 46px)"
    fontWeight: 900
    lineHeight: 0.95
    fontVariation: "'wdth' 70"
  numeral:
    fontFamily: "Archivo, Arial Narrow, Arial, sans-serif"
    fontSize: "clamp(48px, 6vw, 68px)"
    fontWeight: 900
    lineHeight: 0.95
    fontFeature: "tnum"
    fontVariation: "'wdth' 70"
  headline:
    fontFamily: "Archivo, Arial Narrow, Arial, sans-serif"
    fontSize: "24px"
    fontWeight: 900
    lineHeight: 0.95
    fontVariation: "'wdth' 70"
  sentence:
    fontFamily: "Archivo, Arial Narrow, Arial, sans-serif"
    fontSize: "clamp(19px, 2vw, 23px)"
    fontWeight: 400
    lineHeight: 1.3
  body:
    fontFamily: "Archivo, Arial Narrow, Arial, sans-serif"
    fontSize: "17px"
    fontWeight: 400
    lineHeight: 1.45
  small:
    fontFamily: "Archivo, Arial Narrow, Arial, sans-serif"
    fontSize: "15px"
    fontWeight: 400
    lineHeight: 1.45
  label:
    fontFamily: "Archivo, Arial Narrow, Arial, sans-serif"
    fontSize: "13px"
    fontWeight: 700
    lineHeight: 1.25
    letterSpacing: "0.03em"
rounded:
  none: "0px"
spacing:
  side: "clamp(20px, 4vw, 56px)"
  section: "32px"
  card-x: "22px"
  cell: "12px 18px 14px"
components:
  button-primary:
    backgroundColor: "{colors.blue}"
    textColor: "#ffffff"
    rounded: "{rounded.none}"
    padding: "10px 22px"
  button-primary-hover:
    backgroundColor: "{colors.blue-dark}"
  button-primary-busy:
    backgroundColor: "{colors.muted}"
  switch-option:
    backgroundColor: "{colors.ground}"
    textColor: "{colors.ink}"
    rounded: "{rounded.none}"
    padding: "8px 16px"
  switch-option-selected:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.ground}"
  ratings-card:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    rounded: "{rounded.none}"
  rating-cell:
    typography: "{typography.numeral}"
    padding: "{spacing.cell}"
  rating-cell-high:
    textColor: "{colors.blue}"
  status:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    padding: "12px 16px"
  status-error:
    textColor: "{colors.error}"
  tooltip:
    backgroundColor: "{colors.ink}"
    textColor: "#ffffff"
    padding: "8px 10px"
    width: "280px"
---

# Design System: ReelCheck

## Overview

**Creative North Star: "The Ratings Board"**

Every reel gets a ratings card, like the boxed card shown before a movie trailer: a heavy black frame, a sentence that says what the reel does, and four big numbers. The rest of the site is built from the same material: a warm off-white page cut into areas by thick square black rules. Nothing floats, nothing is rounded, nothing glows.

The voice is loud but short. Display text is Archivo squeezed to 70% width at weight 900, in capitals. Everything people actually read is normal-width Archivo at 17px. Blue is the brand colour and is kept for things that matter: the wordmark, the main button, high scores and timestamps.

**Key Characteristics:**
- Square everywhere: no radius, no drop shadows.
- Areas are split by black rules in three weights (2, 3, 6 px).
- Condensed black capitals for display and numerals, normal width for text.
- Blue means "brand, action or high score", never decoration.
- Three channel colours (words, sound, visuals) appear only in the timeline and its legend.

## Colors

A warm paper palette with one strong blue and three channel colours that only mark where evidence comes from.

### Primary
- **ReelCheck Blue** (`blue`): the wordmark, the "Check a reel" button, score numerals of 2 or more, evidence timestamps, the focus ring, the loading meter and text selection. A team commitment; do not change it.
- **Pressed Blue** (`blue-dark`): hover state of the main button only.

### Neutral
- **Warm Ground** (`ground`): the page background. A team commitment; do not change it.
- **Card Paper** (`paper`): a slightly lighter surface inside the ratings card, the drop frame and the status box, so boxed things sit "on" the ground.
- **Ink** (`ink`): all text and every rule. Also the selected switch option, the playhead and the tooltip background.
- **Muted Ink** (`muted`): secondary text (meta lines, notes, file name, axis, footer) and the example card's numbers.
- **Error Red** (`error`): border and text of the status box when something fails. Never used for scores.

### Channel colours
- **Words Violet** (`channel-words`), **Sound Orange** (`channel-sound`), **Visuals Green** (`channel-visuals`): fill the timeline marks and the legend squares, one per channel. They never colour text, buttons or scores.

### Named Rules
**The Blue Means Something Rule.** Blue is only for the brand, the main action and scores that are Clear or Heavy (2 or 3). A score of 0 or 1 stays ink. If blue is on something just to look nice, take it off.

**The Channel Colours Stay in the Timeline Rule.** Violet, orange and green identify words, sound and visuals. Outside the timeline and its legend they don't appear.

## Typography

**Display Font:** Archivo variable, self-hosted (`docs/fonts/archivo-latin.woff2`, weights 400-900, widths 62-125%), with Arial Narrow and Arial as fallbacks.
**Body Font:** the same Archivo at normal width (100%).

**Character:** One family, two widths. The squeezed black capitals sound like a movie rating board; the normal-width text stays easy to read on a phone.

### Hierarchy
- **Display** (900, 70% width, uppercase, `clamp(32px, 4vw, 46px)`, 0.95): the card title. The wordmark uses the same style at 34px (28px on phones); the empty drop frame's "Drop a reel here" at 28px.
- **Numeral** (900, 70% width, tabular figures, `clamp(48px, 6vw, 68px)`): the four score numbers in the card.
- **Headline** (900, 70% width, uppercase, 24px): section headings such as "Where it happens".
- **Sentence** (400, `clamp(19px, 2vw, 23px)`, 1.3, `text-wrap: pretty`): the card's descriptor sentence; the score words inside it are 800.
- **Body** (400, 17px, 1.45): normal text, buttons (600-700), evidence lines.
- **Small** (400, 15px): meta lines, notes, legend, footer. Axis numbers and tooltip are 14px.
- **Label** (700, 13px, uppercase, 0.03em): the category names at the top of each score cell. Only there.

### Named Rules
**The Two Widths Rule.** Condensed (70%) is only for display text and numerals. Anything longer than a few words is normal width.

**The Tabular Numbers Rule.** Scores, timestamps and the time axis use tabular figures so digits line up.

## Layout

- **Header:** one ruled bar, wordmark left, Direct/Text switch and main button pushed right. Side padding is `spacing.side` everywhere on the page.
- **Desktop (above 760px):** a two-column grid. Left column (280-400px) holds the reel in a 9:16 frame, max 324px wide and sticky 24px from the top, with a 3px rule on its right. The right column holds the ratings card and, under it, the timeline; it stops at 980px wide. Sections get 32px of padding.
- **Phone (760px and below):** one column in this order: card, reel (max 300px, centred, not sticky), timeline. The wordmark takes its own line; the four score cells become a 2 by 2 grid; timeline rows put the label above the lane.
- **Spacing rhythm:** 22px inside the card, 12-18px inside cells and rows, 36px above section headings.

## Elevation & Depth

Flat. There are no drop shadows. Depth comes from rule weight and from the lighter paper surface: the heavier the border, the more important the box. The ratings card has the heaviest border (6px) on the page.

### Named Rules
**The Rules Not Shadows Rule.** To separate or raise something, use an ink rule (2px thin, 3px standard, 6px for the ratings card only), never a shadow. The one exception is a 2px ring in the ground colour around timeline marks, which cuts overlapping marks apart; it is a gap, not a shadow.

## Shapes

Every corner is square (`rounded.none`). Borders are solid ink, except the empty drop frame, which is dashed until a video is loaded. Legend dots are squares too.

## Components

### Buttons
- **Main button ("Check a reel"):** solid blue with white 700 text, 10px 22px padding, 2px border in the same blue, square. Hover goes to pressed blue. While checking, it turns muted grey with a progress cursor and counts the seconds.
- **Focus:** every focusable thing gets a 3px blue outline with a 2px gap (3px on the main button).

### Direct/Text switch
- A segmented box with a 2px ink border and a 2px rule between options, 600 text, 8px 16px padding. The selected option is filled ink with ground-coloured text; hovering an unselected one tints it a little darker than the ground.

### Ratings card (signature)
- **Frame:** 6px ink border on paper, square.
- **Top bar:** display title on the left, small muted meta on the right, 3px rule underneath.
- **Sentence:** the descriptor sentence, 3px rule underneath.
- **Cells:** four columns split by 2px rules (2 by 2 on phones). Each cell: label, big numeral, then the level word (None, Mild, Clear, Heavy) in 15px.
- **States:** *example* (numbers and sentence in muted ink), *waiting* (pale placeholder dashes), *landed* (high scores in blue).
- **Motion:** when a result lands, the sentence and each cell draw in from the top with a clip-path wipe (0.5s, `cubic-bezier(0.16, 1, 0.3, 1)`), cells 80ms apart.

### Reel frame
- 9:16, 3px ink border, paper fill, dashed while empty. Hover or drag-over tints it pale blue. With a video it turns black and the border goes solid. A 6px loading meter with a sliding blue bar sits under it while checking.

### Status box
- 2px ink border on paper, 600 text, 12px 16px padding. On error the border and text turn error red. Hidden when empty.

### Timeline
- A legend of square colour dots, then one row per category: a 150px label column and a lane, rows split by 2px rules. Marks are 18px tall bars in the channel colour; overlapping marks stack into extra tracks. A 3px ink playhead follows the video. Hover or focus darkens a mark and shows an ink tooltip (white 14px text, max 280px). Below the rows, an evidence list: each line is a full-width button with a blue tabular timestamp, the evidence text and a muted "channel · category" line; clicking it jumps the video there.

### Reduced motion
- With `prefers-reduced-motion: reduce`, the card shows without the draw-in, and the loading meter is a still full bar.

## Feed receipt (extension/wrapped.html)

The one surface where colour fills the page, agreed with the team for a Wrapped-style feel. Same material otherwise: Archivo (self-hosted in `extension/fonts/`), square corners, no shadows or glows.

- **Fields:** each part of the receipt has a full-page colour: ink, brand blue, or the colour of the category it is about (selective edits on a darker green `#0b7358` so white text passes contrast). Two parts in a row never share a colour. Text on fields is white.
- **The receipt:** a paper strip (`paper`) with a torn top edge, rising out of a black printer slot at the bottom of its column. Each part prints by growing in small steps (`steps()`), like a thermal printer. Parts are split by a 2px dashed ink rule. Numbers are tabular.
- **Distributions, not maximums:** split bars (1.5px ink border and dividers) show every reel at once: per category, None to Heavy as the category colour mixed toward paper at 0, 30, 65 and 100%; the feed mix in full category colours with clean as paper. Column charts stand on a 2px ink baseline: blue marks the column the field talks about, grey `#b9b5ab` what lies outside the middle half, dashed outline a block with too few reels, and a dashed blue line the overall average.
- **Field words:** condensed 900 capitals up to 96px on the left (top on phones), with one normal-width sentence under them; they wipe in when a part prints.
- **Story bars** across the top, one per part. After the last part the receipt tears off (torn bottom edge, lifts and tilts) and the actions appear.
- **Motion:** each new colour floods up from the bottom (down from the top when going back); field words rise one by one out of clipped lines; numbers count up as their line prints; split bars wipe in from the left; columns grow up one after another; the barcode draws left to right; the feed type spins through the others before it stamps down; the slot shakes while printing; the tear springs and throws square confetti in the category colours. Print button nudges after 4 s idle. All of it is off with reduced motion.
- **Share card:** 1080x1920, the feed type's colour field, the receipt drawn on it.

## Do's and Don'ts

### Do:
- **Do** split areas with ink rules: 2px for inside things, 3px for main areas, 6px only around the ratings card.
- **Do** keep every corner square (0px).
- **Do** use condensed (70%) Archivo 900 capitals for titles and numerals, and normal-width Archivo 17px for reading text.
- **Do** colour a score blue only when it is 2 or more.
- **Do** keep `#004aad` and `#f4f2ec`; they are the team's colours.
- **Do** give every animation a reduced-motion fallback.

### Don't:
- **Don't** add drop shadows, glows or rounded corners.
- **Don't** use the channel colours outside the timeline and its legend.
- **Don't** set long text in the condensed width.
- **Don't** use blue as decoration or red for anything but errors.
