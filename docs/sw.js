// Makes the site installable as an app on Android, so it shows up in Instagram's and TikTok's Share menu
// (manifest.webmanifest, share_target). It keeps nothing: every page comes from the network as usual,
// and only a page that can't load at all gets a short offline note.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (event) => {
  if (event.request.mode !== "navigate") return;
  event.respondWith(fetch(event.request).catch(() => new Response(
    "<!DOCTYPE html><meta name=viewport content='width=device-width'><title>ReelCheck</title>" +
    "<p style='font:18px sans-serif;padding:24px'>You're offline. ReelCheck needs the internet to check reels.</p>",
    { headers: { "Content-Type": "text/html; charset=utf-8" } })));
});
