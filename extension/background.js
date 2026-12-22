// Talks to the ReelCheck server for the panel on the page.
// The page itself can't: the server only answers the website (CORS). The extension may, because
// manifest.json lists the server in host_permissions.
//
// The panel opens a port and sends { reel, method }. Answers come back on the same port:
//   { kind: "info", local }                  whether the Local button works right now
//   { kind: "scores", data }                  early scores: the quick look, or Local's before its evidence
//   { kind: "result", data }                  the finished check
//   { kind: "problem", message }              plain words for the visitor
//   { kind: "no-file" }                       the reel's file couldn't be downloaded: record it instead

const SERVER_URL = "https://reelcheck-zaxn.onrender.com";
const WAKING = "Can't reach the server. It may be waking up, so wait a minute and try again.";
const GIVE_UP_MS = 5 * 60 * 1000;
const QUICK_GIVE_UP_MS = 90 * 1000;

chrome.runtime.onConnect.addListener((port) => {
  const stop = new AbortController();
  port.onDisconnect.addListener(() => stop.abort());  // the tab closed or the panel gave up
  const send = (message) => { if (!stop.signal.aborted) port.postMessage(message); };

  port.onMessage.addListener(async (message) => {
    if (message.kind === "info") {
      const info = await fetch(`${SERVER_URL}/info`, { signal: stop.signal }).then((r) => r.json()).catch(() => ({}));
      send({ kind: "info", local: Boolean(info.local) });
    }
    if (message.kind === "check") {
      const { reel, method } = message;
      let file = null;
      if (reel.url) {
        file = await download(reel.url, stop.signal);
        if (!file) return send({ kind: "no-file" });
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
    const response = await fetch(`${SERVER_URL}/analyze`, { method: "POST", body, signal });
    if (response.ok && response.headers.get("content-type")?.includes("ndjson")) return await readLines(response, onScores);
    const data = await response.json().catch(() => ({}));
    return response.ok && data.scores ? { data } : { problem: errorMessage(response.status, data.detail) };
  } catch (error) {
    return { problem: error.name === "TimeoutError" ? "This took too long, so we stopped. Try again." : WAKING };
  }
}

// The reel's own file, from the site's video server. null if that didn't work.
async function download(url, stop) {
  try {
    const response = await fetch(url, { credentials: "include", signal: AbortSignal.any([stop, AbortSignal.timeout(30_000)]) });
    const type = response.headers.get("content-type") || "";
    if (!response.ok || !/video|octet-stream/.test(type)) return null;
    const file = await response.blob();
    return file.size > 1000 ? new Blob([file], { type: type.includes("webm") ? "video/webm" : "video/mp4" }) : null;
  } catch {
    return null;
  }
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
