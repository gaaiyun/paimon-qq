import { useEffect, useRef, useState } from "react";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { invoke } from "@tauri-apps/api/core";
import { usePetStore } from "./stores/petStore";
import { useSettingsStore } from "./stores/settingsStore";
import { useSkin } from "./hooks/useSkin";
import type { PetState } from "./types/pet";
import type { SkinManifest } from "./types/skin";
import { isTauriRuntime } from "./platform/runtime";
import { animationFrameRate, normalizeAnimationSpeed } from "./services/animationSpeed";
import { resolveFrameSource } from "./services/frameSource";
import {
    clampPetOffset,
    clampPetScale,
    pointDistance,
    type Point,
} from "./services/petGesture";

const DEFAULT_SKIN: SkinManifest = {
    schemaVersion: 1,
    id: "paimon",
    displayName: "科研派蒙（Codex 同款）",
    version: "2.0.0",
    spritesheet: "/sprites/paimon/spritesheet.webp",
    frameWidth: 192,
    frameHeight: 208,
    columns: 8,
    rows: 9,
    defaultScale: 0.7,
    imageRendering: "auto",
    framesRoot: "/sprites/paimon/frames",
    animations: {
        idle: { row: 0, frames: 6, fps: 5, frameSet: "idle" },
        listening: { row: 6, frames: 6, fps: 6, frameSet: "waiting" },
        thinking: { row: 8, frames: 6, fps: 5, frameSet: "review" },
        speaking: { row: 3, frames: 4, fps: 7, frameSet: "waving" },
        dragging: { row: 4, frames: 5, fps: 6, frameSet: "jumping" },
        working: { row: 7, frames: 6, fps: 8, frameSet: "running" },
        waiting: { row: 6, frames: 6, fps: 5, frameSet: "waiting" },
        failed: { row: 5, frames: 8, fps: 5, frameSet: "failed" },
        review: { row: 8, frames: 6, fps: 5, frameSet: "review" },
    },
};

interface PhaserWrapperProps {
    onClick: () => void;
    clickThrough: boolean;
    appearanceError?: string | null;
}

