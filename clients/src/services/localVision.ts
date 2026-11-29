import type { FaceLandmarkerResult } from "@mediapipe/tasks-vision";

export type LocalVisionEventType =
  | "face-entered"
  | "face-left"
  | "smile"
  | "blink"
  | "speaking";

export interface LocalVisionObservation {
  facePresent: boolean;
  smile: number;
  blink: number;
  mouthOpen: number;
}

export interface LocalVisionEvent {
  type: LocalVisionEventType;
  label: string;
  hermesRelevant: boolean;
  observedAt: number;
}

export interface LocalVisionAnalyzer {
  analyze(video: HTMLVideoElement, timestampMs: number): LocalVisionObservation;
  close(): void;
}

export function isHermesKeyframeDue(
  lastCaptureAt: number,
  now: number,
  intervalMs: number,
): boolean {
  return now - lastCaptureAt >= intervalMs;
}

const EMPTY_OBSERVATION: LocalVisionObservation = {
  facePresent: false,
  smile: 0,
  blink: 0,
  mouthOpen: 0,
};

function categoryScore(result: FaceLandmarkerResult, names: string[]): number {
  const categories = result.faceBlendshapes[0]?.categories ?? [];
  const scores = names.map((name) =>
    categories.find((category) => category.categoryName === name)?.score ?? 0
  );
  return scores.reduce((total, score) => total + score, 0) / Math.max(1, scores.length);
}

export function summarizeFaceLandmarkerResult(
  result: FaceLandmarkerResult,
): LocalVisionObservation {
  if (result.faceLandmarks.length === 0) return EMPTY_OBSERVATION;
  return {
    facePresent: true,
    smile: categoryScore(result, ["mouthSmileLeft", "mouthSmileRight"]),
    blink: categoryScore(result, ["eyeBlinkLeft", "eyeBlinkRight"]),
    mouthOpen: categoryScore(result, ["jawOpen"]),
  };
}

interface TriggerState {
  active: boolean;
  stableFrames: number;
  lastEmittedAt: number;
}

function updateTrigger(
  state: TriggerState,
  score: number,
  enterThreshold: number,
  exitThreshold: number,
  stableFrames: number,
  cooldownMs: number,
  now: number,
): boolean {
  if (state.active) {
    if (score <= exitThreshold) state.active = false;
    state.stableFrames = 0;
    return false;
  }
  if (score < enterThreshold) {
    state.stableFrames = 0;
    return false;
  }
  state.stableFrames += 1;
  if (state.stableFrames < stableFrames || now - state.lastEmittedAt < cooldownMs) return false;
  state.active = true;
  state.stableFrames = 0;
  state.lastEmittedAt = now;
  return true;
}

export class LocalVisionTracker {
  private facePresent = false;
  private presentFrames = 0;
  private absentFrames = 0;
  private readonly smile: TriggerState = { active: false, stableFrames: 0, lastEmittedAt: -Infinity };
  private readonly blink: TriggerState = { active: false, stableFrames: 0, lastEmittedAt: -Infinity };
  private readonly speaking: TriggerState = { active: false, stableFrames: 0, lastEmittedAt: -Infinity };

  update(observation: LocalVisionObservation, now = Date.now()): LocalVisionEvent | null {
    if (observation.facePresent) {
      this.presentFrames += 1;
      this.absentFrames = 0;
      if (!this.facePresent && this.presentFrames >= 2) {
        this.facePresent = true;
        return { type: "face-entered", label: "看到你了", hermesRelevant: true, observedAt: now };
      }
    } else {
      this.presentFrames = 0;
      this.absentFrames += 1;
      if (this.facePresent && this.absentFrames >= 5) {
        this.facePresent = false;
        return { type: "face-left", label: "暂时离开了画面", hermesRelevant: true, observedAt: now };
      }
      return null;
    }

    if (!this.facePresent) return null;
    if (updateTrigger(this.smile, observation.smile, 0.55, 0.3, 2, 8_000, now)) {
      return { type: "smile", label: "注意到你在笑", hermesRelevant: true, observedAt: now };
    }
    if (updateTrigger(this.blink, observation.blink, 0.68, 0.3, 1, 1_500, now)) {
      return { type: "blink", label: "眨眼回应", hermesRelevant: false, observedAt: now };
    }
    if (updateTrigger(this.speaking, observation.mouthOpen, 0.52, 0.3, 2, 4_000, now)) {
      return { type: "speaking", label: "正在听你说话", hermesRelevant: false, observedAt: now };
    }
    return null;
  }
}

async function createLandmarker(delegate: "CPU" | "GPU") {
  const { FaceLandmarker, FilesetResolver } = await import("@mediapipe/tasks-vision");
  const fileset = await FilesetResolver.forVisionTasks("/mediapipe/wasm");
  return FaceLandmarker.createFromOptions(fileset, {
    baseOptions: {
      modelAssetPath: "/mediapipe/models/face_landmarker.task",
      delegate,
    },
    runningMode: "VIDEO",
    numFaces: 1,
    minFaceDetectionConfidence: 0.55,
    minFacePresenceConfidence: 0.55,
    minTrackingConfidence: 0.5,
    outputFaceBlendshapes: true,
    outputFacialTransformationMatrixes: false,
  });
}

export function preferredVisionDelegates(userAgent: string): Array<"CPU" | "GPU"> {
  // MediaPipe's mobile WebView GPU graph may initialize successfully and then
  // produce a NaN ROI. CPU is stable enough for the 5 FPS local event loop.
  return /Android|iPhone|iPad|Mobile/i.test(userAgent)
    ? ["CPU"]
    : ["GPU", "CPU"];
}

export async function createLocalVisionAnalyzer(
  userAgent = typeof navigator === "undefined" ? "" : navigator.userAgent,
): Promise<LocalVisionAnalyzer> {
  let landmarker: Awaited<ReturnType<typeof createLandmarker>> | null = null;
  let lastTimestampMs = -Infinity;
  let lastError: unknown;
  for (const delegate of preferredVisionDelegates(userAgent)) {
    try {
      landmarker = await createLandmarker(delegate);
      break;
    } catch (error) {
      lastError = error;
    }
  }
  if (!landmarker) throw lastError ?? new Error("无法加载设备端视觉模型");
  const activeLandmarker = landmarker;
  return {
    analyze(video, timestampMs) {
      if (
        video.readyState < HTMLMediaElement.HAVE_CURRENT_DATA
        || video.videoWidth <= 0
        || video.videoHeight <= 0
        || !Number.isFinite(timestampMs)
      ) {
        return EMPTY_OBSERVATION;
      }
      const monotonicTimestamp = Math.max(timestampMs, lastTimestampMs + 0.01);
      lastTimestampMs = monotonicTimestamp;
      return summarizeFaceLandmarkerResult(
        activeLandmarker.detectForVideo(video, monotonicTimestamp),
      );
    },
    close() {
      activeLandmarker.close();
    },
  };
}
