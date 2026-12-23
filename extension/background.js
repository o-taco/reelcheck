// Talks to the ReelCheck server for the panel on the page.
// The page itself can't: the server only answers the website (CORS). The extension may, because
// manifest.json lists the server in host_permissions.
//
// The panel opens a port and sends { reel, method }. Answers come back on the same port:
//   { kind: "info", local, zeroshot }        whether the Local and Zero-shot buttons work right now
//   { kind: "scores", data }                  early scores: the quick look, or Local's before its evidence
//   { kind: "result", data }                  the finished check
//   { kind: "problem", message }              plain words for the visitor
//   { kind: "no-file", message }              the reel's file couldn't be downloaded (message says why): record it instead

const SERVER_URL = "https://reelcheck-zaxn.onrender.com";
// On the laptop that runs local_server.py, with its password in the panel's settings, Local skips Render:
// no upload to Render and back, and no daily limit. local_server.py only listens on this computer.
const LAPTOP_URL = "http://127.0.0.1:7861";
// Zero-shot runs while zeroshot/serve.py runs on our laptop (.\win.ps1 serve.py). On that laptop the extension
// asks it directly; anywhere else it goes through Render, which forwards it there like Local.
const ZEROSHOT_URL = "http://127.0.0.1:7860";
const laptopSecret = async () => (await chrome.storage.local.get("laptopSecret")).laptopSecret || "";
const WAKING = "Can't reach the server. It may be waking up, so wait a minute and try again.";
const GIVE_UP_MS = 5 * 60 * 1000;
const QUICK_GIVE_UP_MS = 90 * 1000;

chrome.runtime.onMessage.addListener((message) => {
  if (message.kind === "wrapped") chrome.tabs.create({ url: chrome.runtime.getURL("wrapped.html") });
});

chrome.runtime.onConnect.addListener((port) => {
  const stop = new AbortController();
  port.onDisconnect.addListener(() => stop.abort());  // the tab closed or the panel gave up
  const send = (message) => { if (!stop.signal.aborted) port.postMessage(message); };

  port.onMessage.addListener(async (message) => {
    if (message.kind === "info") {
      const secret = await laptopSecret();
      const server = fetch(`${SERVER_URL}/info`, { signal: stop.signal }).then((r) => r.json()).catch(() => ({}));
      const local = secret
        ? await fetch(`${LAPTOP_URL}/health`, { headers: { Authorization: `Bearer ${secret}` }, signal: stop.signal })
          .then((r) => r.json()).then((h) => h.status === "ok").catch(() => false)  // "loading" while Gemma starts
        : (await server).local;
      const here = await zeroShotHere(stop.signal);
      send({ kind: "info", local: Boolean(local), zeroshot: here || Boolean((await server).zeroshot) });
    }
    if (message.kind === "check") {
      const { reel, method } = message;
      let file = null;
      if (reel.url) {
        const got = await download(reel.url, stop.signal);
        if (!got.file) return send({ kind: "no-file", message: got.why });
        file = got.file;
      } else if (reel.dataUrl) {
        file = await (await fetch(reel.dataUrl)).blob();
      }
      let finished = false;  // a quick look that comes after the careful scores is dropped
      const early = (data) => { if (!finished) send({ kind: "scores", data }); };
      const quick = method === "direct"  // like the website: a quick look while the careful check works
        ? ask({ ...reel, file }, "quick", QUICK_GIVE_UP_MS, stop.signal).then(({ data }) => data && early(data))
        : null;
      const { data, problem } = await ask({ ...reel, file }, method, GIVE_UP_MS, stop.signal,
        ({ scores, model }) => early({ method, scores, model, evidence: [], summary: "", pending: true }));
      if (data) {
        finished = true;
        return send({ kind: "result", data });
      }
      await quick;
      send({ kind: "problem", message: problem });
    }
    // { kind: "ping" } needs no answer: receiving it keeps this worker awake during long checks.
  });
});