function PhaserWrapper({ onClick, clickThrough, appearanceError }: PhaserWrapperProps) {
    const petState = usePetStore((s) => s.state);
    const setPetState = usePetStore((s) => s.setState);
    const scale = useSettingsStore((s) => s.settings.pet.scale);
    const mobileOffsetX = useSettingsStore((s) => s.settings.pet.mobileOffsetX);
    const mobileOffsetY = useSettingsStore((s) => s.settings.pet.mobileOffsetY);
    const updatePetSettings = useSettingsStore((s) => s.updatePetSettings);
    const animationSpeed = useSettingsStore((s) => s.settings.pet.animationSpeed);
    const skinId = useSettingsStore((s) => s.settings.pet.skinId);
    const { skin, error: skinError } = useSkin(skinId);
    const [frame, setFrame] = useState(0);
    const [idleAnimationIndex, setIdleAnimationIndex] = useState(0);
    const [isDragging, setIsDragging] = useState(false);
    const [gestureScale, setGestureScale] = useState<number | null>(null);
    const [gestureOffset, setGestureOffset] = useState<Point | null>(null);
    const gestureScaleRef = useRef<number | null>(null);
    const gestureOffsetRef = useRef<Point | null>(null);
    const gestureActiveRef = useRef(false);
    const dragStateRef = useRef<PetState>("idle");
    const pointerStartRef = useRef<{ x: number; y: number } | null>(null);
    const pointerPositionsRef = useRef(new Map<number, Point>());
    const gestureStartOffsetRef = useRef<Point>({ x: 0, y: 0 });
    const pinchStartRef = useRef<{ distance: number; scale: number } | null>(null);
    const didDragRef = useRef(false);
    const petRef = useRef<HTMLDivElement>(null);
    const clickThroughRef = useRef(clickThrough);
    const hoverPollRef = useRef<ReturnType<typeof setInterval>>(undefined);

    clickThroughRef.current = clickThrough;

    const activeSkin = skin ?? DEFAULT_SKIN;
    const skinReady = skin !== null;
    const frameWidth = activeSkin.frameWidth;
    const frameHeight = activeSkin.frameHeight;
    const sheetWidth = activeSkin.frameWidth * activeSkin.columns;
    const sheetHeight = activeSkin.frameHeight * activeSkin.rows;
    const idleAnimations = activeSkin.idleCycle?.length
        ? activeSkin.idleCycle
        : [activeSkin.animations.idle];
    const animation = petState === "idle"
        ? idleAnimations[idleAnimationIndex % idleAnimations.length]
        : activeSkin.animations[petState] ?? activeSkin.animations.idle;
    const speedMultiplier = normalizeAnimationSpeed(animationSpeed);
    const frameRate = animationFrameRate(animation.fps, animationSpeed);
    const effectiveScale = gestureScale ?? scale;
    const displayScale = effectiveScale * (activeSkin.displayScaleMultiplier ?? 1);
    const displayWidth = Math.round(frameWidth * displayScale);
    const displayHeight = Math.round(frameHeight * displayScale);
    const frameSource = resolveFrameSource(activeSkin, window.devicePixelRatio || 1, effectiveScale);
    const frameImage = frameSource && animation.frameSet
        ? `${frameSource.root}/${animation.frameSet}/${String(frame).padStart(2, "0")}.${frameSource.extension}`
        : null;
    const motionPhase = animation.frames > 1 ? frame / animation.frames * Math.PI * 2 : 0;
    const stateMotion = petState === "working" || petState === "dragging"
        ? 3.2
        : petState === "speaking"
            ? 2.4
            : 1.5;
    const motionEmphasis = activeSkin.motionEmphasis ?? 0;
    const frameTransform = motionEmphasis > 0
        ? `translate3d(${Math.sin(motionPhase) * stateMotion * motionEmphasis * 0.45}px, ${Math.cos(motionPhase) * stateMotion * motionEmphasis}px, 0) rotate(${Math.sin(motionPhase) * motionEmphasis * 0.7}deg)`
        : undefined;

    // Pet sprite bounds (centered horizontally, 60px from bottom)
    const petLeft = 150 - displayWidth / 2;
    const petTop = 400 - displayHeight - 60;

    // Hover detection via cursor position polling
    useEffect(() => {
        if (!isTauriRuntime() || !clickThroughRef.current) return;

        hoverPollRef.current = setInterval(async () => {
            if (!clickThroughRef.current) return;
            try {
                const [cx, cy] = await invoke<[number, number]>("get_cursor_pos");
                const overPet =
                    cx >= petLeft && cx <= petLeft + displayWidth &&
                    cy >= petTop && cy <= petTop + displayHeight;
                if (overPet) {
                    await getCurrentWindow().setIgnoreCursorEvents(false);
                } else {
                    await getCurrentWindow().setIgnoreCursorEvents(true);
                }
            } catch {
                // Window might not exist during teardown
            }
        }, 100);

        return () => {
            if (hoverPollRef.current) clearInterval(hoverPollRef.current);
        };
    }, [petLeft, petTop, displayWidth, displayHeight]);

    // Handle click-through mode changes
    useEffect(() => {
        if (!isTauriRuntime()) return;
        const win = getCurrentWindow();
        if (!clickThrough) {
            win.setIgnoreCursorEvents(false).catch(() => {});
        }
    }, [clickThrough]);

    useEffect(() => {
        setFrame(0);
        const interval = window.setInterval(() => {
            setFrame((current) => (current + 1) % animation.frames);
        }, 1000 / frameRate);

        return () => window.clearInterval(interval);
    }, [animation.frames, frameRate, petState, idleAnimationIndex, activeSkin.id]);

    useEffect(() => {
        if (petState !== "idle") return;

        const interval = window.setInterval(() => {
            setIdleAnimationIndex((current) => (current + 1) % idleAnimations.length);
        }, 4200 / speedMultiplier);

        return () => window.clearInterval(interval);
    }, [petState, idleAnimations.length, speedMultiplier]);

    const handlePointerDown = (e: React.PointerEvent) => {
        if (e.button !== 0) return; // Only primary (left) button
        e.stopPropagation();
        dragStateRef.current = petState;
        didDragRef.current = false;
        const point = { x: e.clientX, y: e.clientY };
        gestureActiveRef.current = true;
        pointerPositionsRef.current.set(e.pointerId, point);
        e.currentTarget.setPointerCapture(e.pointerId);
        pointerStartRef.current = point;
        gestureStartOffsetRef.current = gestureOffset ?? {
            x: mobileOffsetX,
            y: mobileOffsetY,
        };
        if (pointerPositionsRef.current.size === 2 && !isTauriRuntime()) {
            const [left, right] = [...pointerPositionsRef.current.values()];
            pinchStartRef.current = {
                distance: Math.max(1, pointDistance(left, right)),
                scale: effectiveScale,
            };
            didDragRef.current = true;
        }
        setIsDragging(true);
        setPetState("dragging");
        if (isTauriRuntime()) {
            void getCurrentWindow().setIgnoreCursorEvents(false);
        }
        // Don't call startDragging() yet — wait for actual mouse movement
    };

    const handlePointerMove = (e: React.PointerEvent) => {
        if (!pointerStartRef.current) return;
        pointerPositionsRef.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
        if (!isTauriRuntime() && pointerPositionsRef.current.size >= 2 && pinchStartRef.current) {
            const [left, right] = [...pointerPositionsRef.current.values()];
            const distance = pointDistance(left, right);
            const nextScale = clampPetScale(
                pinchStartRef.current.scale * distance / pinchStartRef.current.distance,
            );
            gestureScaleRef.current = nextScale;
            setGestureScale(nextScale);
            didDragRef.current = true;
            return;
        }
        const dx = e.clientX - pointerStartRef.current.x;
        const dy = e.clientY - pointerStartRef.current.y;
        if (!didDragRef.current && (Math.abs(dx) > 3 || Math.abs(dy) > 3)) {
            didDragRef.current = true;
            if (isTauriRuntime()) {
                void getCurrentWindow().startDragging();
            }
        }
        if (!isTauriRuntime() && didDragRef.current) {
            const nextOffset = clampPetOffset(
                {
                    x: gestureStartOffsetRef.current.x + dx,
                    y: gestureStartOffsetRef.current.y + dy,
                },
                displayWidth,
                displayHeight,
                window.innerWidth,
                window.innerHeight,
            );
            gestureOffsetRef.current = nextOffset;
            setGestureOffset(nextOffset);
        }
    };

    const stopDrag = (e?: React.PointerEvent) => {
        if (e) pointerPositionsRef.current.delete(e.pointerId);
        if (pointerPositionsRef.current.size > 0 && !isTauriRuntime()) {
            const remaining = [...pointerPositionsRef.current.values()][0];
            pointerStartRef.current = remaining;
            gestureStartOffsetRef.current = gestureOffset ?? {
                x: mobileOffsetX,
                y: mobileOffsetY,
            };
            pinchStartRef.current = null;
            return;
        }
        if (!gestureActiveRef.current) return;
        gestureActiveRef.current = false;
        if (!isDragging) return;
        const wasClick = !didDragRef.current;
        setIsDragging(false);
        setPetState(dragStateRef.current === "dragging" ? "idle" : dragStateRef.current);
        pointerStartRef.current = null;
        pinchStartRef.current = null;
        if (!isTauriRuntime()) {
            const nextOffset = gestureOffsetRef.current ?? { x: mobileOffsetX, y: mobileOffsetY };
            updatePetSettings({
                scale: gestureScaleRef.current ?? scale,
                mobileOffsetX: nextOffset.x,
                mobileOffsetY: nextOffset.y,
            });
            gestureScaleRef.current = null;
            gestureOffsetRef.current = null;
            setGestureScale(null);
            setGestureOffset(null);
        }
        if (wasClick) {
            onClick();
        }
    };

    return (
        <div
            style={{
                position: "fixed",
                inset: 0,
                width: "100vw",
                height: "100vh",
                background: "transparent",
                pointerEvents: "none",
            }}
        >
            {(appearanceError || skinError) && (
                <div className="character-load-error" role="status">
                    角色外观暂时无法加载，请在设置中重试。
                </div>
            )}
            {skinReady && !appearanceError && !skinError && <div
                ref={petRef}
                onPointerDown={handlePointerDown}
                onPointerMove={handlePointerMove}
                onPointerUp={stopDrag}
                onPointerCancel={stopDrag}
                onLostPointerCapture={stopDrag}
                style={{
                    position: "fixed",
                    left: `calc(50% - ${displayWidth / 2}px)`,
                    bottom: "60px",
                    transform: isTauriRuntime()
                        ? undefined
                        : `translate3d(${(gestureOffset?.x ?? mobileOffsetX)}px, ${(gestureOffset?.y ?? mobileOffsetY)}px, 0)`,
                    width: `${displayWidth}px`,
                    height: `${displayHeight}px`,
                    overflow: "hidden",
                    cursor: isDragging ? "grabbing" : "grab",
                    pointerEvents: "auto",
                    touchAction: "none",
                    userSelect: "none",
                    opacity: 1,
                }}
            >
                {frameImage ? (
                    <img
                        src={frameImage}
                        style={{
                            width: "100%",
                            height: "100%",
                            objectFit: "contain",
                            imageRendering: activeSkin.imageRendering ?? "auto",
                            transform: frameTransform,
                            transformOrigin: "50% 82%",
                            willChange: motionEmphasis > 0 ? "transform" : undefined,
                        }}
                        draggable={false}
                    />
                ) : (
                    <img
                        src={activeSkin.spritesheet}
                        style={{
                            position: "absolute",
                            left: `${-frame * displayWidth}px`,
                            top: `${-animation.row * displayHeight}px`,
                            width: `${Math.round(sheetWidth * displayScale)}px`,
                            height: `${Math.round(sheetHeight * displayScale)}px`,
                            imageRendering: activeSkin.imageRendering ?? "auto",
                        }}
                        draggable={false}
                    />
                )}
            </div>}
        </div>
    );
}

export default PhaserWrapper;
