// Your feed, wrapped: every reel the extension checked (content.js saves them as "history"), printed as a
// receipt one part at a time. Tap, the arrow keys or Space print the next part; tapping the left side goes back.
// wrapped.html?example prints made-up reels, clearly labelled, for demos before anything is checked.

const NAMES = { selective_edits: "Selective edits", loaded_words: "Loaded words",
                emotional_cues: "Emotional cues", exaggeration: "Exaggeration" };
const IDS = Object.keys(NAMES);
// Squares on the paper use the overlay's colours. The fields behind are the same, with a darker green so
// white text stays readable on it.
const COLORS = { selective_edits: "#0f8a6a", loaded_words: "#7c3aed", emotional_cues: "#c2410c", exaggeration: "#004aad" };
const FIELDS = { ...COLORS, selective_edits: "#0b7358", ink: "#141414", blue: "#004aad" };
const TRICKS = {
  selective_edits: "Cutting out context: clips that start mid-sentence or jump past words.",
  loaded_words: "Charged words: labels and absolutes instead of evidence.",
  emotional_cues: "Production that pushes feelings: dramatic music, zooms, sound effects.",
  exaggeration: "Blowing things up, or shrinking them down.",
};
// Feed types come from the averages only: the top category, or none at all, or most of them at once.
const TYPES = {
  clean: ["The Clean Feed", "Most of your reels just showed things. That's rare."],
  combo: ["The Full Combo", "Your feed uses nearly every trick, often in the same reel."],
  selective_edits: ["The Jump Cut Junkie", "Your reels love cutting people off mid-sentence."],
  loaded_words: ["The Hot Take Collector", "Your feed talks in labels and absolutes."],
  emotional_cues: ["The Hype Magnet", "Dramatic music and zooms do the talking."],
  exaggeration: ["The Everything Is Huge Club", "Nothing in your feed is ever just normal."],
};
const LEVELS = ["None", "Mild", "Clear", "Heavy"];
const SITE = "o-taco.github.io/reelcheck";

const $ = (id) => document.getElementById(id);
const still = matchMedia("(prefers-reduced-motion: reduce)").matches;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
function line(left, right, className = "line") {
  const row = el("div", className);
  const wrap = (x) => (typeof x === "string" ? el("span", "", x) : x);
  row.append(wrap(left), wrap(right));
  return row;
}
// A number that counts up from 0 when its line prints.
function num(value, { d = 0, pre = "", suf = "" } = {}) {
  const span = el("span", "count", `${pre}${value.toFixed(d)}${suf}`);
  Object.assign(span.dataset, { to: value, d, pre, suf });
  return span;
}
function squares(level, color) {
  const box = el("span", "sq");
  box.style.setProperty("--c", color);
  for (let n = 1; n <= 3; n++) box.append(el("b", n <= level ? "on" : ""));
  return box;
}
const day = (t) => new Date(t).toLocaleDateString("en", { month: "short", day: "numeric" });
const total = (r) => IDS.reduce((sum, id) => sum + (r.scores[id] || 0), 0);
const short = (text, max = 46) => (text.length > max ? `${text.slice(0, max - 1).trim()}…` : text);

// ---------- the numbers ----------

