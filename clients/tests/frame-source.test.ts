import { describe, expect, it } from "vitest";
import { resolveFrameSource, resolveFramesRoot, selectFrameSource } from "../src/services/frameSource";
import type { SkinManifest } from "../src/types/skin";

const sources = [
  { scale: 3, root: "/frames-3x", extension: "webp" as const },
  { scale: 1, root: "/frames-1x" },
  { scale: 2, root: "/frames-2x" },
];

describe("skin frame source selection", () => {
  it("selects the smallest source that meets the combined scale", () => {
    expect(selectFrameSource(sources, 2, 0.75, 1)?.root).toBe("/frames-2x");
    expect(selectFrameSource(sources, 2, 0.75, 2)?.root).toBe("/frames-3x");
  });

  it("uses a source whose scale exactly matches the requirement", () => {
    expect(selectFrameSource(sources, 2, 1, 1)?.root).toBe("/frames-2x");
  });

  it("uses the lowest source when it already exceeds the requirement", () => {
    expect(selectFrameSource(sources, 1, 0.5, 1)?.root).toBe("/frames-1x");
  });

  it("caps selection at the highest available source", () => {
    expect(selectFrameSource(sources, 3, 2, 1.5)?.root).toBe("/frames-3x");
  });

  it("does not mutate manifest source order while selecting", () => {
    const originalOrder = sources.map((source) => source.scale);
    selectFrameSource(sources, 1, 1.5);
    expect(sources.map((source) => source.scale)).toEqual(originalOrder);
  });

  it("falls back to the legacy framesRoot when no source tiers exist", () => {
    const manifest = {
      framesRoot: "/legacy-frames",
    } as SkinManifest;

    expect(resolveFramesRoot(manifest, 3, 2)).toBe("/legacy-frames");
    expect(resolveFrameSource(manifest, 3, 2)?.extension).toBe("png");
  });

  it("prefers a matching source tier over the legacy framesRoot", () => {
    const manifest = {
      framesRoot: "/legacy-frames",
      frameSources: sources,
      displayScaleMultiplier: 2,
    } as SkinManifest;

    expect(resolveFramesRoot(manifest, 1, 0.75)).toBe("/frames-2x");
  });

  it("returns the selected tier extension for frame URL construction", () => {
    const manifest = {
      frameSources: sources,
    } as SkinManifest;

    expect(resolveFrameSource(manifest, 3, 1)).toEqual({
      root: "/frames-3x",
      extension: "webp",
    });
  });
});
