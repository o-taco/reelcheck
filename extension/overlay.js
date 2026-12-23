// Draws a reel's result on top of the video while it plays:
//   - four chips with the scores, in the top corner
//   - when a flagged moment plays: a note about it beside the video (inside it if there's no room), with a
//     line pointing in, and the video's edge glows in that technique's colour. Emotional cues in the sound
//     light up the whole video: you hear them everywhere, not in one spot.
//   - a timeline along the bottom with every flagged stretch and the playhead
// It never blocks clicks: the site works as usual underneath. auto.js says what to draw (drawOverlay).

const COLORS = { selective_edits: "#0f8a6a", loaded_words: "#7c3aed", emotional_cues: "#c2410c", exaggeration: "#004aad" };
const SHORT = { selective_edits: "Edits", loaded_words: "Words", emotional_cues: "Emotion", exaggeration: "Exaggeration" };
const NAMES = { selective_edits: "Selective edits", loaded_words: "Loaded words", emotional_cues: "Emotional cues",
                exaggeration: "Exaggeration" };
const HOW = { transcript: "Said", audio: "Heard", visual: "Seen" };
const LINGER = 2.5;  // a note stays at least this long, so it can be read
const SIDE = 280;    // width of the notes beside the video
// Where the line points in the video: captions and speech sit low, pictures in the middle.
const AIM = { transcript: 0.78, visual: 0.5, audio: 0.5 };

const layer = document.createElement("div");
layer.style.cssText = "all: initial; position: fixed; z-index: 2147483646; pointer-events: none; left: 0; top: 0;";
const shade = layer.attachShadow({ mode: "closed" });
shade.innerHTML = `
  <link rel="stylesheet" href="${chrome.runtime.getURL("overlay.css")}">
  <div class="frame" hidden>
    <div class="chips"></div>
    <div class="badge"></div>
    <div class="track"><div class="marks"></div><b class="playhead"></b></div>
  </div>
  <div class="notes"></div>
  <svg class="lines"></svg>`;
document.documentElement.append(layer);
const part = (selector) => shade.querySelector(selector);

let drawing = { video: null, data: null, checking: false };
let lastNotes = "", lastData = null;

function drawOverlay(video, data, checking) {
  drawing = { video, data, checking };
}

function hideOverlay() {
  drawing = { video: null, data: null, checking: false };
}

requestAnimationFrame(function frame() {
  requestAnimationFrame(frame);
  const { video, data, checking } = drawing;
  const box = video?.getBoundingClientRect();
  const frameBox = part(".frame");
  if (!video || !box.width || box.bottom < 0 || box.top > innerHeight || (!data && !checking)) {
    frameBox.hidden = true;
    part(".notes").hidden = true;
    part(".lines").replaceChildren();  // an SVG ignores hidden, so take its lines away
    return;
  }
  frameBox.hidden = false;
  Object.assign(frameBox.style, { left: `${box.left}px`, top: `${box.top}px`, width: `${box.width}px`, height: `${box.height}px` });

  if (data !== lastData) {  // a new result: redraw the chips and the timeline
    lastData = data;
    lastNotes = "";
    part(".chips").replaceChildren(...(data ? Object.keys(SHORT) : []).map((id) => {
      const chip = make("span", `chip level-${data.scores[id]}`);
      chip.style.setProperty("--color", COLORS[id]);
      const dots = make("span", "dots");
      dots.append(...[1, 2, 3].map((n) => make("b", n <= data.scores[id] ? "on" : "")));
      chip.append(make("span", "", SHORT[id]), dots);
      return chip;
    }));
    const length = video.duration || data?.duration || 1;
    part(".marks").replaceChildren(...(data?.evidence || []).map((e) => {
      const mark = make("i");
      mark.style.left = `${(100 * e.start) / length}%`;
      mark.style.width = `${Math.max(1.5, (100 * (e.end - e.start)) / length)}%`;
      mark.style.background = COLORS[e.category];
      return mark;
    }));
  }
  part(".badge").textContent = !data ? "ReelCheck: checking…" : data.pending ? "ReelCheck: evidence coming…" : "";
  part(".playhead").style.left = `${(100 * video.currentTime) / (video.duration || 1)}%`;

  // The flagged moments playing right now.
  const t = video.currentTime;
  const now = (data?.evidence || []).filter((e) => t >= e.start - 0.2 && t <= Math.max(e.end, e.start + LINGER)).slice(-2)
    .sort((a, b) => (AIM[a.channel] ?? 0.5) - (AIM[b.channel] ?? 0.5));  // top note points highest: lines don't cross
  const notesKey = now.map((e) => `${e.category}${e.start}`).join();
  if (notesKey !== lastNotes) {
    lastNotes = notesKey;
    part(".notes").replaceChildren(...now.map((e) => {
      const note = make("div", "note");
      note.style.setProperty("--color", COLORS[e.category]);
      note.append(make("strong", "", HOW[e.channel] ? `${HOW[e.channel]}: ${NAMES[e.category]}` : NAMES[e.category]),
                  make("span", "", e.evidence));
      return note;
    }));
    const whole = now.find((e) => e.category === "emotional_cues" && e.channel === "audio");
    frameBox.classList.toggle("whole", Boolean(whole));
    frameBox.style.setProperty("--glow", whole ? COLORS.emotional_cues : now.length ? COLORS[now[0].category] : "transparent");
  }
  placeNotes(box, now);
});

// Beside the video when there's room on the left (where Instagram leaves empty space), else inside it.
function placeNotes(box, now) {
  const notes = part(".notes"), lines = part(".lines");
  notes.hidden = !now.length;
  if (!now.length) return lines.replaceChildren();  // an SVG ignores hidden, so take its lines away
  const beside = box.left >= SIDE + 40;
  const left = beside ? box.left - SIDE - 28 : box.left + 10;
  Object.assign(notes.style, { left: `${left}px`, top: `${box.top + box.height * 0.3}px`,
                               width: `${beside ? SIDE : box.width - 20}px` });
  notes.classList.toggle("inside", !beside);
  if (!beside) return lines.replaceChildren();
  // A leader line from each note to the part of the video it's about: across, down, across, like a callout
  // on a diagram, ending in a square in the technique's colour.
  lines.setAttribute("width", innerWidth);
  lines.setAttribute("height", innerHeight);
  const svg = (tag, attributes) => {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
    return node;
  };
  lines.replaceChildren(...[...notes.children].flatMap((note, i) => {
    const from = note.getBoundingClientRect();
    const e = now[i];
    const x1 = from.right, y1 = from.top + 12;  // level with the note's tab
    const x2 = box.left + box.width * 0.15, y2 = box.top + box.height * (AIM[e.channel] ?? 0.5);
    const bend = x1 + 10 + (now.length - 1 - i) * 8;  // the lower note bends first, so the lines never cross
    return [
      svg("path", { d: `M${x1},${y1} H${bend} V${y2} H${x2}`, stroke: "#fffdf8" }),
      svg("rect", { x: x2 - 5, y: y2 - 5, width: 10, height: 10, fill: COLORS[e.category] }),
    ];
  }));
}

function make(tag, className = "", text = "") {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}
