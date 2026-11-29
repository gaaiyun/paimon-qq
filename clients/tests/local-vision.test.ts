import { describe, expect, it } from "vitest";
import {
  isHermesKeyframeDue,
  LocalVisionTracker,
  preferredVisionDelegates,
  type LocalVisionObservation,
} from "../src/services/localVision";

const absent: LocalVisionObservation = { facePresent: false, smile: 0, blink: 0, mouthOpen: 0 };
const neutral: LocalVisionObservation = { facePresent: true, smile: 0.1, blink: 0.05, mouthOpen: 0.05 };

describe("local vision event tracker", () => {
  it("uses the stable CPU delegate in mobile WebViews", () => {
    expect(preferredVisionDelegates("Mozilla/5.0 (Linux; Android 16) Mobile")).toEqual(["CPU"]);
    expect(preferredVisionDelegates("Mozilla/5.0 (Windows NT 10.0) Chrome/140")).toEqual(["GPU", "CPU"]);
  });

  it("applies the selected short, balanced, or long keyframe interval", () => {
    expect(isHermesKeyframeDue(1_000, 30_999, 30_000)).toBe(false);
    expect(isHermesKeyframeDue(1_000, 31_000, 30_000)).toBe(true);
    expect(isHermesKeyframeDue(1_000, 61_000, 60_000)).toBe(true);
    expect(isHermesKeyframeDue(1_000, 181_000, 180_000)).toBe(true);
  });

  it("requires stable presence and absence before emitting", () => {
    const tracker = new LocalVisionTracker();
    expect(tracker.update(neutral, 0)).toBeNull();
    expect(tracker.update(neutral, 200)?.type).toBe("face-entered");
    for (let index = 0; index < 4; index += 1) expect(tracker.update(absent, 400 + index * 200)).toBeNull();
    expect(tracker.update(absent, 1_200)?.type).toBe("face-left");
  });

  it("debounces smile events and marks only meaningful scene events for Hermes", () => {
    const tracker = new LocalVisionTracker();
    tracker.update(neutral, 0);
    tracker.update(neutral, 200);
    const smile = { ...neutral, smile: 0.8 };
    expect(tracker.update(smile, 400)).toBeNull();
    expect(tracker.update(smile, 600)).toMatchObject({ type: "smile", hermesRelevant: true });
    expect(tracker.update(smile, 800)).toBeNull();
    tracker.update(neutral, 1_000);
    expect(tracker.update(smile, 2_000)).toBeNull();
    expect(tracker.update(smile, 2_200)).toBeNull();
    tracker.update(neutral, 9_000);
    expect(tracker.update(smile, 9_200)).toBeNull();
    expect(tracker.update(smile, 9_400)?.type).toBe("smile");
  });

  it("keeps blink and visible speaking reactions local", () => {
    const tracker = new LocalVisionTracker();
    tracker.update(neutral, 0);
    tracker.update(neutral, 200);
    expect(tracker.update({ ...neutral, blink: 0.9 }, 400)).toMatchObject({
      type: "blink",
      hermesRelevant: false,
    });
    tracker.update(neutral, 600);
    expect(tracker.update({ ...neutral, mouthOpen: 0.8 }, 800)).toBeNull();
    expect(tracker.update({ ...neutral, mouthOpen: 0.8 }, 1_000)).toMatchObject({
      type: "speaking",
      hermesRelevant: false,
    });
  });
});
