import type { SkinCatalogEntry, SkinManifest } from "../types/skin";

async function resourceMatches(url: string, contentTypePrefix: string): Promise<boolean> {
  const request = async (method: "HEAD" | "GET") => {
    const response = await fetch(url, { method, cache: "no-cache" });
    if (!response.ok) return false;
    const contentType = response.headers.get("content-type")?.toLowerCase() ?? "";
    if (method === "GET") void response.body?.cancel().catch(() => undefined);
    return contentType.startsWith(contentTypePrefix);
  };
  try {
    if (await request("HEAD")) return true;
  } catch {
    // Capacitor and custom schemes may not implement HEAD consistently.
  }
  try {
    return await request("GET");
  } catch {
    return false;
  }
}

async function skinAssetsAvailable(entry: SkinCatalogEntry): Promise<boolean> {
  if (!await resourceMatches(entry.manifest, "application/json")) return false;
  return !entry.preview || resourceMatches(entry.preview, "image/");
}

export async function loadSkinCatalog(
  options: { availableOnly?: boolean } = {},
): Promise<SkinCatalogEntry[]> {
  const response = await fetch("/skins/index.json", { cache: "no-cache" });
  if (!response.ok) throw new Error(`皮肤目录加载失败：HTTP ${response.status}`);
  const body = await response.json() as { skins?: SkinCatalogEntry[] };
  const catalog = Array.isArray(body.skins) ? body.skins : [];
  if (options.availableOnly === false) return catalog;
  const availability = await Promise.all(catalog.map(skinAssetsAvailable));
  return catalog.filter((_, index) => availability[index]);
}

export async function loadSkinManifest(skinId: string): Promise<SkinManifest> {
  const catalog = await loadSkinCatalog();
  const entry = catalog.find((skin) => skin.id === skinId);
  if (!entry) throw new Error(`角色皮肤不存在或尚未启用：${skinId}`);
  const response = await fetch(entry.manifest, { cache: "no-cache" });
  if (!response.ok) throw new Error(`皮肤清单加载失败：HTTP ${response.status}`);
  return await response.json() as SkinManifest;
}
