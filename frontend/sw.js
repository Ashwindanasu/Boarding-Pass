// TeSePr service worker: only makes the portal installable. No data caching.
const OFFLINE = `<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0"><title>TeSePr</title>
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px;box-sizing:border-box;background:var(--c-f4f6fb, #f4f6fb);
font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:var(--c-0f172a, #0f172a);text-align:center}
p{color:var(--c-64748b, #64748b);line-height:1.5}button{padding:12px 22px;border:0;border-radius:12px;color:#fff;font:700 1rem system-ui;
background:linear-gradient(135deg,var(--b1, #3b6fb6),var(--b2, #3e87c7) 45%,var(--b3, #18bcd4))}</style></head><body><div>
<h2>TeSePr is not reachable</h2><p>Check that this phone is on the office Wi-Fi and the TeSePr computer is on.</p>
<button onclick="location.reload()">Try again</button></div></body></html>`;
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", e => {
  if (e.request.mode !== "navigate") return;          // API, images, scripts: browser handles normally
  e.respondWith(fetch(e.request).catch(() =>
    new Response(OFFLINE, { headers: { "Content-Type": "text/html; charset=utf-8" } })));
});
