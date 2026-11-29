const CACHE_PREFIX = "hermes-companion-";
const CACHE_NAME = "hermes-companion-v34";
const APP_SHELL = [
  "/",
  "/manifest.webmanifest",
  "/character-packs/index.json",
  "/skins/index.json",
  "/skins/paimon/manifest.json",
  "/sprites/paimon/spritesheet.webp",
  "/skins/chiaki/manifest.json",
  "/sprites/chiaki/spritesheet.webp",
  "/skins/setsuna/manifest.json",
  "/sprites/setsuna/spritesheet.webp",
  "/skins/setsuna-winter/manifest.json",
  "/sprites/setsuna-winter/spritesheet.webp",
  "/skins/rin-hsr/manifest.json",
  "/sprites/rin-hsr/spritesheet.webp",
  "/skins/asuka-eva2/manifest.json",
  "/sprites/asuka-eva2/spritesheet.webp",
  "/skins/asuka-casual/manifest.json",
  "/sprites/asuka-casual/spritesheet.webp",
  "/icons/paimon-128.png",
  "/icons/paimon-256.png",
  "/mediapipe/NOTICE.txt",
  "/mediapipe/models/face_landmarker.task",
  "/mediapipe/wasm/vision_wasm_internal.js",
  "/mediapipe/wasm/vision_wasm_internal.wasm",
  "/mediapipe/wasm/vision_wasm_nosimd_internal.js",
  "/mediapipe/wasm/vision_wasm_nosimd_internal.wasm",
];

async function precacheFrameEntries(cache) {
  const manifestUrls = APP_SHELL.filter((path) => path.startsWith("/skins/") && path.endsWith("/manifest.json"));
  await Promise.allSettled(manifestUrls.map(async (manifestUrl) => {
    const response = await cache.match(manifestUrl);
    if (!response) return;
    const manifest = await response.json();
    const idle = manifest.idleCycle?.[0] ?? manifest.animations?.idle;
    if (!manifest.framesRoot || !idle?.frameSet) return;
    await cache.add(`${manifest.framesRoot}/${idle.frameSet}/00.png`);
  }));
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then(async (cache) => {
        await cache.add("/");
        await Promise.allSettled(
          APP_SHELL.filter((path) => path !== "/").map((path) => cache.add(path)),
        );
        await precacheFrameEntries(cache);
      })
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys
          .filter((key) => key.startsWith(CACHE_PREFIX) && key !== CACHE_NAME)
          .map((key) => caches.delete(key)),
      ))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin || url.pathname.startsWith("/api/")) return;

  event.respondWith(
    fetch(event.request)
      .then((response) => {
        if (response.ok) {
          const clone = response.clone();
          void caches.open(CACHE_NAME).then((cache) => cache.put(event.request, clone));
        }
        return response;
      })
      .catch(async () => {
        const cached = await caches.match(event.request);
        if (cached) return cached;
        if (event.request.mode === "navigate") return caches.match("/");
        return Response.error();
      }),
  );
});
