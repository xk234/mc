/* GX game file service worker: transparent reconstruction for chunked /game files. */
const BASE = new URL("./", self.registration.scope);
let fileMap = null;
const MANIFEST_URL = new URL(".gx-chunks/manifest.json", BASE);

async function loadManifest() {
  const response = await fetch(MANIFEST_URL, { cache: "no-store" });
  if (!response.ok) throw new Error("Could not load game chunk manifest: " + response.status);
  const data = await response.json();
  if (data.format !== "gx-game-chunk-map-v1" || !data.files) throw new Error("Invalid game chunk manifest");
  fileMap = data.files;
}

self.addEventListener("install", event => {
  event.waitUntil((async () => { await loadManifest(); await self.skipWaiting(); })());
});
self.addEventListener("activate", event => {
  event.waitUntil((async () => { if (!fileMap) await loadManifest(); await self.clients.claim(); })());
});

function parseRange(value, size) {
  if (!value) return null;
  const match = /^bytes=(\d*)-(\d*)$/.exec(value.trim());
  if (!match || (!match[1] && !match[2])) return { invalid: true };
  let start, end;
  if (!match[1]) {
    const suffix = Number(match[2]);
    if (!Number.isSafeInteger(suffix) || suffix <= 0) return { invalid: true };
    start = Math.max(0, size - suffix); end = size - 1;
  } else {
    start = Number(match[1]); end = match[2] ? Number(match[2]) : size - 1;
  }
  if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) || start < 0 || start >= size || end < start) return { invalid: true };
  return { start, end: Math.min(end, size - 1) };
}

async function verifiedChunk(chunk) {
  const response = await fetch(new URL(chunk.url, BASE), { cache: "force-cache" });
  if (!response.ok) throw new Error("Chunk fetch failed: " + response.status + " " + chunk.url);
  const bytes = await response.arrayBuffer();
  if (bytes.byteLength !== chunk.size) throw new Error("Chunk size mismatch: " + chunk.url);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  const actual = [...new Uint8Array(digest)].map(v => v.toString(16).padStart(2, "0")).join("");
  if (actual !== chunk.sha256) throw new Error("Chunk integrity check failed: " + chunk.url);
  return bytes;
}

async function serveFile(request, entry) {
  const size = entry.size;
  const range = parseRange(request.headers.get("Range"), size);
  if (range && range.invalid) return new Response(null, {status:416,headers:{"Content-Range":"bytes */"+size,"Accept-Ranges":"bytes"}});
  const start = range ? range.start : 0;
  const end = range ? range.end : size - 1;
  const headers = new Headers({
    "Content-Type":entry.mimeType || "application/octet-stream",
    "Content-Length":String(end-start+1),
    "Accept-Ranges":"bytes",
    "Cache-Control":"no-store",
    "X-GX-Reconstructed":"1",
    "X-GX-Original-SHA256":entry.sha256
  });
  if (range) headers.set("Content-Range","bytes "+start+"-"+end+"/"+size);
  if (request.method === "HEAD") return new Response(null,{status:range?206:200,headers});
  const stream = new ReadableStream({
    async start(controller) {
      try {
        let offset = 0;
        for (const chunk of entry.chunks) {
          const chunkStart = offset, chunkEnd = offset + chunk.size - 1;
          offset += chunk.size;
          if (chunkEnd < start || chunkStart > end) continue;
          const bytes = await verifiedChunk(chunk);
          const from = Math.max(0,start-chunkStart);
          const to = Math.min(chunk.size,end-chunkStart+1);
          controller.enqueue(bytes.slice(from,to));
        }
        controller.close();
      } catch (error) { controller.error(error); }
    }
  });
  return new Response(stream,{status:range?206:200,headers});
}

self.addEventListener("fetch", event => {
  const request = event.request;
  if (request.method !== "GET" && request.method !== "HEAD") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin || !url.pathname.startsWith(BASE.pathname)) return;
  let relative;
  try { relative = decodeURIComponent(url.pathname.slice(BASE.pathname.length)); } catch { return; }
  event.respondWith((async () => {
    try {
      if (!fileMap) await loadManifest();
      const entry = fileMap[relative];
      if (!entry) return fetch(request);
      return await serveFile(request,entry);
    } catch (error) {
      return new Response("GX game file reconstruction failed: "+(error?.message||error),{
        status:502,headers:{"Content-Type":"text/plain; charset=utf-8","Cache-Control":"no-store"}
      });
    }
  })());
});
