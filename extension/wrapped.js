// Your feed, wrapped: totals over every reel the extension checked (content.js saves them as "history").

const NAMES = { selective_edits: "Selective edits", loaded_words: "Loaded words",
                emotional_cues: "Emotional cues", exaggeration: "Exaggeration" };
const COLORS = { selective_edits: "#0f8a6a", loaded_words: "#7c3aed", emotional_cues: "#c2410c", exaggeration: "#004aad" };
const TRICKS = {
  selective_edits: "cutting out context: clips that start mid-sentence or jump past words",
  loaded_words: "charged words: labels and absolutes instead of evidence",
  emotional_cues: "production that pushes feelings: dramatic music, zooms, sound effects",
  exaggeration: "blowing things up (or shrinking them down)",
};
const $ = (id) => document.getElementById(id);

chrome.storage.local.get("history").then(({ history = [] }) => {
  if (!history.length) return ($("empty").hidden = false);
  $("stats").hidden = false;
  const ids = Object.keys(NAMES);
  const n = history.length;
  const day = (t) => new Date(t).toLocaleDateString("en", { month: "short", day: "numeric" });
  $("range").textContent = `${n} reels checked, ${day(history[0].at)} to ${day(history.at(-1).at)}`;

  const clear = history.filter((r) => ids.some((id) => r.scores[id] >= 2)).length;
  const share = Math.round((100 * clear) / n);
  $("share").textContent = `${share}%`;
  $("share-text").textContent = `of your reels clearly used at least one persuasion technique.`;

  const average = Object.fromEntries(ids.map((id) => [id, history.reduce((sum, r) => sum + r.scores[id], 0) / n]));
  $("bars").replaceChildren(...ids.map((id) => {
    const row = document.createElement("div");
    row.className = "row";
    const used = history.filter((r) => r.scores[id] >= 2).length;
    row.innerHTML = `<strong></strong><div class="bar"><i></i></div><span class="num"></span>`;
    row.querySelector("strong").textContent = NAMES[id];
    Object.assign(row.querySelector("i").style, { width: `${(100 * average[id]) / 3}%`, background: COLORS[id] });
    row.querySelector(".num").textContent = `${average[id].toFixed(1)} avg, ${Math.round((100 * used) / n)}%`;
    return row;
  }));

  const top = ids.reduce((a, b) => (average[b] > average[a] ? b : a));
  $("trick").textContent = `${NAMES[top]}: ${TRICKS[top]}.`;
  const counts = {};
  for (const r of history) {
    for (const e of r.evidence.filter((e) => e.category === top)) {
      const text = (e.evidence.match(/["“']([^"”']{2,40})["”']/) || [, e.evidence])[1].trim();
      counts[text] = (counts[text] || 0) + 1;
    }
  }
  $("quotes").replaceChildren(...Object.entries(counts).sort((a, b) => b[1] - a[1]).slice(0, 5).map(([text, times]) => {
    const item = document.createElement("li");
    item.textContent = times > 1 ? `${text} (${times} times)` : text;
    return item;
  }));

  const total = (r) => ids.reduce((sum, id) => sum + r.scores[id], 0);
  const worst = history.reduce((a, b) => (total(b) > total(a) ? b : a));
  $("worst").textContent = `${total(worst)} of 12 points, on ${worst.site}, ${day(worst.at)}. ${worst.summary}`;

  const sites = {};
  for (const r of history) sites[r.site] = (sites[r.site] || 0) + 1;
  $("sites").textContent = Object.entries(sites).map(([site, count]) => `${site}: ${count} reels`).join(", ");

  $("card").addEventListener("click", () => downloadCard({ n, share, average, top, ids }));
  $("clear").addEventListener("click", async () => {
    if (!confirm("Delete every saved result? This can't be undone.")) return;
    await chrome.storage.local.remove("history");
    location.reload();
  });
});

// A 1080x1920 picture to post as a story.
function downloadCard({ n, share, average, top, ids }) {
  const canvas = Object.assign(document.createElement("canvas"), { width: 1080, height: 1920 });
  const c = canvas.getContext("2d");
  c.fillStyle = "#f4f2ec";
  c.fillRect(0, 0, 1080, 1920);
  c.fillStyle = "#141414";
  c.font = "900 96px Archivo, 'Arial Narrow', Arial";
  c.fillText("My feed,", 80, 220);
  c.fillText("wrapped", 80, 320);
  c.font = "900 260px Archivo, 'Arial Narrow', Arial";
  c.fillText(`${share}%`, 80, 640);
  c.font = "44px Arial";
  c.fillText(`of ${n} reels clearly used a`, 80, 720);
  c.fillText("persuasion technique.", 80, 780);
  ids.forEach((id, i) => {
    const y = 940 + i * 150;
    c.fillStyle = "#141414";
    c.font = "bold 44px Arial";
    c.fillText(NAMES[id], 80, y);
    c.strokeStyle = "#141414";
    c.lineWidth = 6;
    c.strokeRect(80, y + 24, 920, 50);
    c.fillStyle = COLORS[id];
    c.fillRect(83, y + 27, (914 * average[id]) / 3, 44);
  });
  c.fillStyle = "#141414";
  c.font = "bold 44px Arial";
  c.fillText(`Top trick: ${NAMES[top]}`, 80, 1600);
  c.font = "36px Arial";
  c.fillStyle = "#57534b";
  c.fillText("Checked with ReelCheck: o-taco.github.io/reelcheck", 80, 1800);
  const link = Object.assign(document.createElement("a"), { download: "feed-wrapped.png", href: canvas.toDataURL("image/png") });
  link.click();
}
