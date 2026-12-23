// The ReelCheck button and panel on Instagram, TikTok and YouTube Shorts, and checking one reel by hand.
//
// The reel's real file comes from the page's own data (media.js). If it can't be found, the reel is
// recorded while it plays from the start (captureStream + MediaRecorder), with its sound, and that is sent.
// YouTube Shorts with Gemini skip both: the server takes the link, like the website.
// Auto-check (checking every reel, and the next ones ahead of time) is in auto.js; the overlay in overlay.js.

const MAX_SECONDS = 180;  // the server's limit
const LEVELS = ["None", "Mild", "Clear", "Heavy"];
const CATEGORIES = [
  ["selective_edits", "Selective edits"],
  ["loaded_words", "Loaded words"],
  ["emotional_cues", "Emotional cues"],
  ["exaggeration", "Exaggeration"],
];
const CHANNELS = { transcript: "Words", audio: "Sound", visual: "Visuals" };
const METHOD_NAMES = { quick: "Quick look", direct: "Gemini", local: "Local", zeroshot: "Zero-shot" };

// The panel lives in a shadow root, so the site's styles can't reach it and ours can't leak out.
const host = document.createElement("div");
host.style.cssText = "all: initial; position: fixed; z-index: 2147483647; right: 16px; bottom: 16px;";
const root = host.attachShadow({ mode: "closed" });
root.innerHTML = `
  <link rel="stylesheet" href="${chrome.runtime.getURL("panel.css")}">
  <button class="open" type="button">ReelCheck</button>
  <section class="panel" hidden>
    <header>
      <strong>ReelCheck</strong>
      <button class="close" type="button" aria-label="Close">×</button>
    </header>
    <div class="methods" role="radiogroup" aria-label="Method">
      <label><input type="radio" name="method" value="direct" checked> Gemini</label>
      <label><input type="radio" name="method" value="local" disabled> Local</label>
      <label><input type="radio" name="method" value="zeroshot" disabled> Zero-shot</label>
    </div>
    <label class="auto"><input type="checkbox" name="auto" disabled> Auto: check every reel, and the next ones ahead (Local or Zero-shot)</label>
    <label class="auto">Check ahead
      <select name="ahead"><option value="2">2 reels</option><option value="5">5 reels</option><option value="10">10 reels</option></select>
    </label>
    <label class="auto"><input type="checkbox" name="overlay" checked> Show notes and the timeline on the video</label>
    <button class="go" type="button">Check this reel</button>
    <button class="wrapped" type="button">Your feed, wrapped</button>
    <p class="status" role="status"></p>
    <div class="result" hidden>
      <p class="meta"></p>
      <ul class="scores"></ul>
      <p class="summary"></p>
      <ol class="evidence"></ol>
    </div>
    <details class="settings">
      <summary>Laptop settings</summary>
      <label>LOCAL_SECRET <input type="password" name="secret" autocomplete="off"></label>
      <p>Only on the laptop that runs local_server.py: the extension then talks to it directly, which is
      faster and doesn't count toward the daily limit. Leave empty to go through the website's server.</p>
      <p>Zero-shot (pretrained models, no LLM, first 30 s only) works while zeroshot/serve.py runs: on this
      laptop directly, or through the website's server. Its thresholds aren't calibrated yet, so Wrapped
      says which method checked each reel, and can print a receipt for one method alone.</p>
    </details>
    <footer>Rates the techniques, not whether the reel is true. AI makes mistakes.</footer>
  </section>`;
const $ = (selector) => root.querySelector(selector);
document.documentElement.append(host);

let checking = null;  // { cancel } while recording or waiting for the server
const finished = new Map();  // file address -> result: shown again on scrolling back, and drawn by overlay.js

function remember(url, data) {  // a finished result: kept for this page, and saved for Wrapped (with its method)
  finished.set(url, data);
  if (finished.size > 200) finished.delete(finished.keys().next().value);
  saveForWrapped(data);
}

