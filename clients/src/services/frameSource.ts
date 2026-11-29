import type { SkinFrameSource, SkinManifest } from "../types/skin";

export interface ResolvedFrameSource {
  root: string;
  extension: "png" | "webp";
}

export function selectFrameSource(
  frameSources: readonly SkinFrameSource[] | undefined,
  devicePixelRatio: number,
  userScale: number,
  displayScaleMultiplier = 1,
): SkinFrameSource | undefined {
  const sources = frameSources
    ?.filter((source) => Number.isFinite(source.scale) && source.scale > 0 && source.root.length > 0)
    .sort((left, right) => left.scale - right.scale);

  if (!sources?.length) return undefined;

  const requiredScale = devicePixelRatio * userScale * displayScaleMultiplier;
  return sources.find((source) => source.scale >= requiredScale) ?? sources[sources.length - 1];
}

export function resolveFramesRoot(
  manifest: SkinManifest,
  devicePixelRatio: number,
  userScale: number,
): string | undefined {
  return resolveFrameSource(manifest, devicePixelRatio, userScale)?.root;
}

export function resolveFrameSource(
  manifest: SkinManifest,
  devicePixelRatio: number,
  userScale: number,
): ResolvedFrameSource | undefined {
  const selected = selectFrameSource(
    manifest.frameSources,
    devicePixelRatio,
    userScale,
    manifest.displayScaleMultiplier,
  );
  if (selected) {
    return { root: selected.root, extension: selected.extension ?? "png" };
  }
  if (manifest.framesRoot) {
    return { root: manifest.framesRoot, extension: "png" };
  }
  return undefined;
}