// The same request the website makes. Always answers with { data } or { problem }.
async function ask(reel, method, giveUpMs, stop, onScores = () => {}) {
  if (method === "zeroshot" && await zeroShotHere(stop)) return askZeroShot(reel, giveUpMs, stop);
  const secret = method === "local" && await laptopSecret();
  const body = new FormData();
  body.append("method", method);
  if (reel.link) {
    body.append("link", reel.link);
    body.append("seconds", reel.seconds);
  } else {
    body.append("file", reel.file, reel.file.type.includes("webm") ? "reel.webm" : "reel.mp4");
  }
  try {
    const signal = AbortSignal.any([stop, AbortSignal.timeout(giveUpMs)]);
    const response = secret  // X-Visitor: a newer reel from the extension stops the older one (local_server.py)
      ? await fetch(`${LAPTOP_URL}/analyze`, { method: "POST", body, signal,
                                               headers: { Authorization: `Bearer ${secret}`, "X-Visitor": "extension" } })
      : await fetch(`${SERVER_URL}/analyze`, { method: "POST", body, signal });
    if (secret && response.status === 401) return { problem: "The laptop password in ReelCheck's settings is wrong." };
    if (response.ok && response.headers.get("content-type")?.includes("ndjson")) return await readLines(response, onScores);
    const data = await response.json().catch(() => ({}));
    return response.ok && data.scores ? { data } : { problem: errorMessage(response.status, data.detail) };
  } catch (error) {
    if (error.name === "TimeoutError") return { problem: "This took too long, so we stopped. Try again." };
    return { problem: secret ? "Can't reach local_server.py on this laptop. Is it running?" : WAKING };
  }
}

// Is zeroshot/serve.py running on this computer?
const zeroShotHere = (stop) => fetch(`${ZEROSHOT_URL}/zeroshot`, { signal: AbortSignal.any([stop, AbortSignal.timeout(2000)]) })
  .then((r) => r.ok).catch(() => false);

// serve.py answers the website's Text tab with zero-shot, so the reel goes there as method=text.
// X-Visitor: a newer reel from the extension (Auto, scrolling on) stops the older one there, like on the laptop.
async function askZeroShot(reel, giveUpMs, stop) {
  const body = new FormData();
  body.append("method", "text");
  body.append("file", reel.file, reel.file.type.includes("webm") ? "reel.webm" : "reel.mp4");
  try {
    const response = await fetch(`${ZEROSHOT_URL}/analyze`, { method: "POST", body, headers: { "X-Visitor": "extension" },
                                                             signal: AbortSignal.any([stop, AbortSignal.timeout(giveUpMs)]) });
    const data = await response.json().catch(() => ({}));
    return response.ok && data.scores ? { data: { ...data, method: "zeroshot" } } : { problem: errorMessage(response.status, data.detail) };
  } catch (error) {
    if (error.name === "TimeoutError") return { problem: "This took too long, so we stopped. Try again." };
    return { problem: "Can't reach the zero-shot server on this laptop. Run .\\win.ps1 serve.py in the zeroshot folder." };
  }
}

// The reel's own file, from the site's video server: { file }, or { why } it didn't work.
// Tried with the site's cookies first, then without (some video servers refuse one or the other).
async function download(url, stop) {
  let why = "";
  for (const credentials of ["include", "omit"]) {
    if (stop.aborted) return { why: "Stopped." };
    try {
      const response = await fetch(url, { credentials, signal: AbortSignal.any([stop, AbortSignal.timeout(30_000)]) });
      const type = response.headers.get("content-type") || "";
      if (!response.ok) { why = `the video server said ${response.status}`; continue; }
      if (!/video|octet-stream/.test(type)) { why = `the video server sent ${type || "something"} instead of a video`; continue; }
      const file = await response.blob();
      if (file.size <= 1000) { why = "the video server sent an empty file"; continue; }
      return { file: new Blob([file], { type: type.includes("webm") ? "video/webm" : "video/mp4" }) };
    } catch (error) {
      if (stop.aborted) return { why: "Stopped." };
      why = error.name === "TimeoutError" ? "the video server took over 30 s" : "the video server couldn't be reached";
    }
  }
  console.warn("ReelCheck download failed:", why, url.split("?")[0]);
  return { why: `Couldn't download this reel's file: ${why}.` };
}

// Local answers in lines of JSON as it goes: {scores} first, then {result} or {error}.
async function readLines(response, onScores) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let waiting = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return { problem: "The local model stopped answering. Try again." };
    waiting += value;
    const lines = waiting.split("\n");
    waiting = lines.pop();  // the last piece may be half a line
    for (const line of lines.filter((l) => l.trim())) {
      const item = JSON.parse(line);
      if (item.scores) onScores(item);
      if (item.result) return { data: item.result };
      if (item.error) return { problem: errorMessage(item.error, item.detail) };
    }
  }
}

function errorMessage(status, detail) {
  if (typeof detail === "string") return detail;  // our backend writes these for people
  if (status === 413) return "That reel is too big to send.";
  if (status >= 500 || status === 404) return WAKING;
  return `Something went wrong (error ${status}). Try again.`;
}