// YouTube is one page that changes address, so the button shows only on Shorts.
const supported = () => location.hostname !== "www.youtube.com" || location.pathname.startsWith("/shorts/");
setInterval(() => { host.hidden = !supported(); }, 1000);
host.hidden = !supported();

function openPanel() {
  $(".open").hidden = true;
  $(".panel").hidden = false;
  askInfo();
}
$(".open").addEventListener("click", openPanel);
$(".close").addEventListener("click", () => {
  checking?.cancel();  // a check by hand stops; auto-check carries on
  $(".panel").hidden = true;
  $(".open").hidden = false;
});
$(".go").addEventListener("click", () => (checking ? checking.cancel() : check(pickVideo())));

// Reloading or updating the extension leaves this copy of the script on the page, cut off from the extension:
// every chrome.* call would throw "Extension context invalidated". Say so instead, and stop Auto.
function alive() {
  if (chrome.runtime?.id) return true;
  setStatus("ReelCheck was updated. Refresh this tab to keep checking.", true);
  $("input[name=auto]").checked = false;
  return false;
}
chrome.storage.local.get(["method", "auto", "hideOverlay", "ahead"]).then(({ method, auto, hideOverlay, ahead }) => {
  if (ahead) $("select[name=ahead]").value = String(ahead);
  $("input[name=overlay]").checked = !hideOverlay;
  const input = method && $(`input[value="${method}"]`);
  if (input) input.checked = true;
  $("input[name=auto]").checked = Boolean(auto);
  if (auto) openPanel();  // auto-check was on last time: carry on
});
for (const input of root.querySelectorAll("input[name=method]")) {
  input.addEventListener("change", () => alive() && chrome.storage.local.set({ method: input.value }));
}
$("input[name=auto]").addEventListener("change", () => {
  if (!alive()) return;
  chrome.storage.local.set({ auto: autoOn() });
  checking?.cancel();
  showAuto();
});
// More ahead: ready sooner on long reels, but more downloads and more work wasted on reels you skip.
$("select[name=ahead]").addEventListener("change", (event) => {
  if (alive()) chrome.storage.local.set({ ahead: Number(event.target.value) });
});
// Hiding the overlay doesn't stop checking: results still go to the panel and to Wrapped.
$("input[name=overlay]").addEventListener("change", () => {
  if (alive()) chrome.storage.local.set({ hideOverlay: !$("input[name=overlay]").checked });
});
$(".wrapped").addEventListener("click", () => alive() && chrome.runtime.sendMessage({ kind: "wrapped" }));
chrome.storage.local.get("laptopSecret").then(({ laptopSecret }) => { $("input[name=secret]").value = laptopSecret || ""; });
$("input[name=secret]").addEventListener("change", async () => {
  if (!alive()) return;
  await chrome.storage.local.set({ laptopSecret: $("input[name=secret]").value.trim() });
  askInfo();
});

function askInfo() {  // Local works only while our laptop is on, Zero-shot only while serve.py runs here
  if (!alive()) return;
  const port = chrome.runtime.connect();
  port.onMessage.addListener(({ local, zeroshot }) => {
    Object.assign(available, { local, zeroshot });
    $('input[value="zeroshot"]').parentElement.title = zeroshot ? ""
      : "Off: run .\\win.ps1 serve.py in the zeroshot folder on our laptop.";
    $('input[value="local"]').parentElement.title = local ? "" : "Off right now: it only runs while our laptop is on.";
    $("input[name=auto]").disabled = !local && !zeroshot;
    $(".auto").title = local || zeroshot ? "" : "Needs Local or Zero-shot, and both are off right now.";
    showAuto();
    port.disconnect();
  });
  port.postMessage({ kind: "info" });
}

// Auto-check uses Local or Zero-shot, which run on our laptop: Gemini costs money per reel. The checking itself
// is in auto.js. It keeps going with the panel closed: the overlay on the video is the main view.
const available = { local: false, zeroshot: false };  // from askInfo
const ON_LAPTOP = ["local", "zeroshot"];
const autoOn = () => $("input[name=auto]").checked && !$("input[name=auto]").disabled;

