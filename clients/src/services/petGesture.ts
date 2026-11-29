export interface Point {
  x: number;
  y: number;
}

export function pointDistance(left: Point, right: Point): number {
  return Math.hypot(right.x - left.x, right.y - left.y);
}

export function clampPetScale(value: number): number {
  return Math.min(2, Math.max(0.5, Math.round(value * 20) / 20));
}

export function clampPetOffset(
  offset: Point,
  petWidth: number,
  petHeight: number,
  viewportWidth: number,
  viewportHeight: number,
): Point {
  const horizontal = Math.max(0, (viewportWidth - petWidth) / 2 - 8);
  const baseTop = viewportHeight - 60 - petHeight;
  const minY = Math.min(0, 8 - baseTop);
  const maxY = Math.max(0, 52);
  return {
    x: Math.min(horizontal, Math.max(-horizontal, offset.x)),
    y: Math.min(maxY, Math.max(minY, offset.y)),
  };
}
