import { afterEach, describe, expect, it, vi } from "vitest";
import { loadCharacterPackCatalog } from "../src/services/characterPackService";
import { loadSkinCatalog } from "../src/services/skinService";

function jsonResponse(value: unknown): Response {
  return new Response(JSON.stringify(value), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => vi.unstubAllGlobals());

describe("runtime character asset boundary", () => {
  it("filters catalog entries whose private preview asset is absent", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/skins/index.json") {
        return jsonResponse({ skins: [
          { id: "paimon", displayName: "Paimon", manifest: "/skins/paimon.json", preview: "/paimon.webp" },
          { id: "private", displayName: "Private", manifest: "/skins/private.json", preview: "/missing.webp" },
        ] });
      }
      if (url.endsWith(".json")) return jsonResponse({ schemaVersion: 1 });
      if (url === "/paimon.webp") {
        return new Response(new Uint8Array([1]), { status: 200, headers: { "Content-Type": "image/webp" } });
      }
      return new Response("missing", { status: 404, headers: { "Content-Type": "text/plain" } });
    }));

    await expect(loadSkinCatalog()).resolves.toMatchObject([{ id: "paimon" }]);
  });

  it("removes character packs whose local skin assets are unavailable", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/character-packs/index.json") {
        return jsonResponse({
          schemaVersion: 1,
          defaultPackId: "private",
          themes: [],
          voiceProfiles: [],
          packs: [
            { id: "private", enabled: true, binding: { skinId: "private" } },
            { id: "paimon", enabled: true, binding: { skinId: "paimon" } },
          ],
        });
      }
      if (url === "/skins/index.json") {
        return jsonResponse({ skins: [
          { id: "paimon", displayName: "Paimon", manifest: "/skins/paimon.json", preview: "/paimon.webp" },
          { id: "private", displayName: "Private", manifest: "/skins/private.json", preview: "/private.webp" },
        ] });
      }
      if (url.endsWith(".json")) return jsonResponse({ schemaVersion: 1 });
      if (url === "/paimon.webp") {
        return new Response(new Uint8Array([1]), { status: 200, headers: { "Content-Type": "image/webp" } });
      }
      return new Response("missing", { status: 404, headers: { "Content-Type": "text/plain" } });
    }));

    const catalog = await loadCharacterPackCatalog();
    expect(catalog.defaultPackId).toBe("paimon");
    expect(catalog.packs.map((pack) => pack.id)).toEqual(["paimon"]);
  });
});