// The method Auto uses: the one picked if it's Local or Zero-shot, otherwise whichever of them works.
const autoMethod = () => {
  const picked = $("input[name=method]:checked").value;
  return ON_LAPTOP.includes(picked) && available[picked] ? picked : available.local ? "local" : "zeroshot";
};
function showAuto() {
  const on = autoOn();
  $(".go").hidden = on;
  // Off methods can't be picked; with Auto on, only Local and Zero-shot can.
  for (const input of root.querySelectorAll("input[name=method]")) {
    input.disabled = ON_LAPTOP.includes(input.value) ? !available[input.value] : on;
  }
  const picked = $("input[name=method]:checked");
  if (on) $(`input[value="${autoMethod()}"]`).checked = true;
  else if (picked.disabled) $('input[value="direct"]').checked = true;
  if (!on && !checking) setStatus("");
}

// Checks the reel on screen, by hand (the "Check this reel" button).
async function check(video) {
  if (!alive()) return;
  if (!video) return setStatus("Play a reel first, then press Check.", true);
  const method = $("input[name=method]:checked").value;
  if (!(video.duration <= MAX_SECONDS)) {
    return setStatus(`This video is too long. The limit is ${MAX_SECONDS} seconds.`, true);
  }
  $(".result").hidden = true;
  let cancelled = false, recording = false, port = null, timers = [];
  const stopWaiting = () => { timers.forEach(clearInterval); port?.disconnect(); };
  const me = {
    cancel: (quietly = false) => { cancelled = true; stopWaiting(); done(quietly ? "" : "Stopped."); },
  };
  checking = me;
  // A newer check may have started since: then this one says nothing more.
  const done = (message, isError = false) => { if (checking === me) finish(message, isError); };
  setBusy(true);
  let warning = "";  // stays on screen while the server works
  const started = Date.now();
  const waited = () => Math.round((Date.now() - started) / 1000);

  // Plan B, when the reel's file can't be found or downloaded: record it while it plays.
  async function recordReel() {
    recording = true;
    try {
      const result = await record(video, (seconds) => {
        setStatus(`Couldn't get this reel's file, so recording it: ${Math.floor(seconds)} / ${Math.round(video.duration)} s. Keep it playing.`);
      }, () => cancelled);
      if (!result.heard) warning = "No sound was recorded, so only the picture is checked. Unmute the reel to include it.";
      return cancelled ? null : { dataUrl: await asDataUrl(result.file) };
    } catch (error) {
      if (!cancelled) done(error.message, true);
      return null;
    } finally {
      recording = false;
    }
  }

  const short = location.pathname.match(/^\/shorts\/([\w-]{11})/);
  const url = fileFor(video);
  const reel = short && method === "direct" ? { link: `https://www.youtube.com/shorts/${short[1]}`, seconds: video.duration }
    : url ? { url }
    : await recordReel();
  if (!reel || cancelled) return;

  setStatus("Checking…");
  port = chrome.runtime.connect();
  timers = [
    setInterval(() => { if (!recording) setStatus(warning || `Checking… ${waited()} s`); }, 1000),
    setInterval(() => port.postMessage({ kind: "ping" }), 10_000),  // keeps the worker awake
  ];
  port.onDisconnect.addListener(() => {  // only when the other side goes: the worker was stopped
    stopWaiting();
    done("The check stopped. Try again.", true);
  });
  port.onMessage.addListener(async (message) => {
    if (message.kind === "no-file") {
      const recorded = await recordReel();
      if (recorded && !cancelled) port.postMessage({ kind: "check", reel: recorded, method });
      else if (!cancelled) stopWaiting();
    }
    if (message.kind === "scores") {
      const stage = message.data.method === "local" ? "evidence still coming" : "careful check still running";
      show(video, message.data, `${waited()} s, ${stage}`);
    }
    if (message.kind === "result") {
      stopWaiting();
      if (url) remember(url, message.data);
      show(video, message.data, `${waited()} s`);
      done(warning);
    }
    if (message.kind === "problem") {
      stopWaiting();
      done($(".result").hidden ? message.message : `These scores are early. The rest didn't finish: ${message.message}`, true);
    }
  });
  port.postMessage({ kind: "check", reel, method });
}

