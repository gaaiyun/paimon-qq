export function normalizeAnimationSpeed(value: number): number {
  if (!Number.isFinite(value)) return 1;
  return Math.min(2, Math.max(0.5, value));
}

export function animationFrameRate(baseFps: number | undefined, speed: number): number {
  return Math.max(1, (baseFps ?? 5) * normalizeAnimationSpeed(speed));
}
