import { describe, expect, it } from "vitest";
import { clampPetOffset, clampPetScale, pointDistance } from "../src/services/petGesture";

describe("pet touch gestures", () => {
  it("clamps pinch zoom to the supported high-resolution range", () => {
    expect(clampPetScale(0.1)).toBe(0.5);
    expect(clampPetScale(1.237)).toBe(1.25);
    expect(clampPetScale(4)).toBe(2);
  });

  it("measures pinch distance and keeps the pet on screen", () => {
    expect(pointDistance({ x: 0, y: 0 }, { x: 3, y: 4 })).toBe(5);
    expect(clampPetOffset({ x: 999, y: -999 }, 192, 208, 390, 844))
      .toEqual({ x: 91, y: -568 });
  });
});