// The reels media.js found in the page's own data: { id, seconds, url }, in the order the feed loaded them,
// so the ones after the reel on screen are the ones coming next (auto.js checks those ahead of time).
const reels = [];
window.addEventListener("message", (event) => {
  if (event.source !== window || !Array.isArray(event.data?.reelcheckMedia)) return;
  const known = new Set(reels.map((reel) => reel.url));
  reels.push(...event.data.reelcheckMedia.filter((reel) => !known.has(reel.url)));
});
window.postMessage({ reelcheckAsk: true }, location.origin);  // in case it found some before we started

// The address of this reel's real file, or null.
function fileFor(video) {
  if (/^https:/.test(video.currentSrc)) return video.currentSrc;  // a normal file already (TikTok often)
  const sameLength = (reel) => !(Math.abs(reel.seconds - video.duration) > 1);  // fine if a length is missing
  // The reel's id is in the address on its own page: /reel/<id>, /reels/<id>, /p/<id>, /video/<id>.
  const match = location.pathname.match(/\/(?:reels?|p|video)\/([\w-]+)/);
  const byId = match && reels.findLast((reel) => reel.id === match[1] && sameLength(reel));
  if (byId) return byId.url;
  // In a feed the address doesn't change, so go by length: only if exactly one reel is that long.
  const close = reels.filter((reel) => Math.abs(reel.seconds - video.duration) < 0.15);
  return new Set(close.map((reel) => reel.url)).size === 1 ? close[0].url : null;
}

// Wrapped (wrapped.html) reads these: only scores, evidence and the summary, never the video or its address.
async function saveForWrapped(data) {
  if (!alive()) return;
  const { history = [] } = await chrome.storage.local.get("history");
  history.push({ at: Date.now(), site: location.hostname.replace("www.", ""), method: data.method, scores: data.scores,
                 summary: data.summary || "", duration: data.duration || 0,
                 evidence: (data.evidence || []).map(({ category, channel, evidence }) => ({ category, channel, evidence })) });
  await chrome.storage.local.set({ history: history.slice(-2000) });
}

function finish(message, isError = false) {
  checking = null;
  setBusy(false);
  setStatus(message, isError);
}

// The reel to check: the one taking up the most of the screen, playing ones first.
function pickVideo() {
  const visible = (video) => {
    const box = video.getBoundingClientRect();
    const width = Math.min(box.right, innerWidth) - Math.max(box.left, 0);
    const height = Math.min(box.bottom, innerHeight) - Math.max(box.top, 0);
    return Math.max(0, width) * Math.max(0, height);
  };
  const videos = [...document.querySelectorAll("video")].filter((v) => visible(v) > 0 && v.duration > 0);
  videos.sort((a, b) => (a.paused - b.paused) || (visible(b) - visible(a)));
  return videos[0] || null;
}

