// Auto-check: every reel is checked, and the next ones in the feed are checked before you reach them,
// so their results are ready the moment they start playing (overlay.js draws them on the video).
//
// The page's data lists the reels the feed has loaded, in order (media.js -> reels in content.js). The queue is:
// the reel on screen first, then the next ahead() ones (2, 5 or 10, chosen in the panel). One check runs at a time (the laptop has one graphics
// card). Scroll on, and a check that is no longer wanted stops, here and on the laptop ("newest wins"). It uses
// Local or Zero-shot, whichever is picked (autoMethod in content.js); both stop older reels the same way.
// Needs the reel's file: auto-check never records, so a reel whose file can't be found is skipped.

const ahead = () => Number($("select[name=ahead]").value) || 2;  // reels after the one on screen to check early
const FIND_FILE_MS = 3000; // how long to wait for the page's data about a reel before giving up on it

const early = new Map();   // file address -> scores that came before the evidence
const failed = new Map();  // file address -> why it couldn't be checked (tried again after RETRY_MS)
const failedAt = new Map();
const RETRY_MS = 30_000;  // a server or the laptop may be back by then
let running = null;        // { url, port } of the check in progress
let onScreen = { key: null, since: 0, url: null, video: null };

setInterval(() => {
  if (!autoOn()) {
    hideOverlay();
    return stopRunning();
  }
  const video = pickVideo();
  if (!video) return;
  const key = `${location.pathname} ${video.currentSrc}`;  // each reel has its own address or blob
  if (key !== onScreen.key) onScreen = { key, since: Date.now(), url: null, video };
  onScreen.url ||= fileFor(video);
  if (!onScreen.url && Date.now() - onScreen.since > FIND_FILE_MS) failed.set(key, "Couldn't get this reel's file.");

  const wanted = queue();
  if (running && !wanted.includes(running.url)) stopRunning();  // scrolled past it: drop it
  if (running && running.method !== autoMethod()) stopRunning();  // switched between Local and Zero-shot
  const next = wanted.find((url) => !finished.has(url) && !(failed.has(url) && Date.now() - failedAt.get(url) < RETRY_MS));
  if (!running && next) start(next);
  showOnScreen();
}, 400);

// The reel on screen, then the next ahead() ones the feed has loaded after it.
function queue() {
  if (!onScreen.url) return [];
  const at = reels.findIndex((reel) => reel.url === onScreen.url);
  const after = at < 0 ? [] : reels.slice(at + 1, at + 1 + ahead()).map((reel) => reel.url);
  return [onScreen.url, ...after];
}

function start(url) {
  if (!alive()) return;
  const port = chrome.runtime.connect();
  running = { url, port, method: autoMethod() };  // Local or Zero-shot (content.js)
  const ping = setInterval(() => port.postMessage({ kind: "ping" }), 10_000);  // keeps the worker awake
  const end = () => {
    clearInterval(ping);
    if (running?.port === port) running = null;
  };
  port.onDisconnect.addListener(end);  // the worker stopped
  port.onMessage.addListener((message) => {
    if (message.kind === "scores") early.set(url, message.data);
    if (message.kind === "result") { remember(url, message.data); failed.delete(url); }
    if (message.kind === "problem" || message.kind === "no-file") {
      failed.set(url, message.message || "Couldn't download this reel's file.");
      failedAt.set(url, Date.now());
    }
    if (message.kind !== "scores") {
      end();
      port.disconnect();
    }
  });
  port.postMessage({ kind: "check", reel: { url }, method: running.method });
}

function stopRunning() {
  if (!running) return;
  running.port.disconnect();  // background.js stops the request; the laptop stops when the next one comes
  running = null;
}

// The panel and the overlay show the reel on screen: finished, early scores, or how far it is.
let shown = null;
function showOnScreen() {
  const { url, video, key } = onScreen;
  const data = (url && (finished.get(url) || early.get(url))) || null;
  const ahead = queue().slice(1).filter((u) => finished.has(u)).length;
  if ($("input[name=overlay]").checked) drawOverlay(video, data, url === running?.url);
  else hideOverlay();  // still checking, just not drawing on the video
  const state = data ? `${data.pending ? "evidence coming" : "ready"}, ${ahead} next ready`
    : failed.get(url || key) || (url === running?.url ? "Checking…" : "Waiting…");
  if (shown === `${key} ${state}`) return;
  shown = `${key} ${state}`;
  if (data) show(video, data, data.pending ? "evidence still coming" : "auto");
  else $(".result").hidden = true;
  setStatus(data ? `Auto: ${state}` : state, Boolean(failed.get(url || key)));
}
