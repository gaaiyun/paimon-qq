import { describe, expect, it } from "vitest";
import serviceWorkerSource from "../public/sw.js?raw";

describe("service worker offline fallbacks", () => {
  it("only falls back to the app shell for navigation requests", () => {
    expect(serviceWorkerSource).toContain('event.request.mode === "navigate"');
    expect(serviceWorkerSource).toContain("return Response.error()");
    expect(serviceWorkerSource).not.toContain('cached ?? caches.match("/")');
  });

  it("pre-caches the real first idle frame declared by each skin manifest", () => {
    expect(serviceWorkerSource).toContain("precacheFrameEntries(cache)");
    expect(serviceWorkerSource).toContain("manifest.framesRoot");
    expect(serviceWorkerSource).toContain("idle.frameSet");
  });
});
