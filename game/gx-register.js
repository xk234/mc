/* Register the GX game worker before project scripts and assets load. */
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
