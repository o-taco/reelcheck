// Finds each reel's real video file, so the extension can send it right away instead of
// recording the reel while it plays.
//
// Instagram and TikTok play reels in pieces (a blob: address), but the data the page loads
// about each reel also lists a normal file address. This script runs inside the page itself
// ("world": "MAIN" in manifest.json), reads that data as the page loads it, and passes
// { id, seconds, url } for each reel to content.js. It changes nothing on the page.

(() => {
  const found = new Map();  // url -> reel, so each is sent once

  function share(items) {
    const fresh = items.filter((item) => item.url && !found.has(item.url));
    for (const item of fresh) found.set(item.url, item);
    if (fresh.length) window.postMessage({ reelcheckMedia: fresh }, location.origin);
  }

  // Walks any JSON and picks out reels in the shapes these sites use.
  function reelsIn(value, out = [], depth = 0) {
    if (!value || typeof value !== "object" || depth > 60) return out;
    if (Array.isArray(value)) {
      for (const item of value) reelsIn(item, out, depth + 1);
      return out;
    }
    // Instagram: { code, video_duration, video_versions: [{ url, width }] }
    if (Array.isArray(value.video_versions) && value.video_versions.length) {
      out.push({ id: value.code || value.shortcode, seconds: value.video_duration, url: pickVersion(value.video_versions) });
    }
    // Instagram, older pages: { shortcode, video_duration, video_url }
    if (typeof value.video_url === "string" && value.shortcode) {
      out.push({ id: value.shortcode, seconds: value.video_duration, url: value.video_url });
    }
    // TikTok: { id, video: { duration, playAddr } }
    if (value.video && typeof value.video.playAddr === "string" && value.id) {
      out.push({ id: String(value.id), seconds: value.video.duration, url: value.video.playAddr });
    }
    for (const key in value) reelsIn(value[key], out, depth + 1);
    return out;
  }

  // Small files upload faster, and the models look at small pictures anyway (Local: 448 px).
  function pickVersion(versions) {
    const sorted = [...versions].filter((v) => v.url).sort((a, b) => (a.width || 0) - (b.width || 0));
    return (sorted.find((v) => (v.width || 0) >= 480) || sorted.at(-1))?.url;
  }

  const LOOKS_LIKE_REELS = /video_versions|video_url|playAddr/;
  function read(text) {
    if (typeof text !== "string" || !LOOKS_LIKE_REELS.test(text)) return;
    // Instagram sometimes sends several JSON documents in one answer, one per line.
    for (const part of text.startsWith("for (;;);") ? [text.slice(9)] : text.split("\n")) {
      try { share(reelsIn(JSON.parse(part))); } catch { /* not JSON */ }
    }
  }

  // What the page loads later: copies of fetch and XHR answers.
  const pageFetch = window.fetch;
  window.fetch = async function (...args) {
    const response = await pageFetch.apply(this, args);
    if (/json|text|javascript/.test(response.headers.get("content-type") || "")) {  // never the video pieces
      response.clone().text().then(read, () => {});
    }
    return response;
  };
  const send = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function (...args) {
    this.addEventListener("load", () => {
      if (this.responseType === "" || this.responseType === "text") read(this.responseText);
    });
    return send.apply(this, args);
  };

  // What came with the page itself, in <script> tags.
  function readPage() {
    for (const script of document.querySelectorAll('script[type="application/json"], script#__UNIVERSAL_DATA_FOR_REHYDRATION__')) {
      read(script.textContent);
    }
  }
  document.addEventListener("DOMContentLoaded", readPage);

  // content.js asks again when it starts or the panel opens, in case it missed messages.
  window.addEventListener("message", (event) => {
    if (event.source === window && event.data?.reelcheckAsk) {
      readPage();
      window.postMessage({ reelcheckMedia: [...found.values()] }, location.origin);
    }
  });
})();
