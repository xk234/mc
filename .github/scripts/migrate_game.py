#!/usr/bin/env python3
"""Import only source/game into this repository, chunking oversized files for Pages."""
from __future__ import annotations
import argparse, hashlib, json, mimetypes, os, shutil, subprocess
from pathlib import Path

CHUNK_LIMIT = 24_000_000
BATCH_LIMIT = 350_000_000
SOURCE = Path("source/game")
DEST = Path("game")
CHUNK_ROOT = DEST / ".gx-chunks"

def run(*args: str) -> str:
    p = subprocess.run(args, check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return p.stdout.strip()

def commit_and_push(branch: str, message: str) -> None:
    changed = subprocess.run(["git", "diff", "--cached", "--quiet"])
    if changed.returncode == 0:
        return
    run("git", "commit", "-m", message)
    run("git", "push", "origin", f"HEAD:refs/heads/{branch}")

def html_bootstrap() -> str:
    return """<!doctype html>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Preparing game…</title>
<style>html,body{height:100%;margin:0;background:#090d16;color:#e8edf7;font:15px system-ui}main{min-height:100%;display:grid;place-content:center;text-align:center;padding:24px;box-sizing:border-box}small{color:#9aa8bf}</style>
<main><div><h2>Preparing game files…</h2><p>The game file service is starting.</p></div></main>
<script src="/game/gx-register.js"></script>
"""

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--branch", required=True)
    args = ap.parse_args()
    if not SOURCE.is_dir():
        raise SystemExit("Source checkout does not contain source/game.")
    DEST.mkdir(parents=True, exist_ok=True)
    CHUNK_ROOT.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in SOURCE.rglob("*") if p.is_file() or p.is_symlink())
    manifest = {"format":"gx-game-chunk-map-v1","version":1,"chunkLimit":CHUNK_LIMIT,
                "sourceRepository":"xclounkit234x/-.-","sourcePath":"game/","files":{}}
    staged_bytes = copied_files = chunked_files = total_source_bytes = 0

    for src in files:
        rel = src.relative_to(SOURCE).as_posix()
        dst = DEST / Path(rel)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_symlink():
            os.symlink(os.readlink(src), dst)
            run("git", "add", "-f", "--", str(dst))
            copied_files += 1
            continue

        size = src.stat().st_size
        total_source_bytes += size
        if size <= CHUNK_LIMIT:
            shutil.copy2(src, dst)
            run("git", "add", "-f", "--", str(dst))
            copied_files += 1
            staged_bytes += size
        else:
            key = hashlib.sha256(rel.encode("utf-8")).hexdigest()[:24]
            out_dir = CHUNK_ROOT / key
            out_dir.mkdir(parents=True, exist_ok=True)
            whole_hash = hashlib.sha256()
            chunks = []
            with src.open("rb") as inp:
                index = 0
                while True:
                    block = inp.read(CHUNK_LIMIT)
                    if not block:
                        break
                    index += 1
                    whole_hash.update(block)
                    chunk_hash = hashlib.sha256(block).hexdigest()
                    name = f"chunk-{index:05d}.bin"
                    with (out_dir / name).open("wb") as out:
                        out.write(block)
                    chunks.append({"url":f"/game/.gx-chunks/{key}/{name}","size":len(block),"sha256":chunk_hash})
            mime = mimetypes.guess_type(rel)[0] or "application/octet-stream"
            manifest["files"][rel] = {"size":size,"mimeType":mime,"sha256":whole_hash.hexdigest(),"chunks":chunks}
            run("git", "add", "-f", "--", str(out_dir))
            if Path(rel).suffix.lower() in (".html", ".htm"):
                dst.write_text(html_bootstrap(), encoding="utf-8")
                run("git", "add", "-f", "--", str(dst))
            chunked_files += 1
            staged_bytes += size

        if Path(rel).suffix.lower() in (".html", ".htm") and size <= CHUNK_LIMIT:
            original = dst.read_text(encoding="utf-8", errors="replace")
            tag = '<script src="/game/gx-register.js"></script>'
            if tag not in original:
                import re
                match = re.search(r"<!doctype[^>]*>", original, flags=re.IGNORECASE)
                if match:
                    original = original[:match.end()] + "\n" + tag + original[match.end():]
                else:
                    original = tag + "\n" + original
                dst.write_text(original, encoding="utf-8")
                run("git", "add", "-f", "--", str(dst))

        if staged_bytes >= BATCH_LIMIT:
            commit_and_push(args.branch, f"Import game assets batch ({copied_files} regular, {chunked_files} chunked)")
            staged_bytes = 0

    manifest_path = CHUNK_ROOT / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, separators=(",",":"), ensure_ascii=False), encoding="utf-8")
    (DEST / "sw.js").write_text(SERVICE_WORKER, encoding="utf-8")
    (DEST / "gx-register.js").write_text(REGISTER_SCRIPT, encoding="utf-8")
    run("git", "add", "-f", "--", str(manifest_path), str(DEST / "sw.js"), str(DEST / "gx-register.js"))
    commit_and_push(args.branch, "Add game chunk manifest and transparent service worker")
    print(json.dumps({"status":"complete","files":len(files),"regularFiles":copied_files,
        "chunkedFiles":chunked_files,"sourceBytes":total_source_bytes,"chunkLimit":CHUNK_LIMIT,
        "manifestEntries":len(manifest["files"]),"branch":args.branch}, indent=2))


REGISTER_SCRIPT = r'''/* Register the GX game worker before project scripts and assets load. */
(async () => {
  if (!("serviceWorker" in navigator) || navigator.serviceWorker.controller) return;
  try {
    await navigator.serviceWorker.register("/game/sw.js", { scope: "/game/" });
    await navigator.serviceWorker.ready;
    if (navigator.serviceWorker.controller) {
      location.reload();
      return;
    }
    await new Promise((resolve, reject) => {
      const timeout = setTimeout(() => reject(new Error("GX game worker activation timed out")), 30000);
      navigator.serviceWorker.addEventListener("controllerchange", () => {
        clearTimeout(timeout);
        resolve();
      }, { once: true });
    });
    location.reload();
  } catch (error) {
    console.error("[GX] Could not activate game file service worker:", error);
  }
})();
'''

SERVICE_WORKER = r'''/* GX game file service worker: transparent reconstruction for chunked /game files. */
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
'''
if __name__ == "__main__":
    main()