// Plays the reel from the start and records it until it ends or loops back.
// Pausing the reel pauses the recording too, so the recording is the reel, start to end.
async function record(video, onProgress, isCancelled) {
  let stream;
  try {
    stream = video.captureStream();
  } catch {
    throw new Error("This site doesn't let ReelCheck record its video.");
  }
  const type = ["video/webm;codecs=vp8,opus", "video/webm"].find((t) => MediaRecorder.isTypeSupported(t));
  const recorder = new MediaRecorder(stream, { mimeType: type, videoBitsPerSecond: 1_200_000, audioBitsPerSecond: 96_000 });
  const pieces = [];
  recorder.addEventListener("dataavailable", (event) => pieces.push(event.data));
  const hearing = listen(stream);

  video.currentTime = 0;
  await video.play().catch(() => {});
  let recordedMs = 0, since = performance.now(), last = 0;
  recorder.start(1000);

  await new Promise((resolve) => {
    const finish = () => {
      clearInterval(watch);
      video.removeEventListener("ended", finish);
      if (recorder.state === "recording") recordedMs += performance.now() - since;
      recorder.addEventListener("stop", resolve, { once: true });
      recorder.stop();
    };
    const watch = setInterval(() => {
      if (isCancelled()) return finish();
      const now = video.currentTime;
      const looped = now < last - 1;  // Instagram and TikTok loop reels instead of ending them
      if (looped || now >= video.duration - 0.2) return finish();
      last = now;
      if (video.paused && recorder.state === "recording") {
        recorder.pause();
        recordedMs += performance.now() - since;
      } else if (!video.paused && recorder.state === "paused") {
        recorder.resume();
        since = performance.now();
      }
      onProgress(now);
    }, 100);
    video.addEventListener("ended", finish);
  });

  const heard = hearing.stop();
  const bytes = new Uint8Array(await new Blob(pieces).arrayBuffer());
  if (bytes.length < 1000) throw new Error("Nothing was recorded. Play the reel and try again.");
  const file = new Blob([addWebmDuration(bytes, recordedMs / 1000)], { type: "video/webm" });
  return { file, heard };
}

// Whether the recording has any sound in it (a muted reel may give silence).
function listen(stream) {
  if (!stream.getAudioTracks().length) return { stop: () => false };
  const context = new AudioContext();
  const analyser = context.createAnalyser();
  context.createMediaStreamSource(stream).connect(analyser);
  const samples = new Float32Array(analyser.fftSize);
  let heard = false;
  const timer = setInterval(() => {
    analyser.getFloatTimeDomainData(samples);
    heard ||= samples.some((s) => Math.abs(s) > 0.001);
  }, 250);
  return { stop: () => { clearInterval(timer); context.close(); return heard; } };
}

function asDataUrl(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error("The recording couldn't be read. Try again."));
    reader.readAsDataURL(blob);
  });
}

function show(video, data, when) {
  const name = METHOD_NAMES[data.method] || data.method;
  $(".meta").textContent = [name, data.model, when].filter(Boolean).join(", ");
  $(".scores").replaceChildren(...CATEGORIES.map(([id, label]) => {
    const score = data.scores[id] ?? 0;
    const row = el("li", `score level-${score}`);
    row.append(el("span", "name", label), el("span", "bar"), el("span", "level", LEVELS[score]));
    row.querySelector(".bar").style.setProperty("--score", score);
    return row;
  }));
  $(".summary").textContent = data.pending ? "Loading the evidence…" : data.summary || "";
  const names = Object.fromEntries(CATEGORIES);
  $(".evidence").replaceChildren(...data.evidence.map((e) => {
    const item = el("li");
    const button = el("button");
    button.type = "button";
    button.title = "Jump to this moment";
    button.append(el("time", "", clock(e.start)), el("span", "what", e.evidence),
      el("span", `where ${e.channel}`, `${names[e.category] || e.category} (${(CHANNELS[e.channel] || e.channel).toLowerCase()})`));
    button.addEventListener("click", () => { video.currentTime = e.start; });
    item.append(button);
    return item;
  }));
  if (!data.pending && !data.evidence.length) $(".evidence").append(el("li", "none", "No moments were pointed out in this reel."));
  $(".result").hidden = false;
}

function setStatus(text, isError = false) {
  $(".status").textContent = text || "";
  $(".status").classList.toggle("error", isError);
}

function setBusy(on) {
  $(".go").textContent = on ? "Stop" : "Check this reel";
  for (const input of root.querySelectorAll("input[name=method]")) {
    if (on) input.dataset.wasDisabled = input.disabled;
    input.disabled = on || input.dataset.wasDisabled === "true";
  }
}

function el(tag, className = "", text = "") {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

function clock(seconds) {
  return `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;
}