function summarize(history) {
  const n = history.length;
  const average = Object.fromEntries(IDS.map((id) => [id, history.reduce((s, r) => s + (r.scores[id] || 0), 0) / n]));
  const usedPct = Object.fromEntries(IDS.map((id) => [id, Math.round((100 * history.filter((r) => r.scores[id] >= 2).length) / n)]));
  const share = Math.round((100 * history.filter((r) => IDS.some((id) => r.scores[id] >= 2)).length) / n);
  const top = IDS.reduce((a, b) => (average[b] > average[a] ? b : a));
  const kind = average[top] < 0.75 ? "clean" : IDS.filter((id) => average[id] >= 1.5).length >= 3 ? "combo" : top;

  const counts = {};
  for (const r of history) {
    for (const e of r.evidence.filter((e) => e.category === top)) {
      // A quote in double or curly quotes, or in single quotes that aren't an apostrophe, else the whole line.
      const found = e.evidence.match(/["“]([^"”]{2,40})["”]/) || e.evidence.match(/(?:^|\s)'([^']{2,40})'(?:\s|[.,!?]|$)/);
      const text = short((found ? found[1] : e.evidence).trim().toLowerCase());
      counts[text] = (counts[text] || 0) + 1;
    }
  }
  const quotes = Object.entries(counts).sort((a, b) => b[1] - a[1]).slice(0, 5);

  const worst = history.reduce((a, b) => (total(b) > total(a) ? b : a));
  const worstTop = IDS.reduce((a, b) => (worst.scores[b] > worst.scores[a] ? b : a));

  const byHour = {};
  for (const r of history) (byHour[new Date(r.at).getHours()] ??= []).push(total(r));
  const hours = Object.entries(byHour).filter(([, list]) => list.length >= 3)
    .map(([h, list]) => [Number(h), list.reduce((a, b) => a + b, 0) / list.length]);
  const hour = hours.length ? hours.reduce((a, b) => (b[1] > a[1] ? b : a)) : null;

  const byDay = {};
  for (const r of history) {
    const name = new Date(r.at).toLocaleDateString("en", { weekday: "long" });
    byDay[name] = (byDay[name] || 0) + 1;
  }
  const busiest = Object.entries(byDay).sort((a, b) => b[1] - a[1])[0];

  const sites = {};
  for (const r of history) sites[r.site] = (sites[r.site] || 0) + 1;
  const seconds = history.reduce((s, r) => s + (r.duration || 0), 0);
  const perReel = history.reduce((s, r) => s + total(r), 0) / n;

  return { n, average, usedPct, share, top, kind, quotes, worst, worstTop, hour, busiest, seconds, perReel,
           sites: Object.entries(sites).sort((a, b) => b[1] - a[1]),
           from: day(history[0].at), to: day(history.at(-1).at) };
}

function watched(seconds) {
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  return `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}
const clock = (h) => new Date(2000, 0, 1, h).toLocaleTimeString("en", { hour: "numeric" });

// ---------- the receipt's parts ----------

function parts(s, example) {
  const type = TYPES[s.kind];
  const list = [];

  const head = el("div");
  head.append(el("p", "logo", "ReelCheck"), el("h2", "center", "Feed receipt"),
              el("div", "center muted", `${s.from} to ${s.to}`));
  if (example) {
    const stamp = el("div", "center");
    stamp.append(el("span", "stamp", "Example data, not your feed"));
    head.append(stamp);
  }
  const facts = el("div");
  facts.style.marginTop = "12px";
  facts.append(line("Reels checked", num(s.n)));
  if (s.seconds) facts.append(line("Time watched", watched(s.seconds)));
  facts.append(line("Sites", String(s.sites.length)));
  head.append(facts);
  list.push({ field: "ink", big: "Your feed, wrapped",
              small: `${s.n} ${example ? "example " : ""}reels, ${s.from} to ${s.to}. Tap to print the rest.`, node: head });

  const found = el("div");
  found.append(el("h2", "", "Persuasion found"));
  for (const id of IDS) {
    const name = el("span");
    name.append(squares(Math.round(s.average[id]), COLORS[id]), NAMES[id]);
    found.append(line(name, num(s.usedPct[id], { suf: "%" })));
  }
  found.append(line("At least one, clearly", num(s.share, { suf: "%" }), "line sum"),
               el("div", "muted", "Squares: the average level, out of 3. Percent: reels that used it clearly."));
  list.push({ field: "blue", big: `${s.share}% of your feed pushed a trick`,
              small: "A 2 or 3 out of 3 in at least one category.", node: found });

  const who = el("div");
  who.append(el("h2", "", "Your feed type"), el("p", "big", type[0]),
             line(`Top: ${NAMES[s.top]}`, num(s.average[s.top], { d: 1, suf: " of 3" })));
  // The type spins through the others before it lands, on the receipt and then on the field.
  list.push({ field: s.kind === "clean" ? "ink" : s.top, big: "You're", reveal: type[0], small: type[1], node: who });

  const trick = el("div");
  trick.append(el("h2", "", `Top trick: ${NAMES[s.top]}`));
  if (s.quotes.length) for (const [text, times] of s.quotes) trick.append(line(el("span", "quote", `“${text}”`), num(times, { pre: "x" })));
  else trick.append(el("div", "muted", "No quotes saved yet."));
  list.push({ field: s.top, big: NAMES[s.top], small: TRICKS[s.top], node: trick });

  const worst = el("div");
  const score = el("p", "big");
  score.append(num(total(s.worst)), " / 12");
  worst.append(el("h2", "", "Priciest item"), score);
  for (const id of IDS) {
    const name = el("span");
    name.append(squares(s.worst.scores[id], COLORS[id]), NAMES[id]);
    worst.append(line(name, LEVELS[s.worst.scores[id]] || "None"));
  }
  if (s.worst.summary) {
    const said = el("div", "muted", s.worst.summary);
    said.style.marginTop = "6px";
    worst.append(said);
  }
  list.push({ field: s.worstTop, big: `${total(s.worst)} of 12 points in one reel`,
              small: `On ${s.worst.site}, ${day(s.worst.at)}.`, node: worst });

  const when = el("div");
  when.append(el("h2", "", "When and where"));
  if (s.hour) when.append(line("Most persuaded hour", clock(s.hour[0])));
  if (s.busiest) when.append(line("Busiest day", s.busiest[0]));
  for (const [site, count] of s.sites) when.append(line(site, `${count} reels`));
  list.push({ field: "selective_edits",
              big: s.hour ? `Hardest around ${clock(s.hour[0])}` : `Mostly on ${s.sites[0][0]}`,
              small: s.hour ? "Reels you saw then scored highest, on average." : "Where your checked reels came from.",
              node: when });

  const end = el("div");
  end.append(el("h2", "", "Total"),
             line("Average per reel", num(s.perReel, { d: 1, suf: " / 12" })),
             line("Feed rating", LEVELS[Math.min(3, Math.round(s.perReel / 4))], "line sum"),
             barcode(`${s.n}-${s.perReel.toFixed(2)}-${s.top}`),
             el("p", "logo thanks", "Thank you for scrolling"), el("div", "center muted", SITE));
  list.push({ field: "ink", big: "Thanks for scrolling", small: "Tear it off and share it.", node: end });

  // Two parts in a row on the same colour would hide the change, so the second one goes ink (or blue).
  for (let i = 1; i < list.length; i++) {
    if (list[i].field === list[i - 1].field) list[i].field = list[i - 1].field === "ink" ? "blue" : "ink";
  }
  return list;
}

// Bars worked out from the totals, so the same feed always gets the same code.
function barcode(text) {
  let seed = [...text].reduce((h, ch) => (h * 31 + ch.charCodeAt(0)) >>> 0, 7);
  const next = () => (seed = (seed * 1103515245 + 12345) >>> 0) / 2 ** 32;
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "code");
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("aria-hidden", "true");
  let x = 0;
  while (x < 200) {
    const w = 1 + Math.floor(next() * 3);
    const bar = document.createElementNS("http://www.w3.org/2000/svg", "rect");
    Object.entries({ x, y: 0, width: w, height: 40, fill: "#141414" }).forEach(([k, v]) => bar.setAttribute(k, v));
    svg.append(bar);
    x += w + 1 + Math.floor(next() * 3);
  }
  svg.setAttribute("viewBox", `0 0 ${x} 40`);
  return svg;
}

// ---------- printing ----------
// One motion language: the printer feeds in steps, the colour floods up out of the slot, words rise into place,
// numbers count up as their line comes out, and the end tears off with a burst of category squares.

let list = [];
let at = -1;
let running = null;
let idle = 0;
const OUT = "cubic-bezier(0.16, 1, 0.3, 1)";
const SPRING = "cubic-bezier(0.34, 1.56, 0.64, 1)";

// The new colour rises from the bottom going forward, and drops from the top going back.
function flood(color, down) {
  document.querySelectorAll(".flood").forEach((old) => old.remove());
  if (still) return document.body.style.setProperty("--field", color);
  const layer = el("div", "flood");
  layer.style.background = color;
  document.body.prepend(layer);
  const from = down ? "inset(0 0 100% 0)" : "inset(100% 0 0 0)";
  layer.animate([{ clipPath: from }, { clipPath: "inset(0 0 0 0)" }], { duration: 620, easing: OUT })
    .onfinish = () => { document.body.style.setProperty("--field", color); layer.remove(); };
}

// Each word rises out of its own line, a little after the one before; whole numbers count up.
function words(target, text, start = 0) {
  const parts = text.split(" ").map((word) => {
    const box = el("span", "w");
    const inner = el("span", "", word);
    box.append(inner);
    return { box, inner, word };
  });
  for (const { box } of parts) target.append(...(target.childNodes.length ? [" ", box] : [box]));
  if (still) return parts.length;
  parts.forEach(({ inner, word }, i) => {
    inner.animate([{ transform: "translateY(110%) rotate(4deg)" }, { transform: "none" }],
                  { duration: 700, delay: start + i * 60, easing: OUT, fill: "backwards" });
    const match = word.match(/^(\d+)(%?)$/);
    if (match) countUp(inner, Number(match[1]), { suf: match[2], delay: start + i * 60, time: 900 });
  });
  return parts.length;
}

function setField(part, down) {
  flood(FIELDS[part.field], down);
  const big = $("say-big");
  big.replaceChildren();
  const count = words(big, part.big);
  const small = $("say-small");
  small.textContent = part.small;
  if (!still) small.animate([{ opacity: 0, transform: "translateY(10px)" }, { opacity: 1, transform: "none" }],
                            { duration: 500, delay: 200 + count * 60, easing: OUT, fill: "backwards" });
  if (part.reveal) {
    if (still) return words(big, part.reveal);
    setTimeout(() => { if (list[at] === part) words(big, part.reveal); }, 1250);
  }
}

function countUp(node, to, { d = 0, pre = "", suf = "", delay = 0, time = 700 } = {}) {
  const begin = performance.now() + delay;
  node.textContent = `${pre}${(0).toFixed(d)}${suf}`;
  const tick = (now) => {
    const t = Math.min(1, Math.max(0, (now - begin) / time));
    node.textContent = `${pre}${(to * (1 - (1 - t) ** 3)).toFixed(d)}${suf}`;
    if (t < 1 && node.isConnected) requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
}

// Cycles through the feed types like a slot machine, then stamps the real one down.
function spin(node, final, delay) {
  const names = Object.values(TYPES).map((type) => type[0]).filter((name) => name !== final);
  let i = 0;
  setTimeout(() => {
    const timer = setInterval(() => {
      if (++i > 12 || !node.isConnected) {
        clearInterval(timer);
        node.textContent = final;
        node.animate([{ transform: "scale(1.18) rotate(-2deg)" }, { transform: "none" }], { duration: 420, easing: SPRING });
        return;
      }
      node.textContent = names[i % names.length];
    }, 70);
  }, delay);
}

// Everything in a part that moves, timed to when its line comes out of the printer.
function liven(part, height, time) {
  const top = part.getBoundingClientRect().top;
  const when = (node) => ((node.getBoundingClientRect().top - top) / height) * time;
  part.querySelectorAll(".count").forEach((node) => {
    const { to, d, pre, suf } = node.dataset;
    countUp(node, Number(to), { d: Number(d), pre, suf, delay: when(node), time: 750 });
  });
  part.querySelectorAll(".sq").forEach((box) => {
    [...box.querySelectorAll("b.on")].forEach((square, j) => {
      square.animate([{ backgroundColor: "transparent", transform: "scale(0.3)" }, { transform: "scale(1.3)", offset: 0.6 }, {}],
                     { duration: 320, delay: when(box) + 150 + j * 110, easing: OUT, fill: "backwards" });
    });
  });
  part.querySelectorAll(".code rect").forEach((bar, i) => {
    bar.animate([{ transform: "scaleY(0)" }, { transform: "none" }],
                { duration: 260, delay: when(bar.ownerSVGElement) + i * 7, easing: OUT, fill: "backwards" });
  });
  const big = part.querySelector(".big");
  if (list[at].reveal && big) spin(big, list[at].reveal, when(big) + 120);
  $("slot").animate([{ transform: "none" }, { transform: "translateY(1px)" }, { transform: "none" }],
                    { duration: 80, iterations: Math.round(time / 80) });
}

function bars() {
  $("bars").replaceChildren(...list.map((_, i) => {
    const bar = el("span", i <= at ? "full" : "");
    bar.append(el("i"));
    return bar;
  }));
}

function follow(until) {
  const roll = $("roll");
  const step = () => {
    roll.scrollTop = roll.scrollHeight;
    if (performance.now() < until) requestAnimationFrame(step);
  };
  step();
}

function print() {
  if (running) running.finish();
  if (at >= list.length - 1) return;
  at++;
  awake();
  const part = list[at];
  const box = el("section", "part");
  box.append(part.node);
  $("paper").append(box);
  setField(part);
  bars();
  const height = part.node.offsetHeight;
  const time = still ? 0 : Math.min(1400, Math.max(500, height * 3.4));
  if (time) {
    // A thermal printer feeds in small jumps, so the paper rises in steps rather than gliding.
    running = box.animate([{ height: "0px" }, { height: `${height}px` }],
                          { duration: time, easing: `steps(${Math.max(6, Math.round(height / 10))}, end)` });
    $("bars").children[at].firstChild.animate([{ transform: "scaleX(0)" }, { transform: "scaleX(1)" }], { duration: time });
    running.onfinish = () => (running = null);
    liven(part.node, height, time);
    follow(performance.now() + time + 50);
  } else {
    $("roll").scrollTop = $("roll").scrollHeight;
  }
  $("back").disabled = at <= 0;
  $("next-text").textContent = "Print next";
  if (at === list.length - 1) setTimeout(tear, time + (part.reveal ? 1200 : 300));
}

function tear() {
  if (at !== list.length - 1) return;
  $("till").classList.add("torn");
  $("steps").hidden = true;
  $("done").hidden = false;
  $("roll").scrollTop = $("roll").scrollHeight;
  if (still) return;
  [...$("done").children].forEach((button, i) => button.animate(
    [{ opacity: 0, transform: "translateY(14px)" }, { opacity: 1, transform: "none" }],
    { duration: 500, delay: 250 + i * 80, easing: OUT, fill: "backwards" }));
  burst();
}

// Paper squares in the four category colours, thrown up from the slot as the receipt comes off.
function burst() {
  const slot = $("slot").getBoundingClientRect();
  const colors = [...Object.values(COLORS), "#fffdf8"];
  for (let i = 0; i < 42; i++) {
    const bit = el("i", "bit");
    const size = 7 + Math.random() * 7;
    Object.assign(bit.style, { width: `${size}px`, height: `${size}px`, background: colors[i % colors.length],
                               left: `${slot.left + Math.random() * slot.width}px`, top: `${slot.top}px` });
    document.body.append(bit);
    const dx = (Math.random() - 0.5) * 360;
    const up = 160 + Math.random() * 320;
    const turn = (Math.random() - 0.5) * 720;
    bit.animate([
      { transform: "translate(0, 0) rotate(0)" },
      { transform: `translate(${dx * 0.6}px, ${-up}px) rotate(${turn / 2}deg)`, offset: 0.4, easing: "ease-in" },
      { transform: `translate(${dx}px, ${-up + 420}px) rotate(${turn}deg)`, opacity: 0 },
    ], { duration: 1500 + Math.random() * 600, delay: Math.random() * 120, easing: "cubic-bezier(0.2, 0.7, 0.4, 1)" })
      .onfinish = () => bit.remove();
  }
}

function back() {
  if (running) running.finish();
  if (at <= 0) return;
  awake();
  $("till").classList.remove("torn");
  $("steps").hidden = false;
  $("done").hidden = true;
  const last = $("paper").lastElementChild;
  at--;
  setField(list[at], true);
  bars();
  $("back").disabled = at <= 0;
  // The part feeds back into the printer.
  if (still) last.remove();
  else last.animate([{ height: `${last.offsetHeight}px` }, { height: "0px" }], { duration: 260, easing: "steps(6, end)" })
    .onfinish = () => last.remove();
  follow(performance.now() + 300);
}

function restart() {
  $("till").classList.remove("torn");
  $("paper").replaceChildren();
  $("steps").hidden = false;
  $("done").hidden = true;
  at = -1;
  print();
}

// After a few quiet seconds the print button nudges, so a judge knows to tap.
function awake() {
  $("next").classList.remove("nudge");
  clearTimeout(idle);
  if (!still) idle = setTimeout(() => !$("steps").hidden && $("next").classList.add("nudge"), 4000);
}

function controls() {
  $("next").addEventListener("click", print);
  $("back").addEventListener("click", back);
  $("again").addEventListener("click", restart);
  // Tapping anywhere prints the next part, the left third goes back, like a story.
  $("stage").addEventListener("click", (event) => {
    if (event.target.closest("button") || getSelection().toString()) return;
    if (event.clientX < innerWidth * 0.3) back(); else print();
  });
  addEventListener("keydown", (event) => {
    if (event.target.closest?.("button") && (event.key === " " || event.key === "Enter")) return;
    if (["ArrowRight", " ", "Enter"].includes(event.key)) { event.preventDefault(); print(); }
    if (event.key === "ArrowLeft") { event.preventDefault(); back(); }
  });
}

// ---------- start ----------

function empty() {
  document.body.style.setProperty("--field", FIELDS.ink);
  $("say-big").textContent = "Nothing printed yet";
  $("say-small").textContent = "Turn on Auto in the ReelCheck panel and scroll some reels. Each checked reel lands on this receipt.";
  const head = el("div");
  head.append(el("p", "logo", "ReelCheck"), el("h2", "center", "Feed receipt"), el("div", "center muted", "No items yet"));
  const box = el("section", "part");
  box.append(head);
  $("paper").append(box);
  $("steps").hidden = true;
  $("done").hidden = false;
  $("card").textContent = "See an example receipt";
  $("card").onclick = () => (location.search = "?example");
  $("again").hidden = true;
  $("clear").hidden = true;
}

async function start() {
  const example = new URLSearchParams(location.search).has("example");
  const history = example ? madeUp() : (await chrome.storage.local.get("history")).history || [];
  if (!history.length) return empty();
  const s = summarize(history);
  list = parts(s, example);
  controls();
  $("card").addEventListener("click", () => shareCard(s, list[2].field, example));
  $("clear").hidden = example;
  $("clear").addEventListener("click", async () => {
    if (!confirm("Delete every saved result? This can't be undone.")) return;
    await chrome.storage.local.remove("history");
    location.reload();
  });
  setTimeout(print, still ? 0 : 350);
}

// Made-up reels for ?example: a fixed seed, so the demo always prints the same receipt.
function madeUp() {
  let seed = 42;
  const rand = () => (seed = (seed * 1103515245 + 12345) >>> 0) / 2 ** 32;
  const pick = (items) => items[Math.floor(rand() * items.length)];
  const words = ["shocking", "they don't want you to know", "destroyed", "the worst ever", "everyone is", "100% proof", "insane"];
  const sites = ["instagram.com", "instagram.com", "tiktok.com", "youtube.com"];
  const start = Date.now() - 21 * 864e5;
  return Array.from({ length: 164 }, (_, i) => {
    const at = start + i * (21 * 864e5 / 164) + rand() * 36e5;
    const late = new Date(at).getHours() >= 21 ? 1 : 0;
    const level = (bias) => Math.min(3, Math.floor(rand() * 2.4 + bias + late * rand()));
    const scores = { selective_edits: level(0.2), loaded_words: level(0.9), emotional_cues: level(0.6), exaggeration: level(0.4) };
    const evidence = scores.loaded_words ? [{ category: "loaded_words", channel: "transcript", evidence: `Says "${pick(words)}"` }] : [];
    return { at, site: pick(sites), scores, duration: 12 + Math.floor(rand() * 50), evidence,
             summary: "Example: a reel that stacks charged words over dramatic music to make a small story feel huge." };
  });
}

// ---------- the share card: a 1080x1920 story picture of the receipt ----------

async function shareCard(s, field, example) {
  await Promise.all(["900 100px Archivo", "700 40px Archivo", "400 40px Archivo"].map((f) => document.fonts.load(f)));
  const canvas = Object.assign(document.createElement("canvas"), { width: 1080, height: 1920 });
  const c = canvas.getContext("2d");
  const font = (weight, size, narrow) => {
    c.font = `${weight} ${size}px Archivo, "Arial Narrow", Arial, sans-serif`;
    c.fontStretch = narrow ? "condensed" : "normal";
  };
  const fit = (text, x, y, max) => { // shrinks a condensed line until it fits
    let size = 112;
    do { font(900, size, true); size -= 4; } while (c.measureText(text).width > max && size > 40);
    c.fillText(text, x, y);
  };

  c.fillStyle = FIELDS[field];
  c.fillRect(0, 0, 1080, 1920);
  c.fillStyle = "#fff";
  font(900, 150, true);
  c.fillText("MY FEED,", 90, 230);
  c.fillText("WRAPPED", 90, 370);

  const left = 130, right = 950, top = 470, bottom = 1660, tooth = 24;
  c.fillStyle = "#fffdf8";
  c.beginPath();
  c.moveTo(left, top);
  for (let x = left; x < right; x += tooth) { c.lineTo(x + tooth / 2, top - 12); c.lineTo(x + tooth, top); }
  c.lineTo(right, bottom);
  for (let x = right; x > left; x -= tooth) { c.lineTo(x - tooth / 2, bottom + 12); c.lineTo(x - tooth, bottom); }
  c.closePath();
  c.fill();

  const inLeft = 190, inRight = 890, mid = 540;
  const row = (y, a, b, weight = 400) => {
    font(weight, 38);
    c.fillStyle = "#141414";
    c.textAlign = "left"; c.fillText(a, inLeft, y);
    c.textAlign = "right"; c.fillText(b, inRight, y);
    c.textAlign = "left";
  };
  const dashes = (y) => {
    c.strokeStyle = "#141414"; c.lineWidth = 4; c.setLineDash([14, 10]);
    c.beginPath(); c.moveTo(inLeft, y); c.lineTo(inRight, y); c.stroke(); c.setLineDash([]);
  };

  c.textAlign = "center";
  c.fillStyle = "#004aad";
  font(900, 96, true);
  c.fillText("REELCHECK", mid, 590);
  c.fillStyle = "#141414";
  font(900, 44, true);
  c.fillText("FEED RECEIPT", mid, 645);
  font(400, 32);
  c.fillStyle = "#57534b";
  c.fillText(`${s.n} reels, ${s.from} to ${s.to}`, mid, 692);
  c.textAlign = "left";
  dashes(740);

  IDS.forEach((id, i) => {
    const y = 812 + i * 64;
    const level = Math.round(s.average[id]);
    for (let n = 0; n < 3; n++) {
      c.fillStyle = n < level ? COLORS[id] : "#fffdf8";
      c.fillRect(inLeft + n * 30, y - 26, 22, 22);
      c.strokeStyle = "#141414"; c.lineWidth = 3;
      c.strokeRect(inLeft + n * 30, y - 26, 22, 22);
    }
    font(400, 38);
    c.fillStyle = "#141414";
    c.fillText(NAMES[id], inLeft + 108, y);
    c.textAlign = "right"; c.fillText(`${s.usedPct[id]}%`, inRight, y); c.textAlign = "left";
  });
  row(1080, "At least one, clearly", `${s.share}%`, 700);
  dashes(1130);

  font(900, 40, true);
  c.fillStyle = "#141414";
  c.fillText("MY FEED TYPE", inLeft, 1198);
  fit(TYPES[s.kind][0].toUpperCase(), inLeft, 1300, inRight - inLeft);
  dashes(1350);
  row(1418, "Average per reel", `${s.perReel.toFixed(1)} / 12`, 700);

  let seed = s.n;
  for (let x = inLeft; x < inRight - 6;) {
    seed = (seed * 1103515245 + 12345) >>> 0;
    const w = 3 + (seed % 3) * 3;
    c.fillRect(x, 1458, w, 90);
    x += w + 4 + ((seed >> 4) % 3) * 3;
  }
  c.textAlign = "center";
  font(900, 46, true);
  c.fillText("THANK YOU FOR SCROLLING", mid, 1615);

  c.fillStyle = "#fff";
  if (example) { font(700, 34); c.fillText("EXAMPLE DATA, NOT A REAL FEED", mid, 1770); }
  font(400, 34);
  c.fillText(`Checked with ReelCheck: ${SITE}`, mid, 1840);

  const link = Object.assign(document.createElement("a"), { download: "feed-wrapped.png", href: canvas.toDataURL("image/png") });
  link.click();
}

start();
