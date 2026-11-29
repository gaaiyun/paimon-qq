import type { PetState } from "./pet";

export interface SkinAnimation {
  row: number;
  frames: number;
  fps?: number;
  frameSet?: string;
}

export interface SkinFrameSource {
  scale: number;
  root: string;
  extension?: "png" | "webp";
}

export interface SkinManifest {
  schemaVersion: 1;
  id: string;
  displayName: string;
  version: string;
  spritesheet: string;
  frameWidth: number;
  frameHeight: number;
  columns: number;
  rows: number;
  defaultScale: number;
  displayScaleMultiplier?: number;
  /** Adds a small CSS-level pose accent when source-frame movement is too subtle after downscaling. */
  motionEmphasis?: number;
  imageRendering?: "auto" | "pixelated";
  framesRoot?: string;
  frameSources?: SkinFrameSource[];
  animations: Record<PetState, SkinAnimation>;
  idleCycle?: SkinAnimation[];
}

export interface SkinCatalogEntry {
  id: string;
  displayName: string;
  manifest: string;
  preview?: string;
}
