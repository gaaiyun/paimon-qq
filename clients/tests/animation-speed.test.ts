import { describe, expect, it } from "vitest";
import { animationFrameRate, normalizeAnimationSpeed } from "../src/services/animationSpeed";
import rinManifest from "../public/skins/rin-hsr/manifest.json";

describe("animation speed", () => {
  it("applies the selected multiplier to every animation fps", () => {
    expect(animationFrameRate(8, 0.5)).toBe(4);
    expect(animationFrameRate(8, 1)).toBe(8);
    expect(animationFrameRate(8, 2)).toBe(16);
  });

  it("clamps persisted or malformed values to the supported range", () => {
    expect(normalizeAnimationSpeed(0.1)).toBe(0.5);
    expect(normalizeAnimationSpeed(3)).toBe(2);
    expect(normalizeAnimationSpeed(Number.NaN)).toBe(1);
  });

  it("keeps Rin's base animation cycles readable", () => {
    const minimumCycleSeconds: Record<string, number> = {
      idle: 1,
      listening: 0.75,
      thinking: 1,
      speaking: 0.5,
      dragging: 0.625,
      working: 0.75,
      waiting: 1,
      failed: 1,
      review: 1,
    };

    for (const [state, animation] of Object.entries(rinManifest.animations)) {
      expect(
        animation.frames / animation.fps,
        `${state} should not cycle too quickly`,
      ).toBeGreaterThanOrEqual(minimumCycleSeconds[state]);
    }
  });
});
