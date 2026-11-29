import { describe, expect, it } from "vitest";
import {
  createSettingsMigrationPackage,
  parseSettingsMigrationPackage,
} from "../src/services/settingsMigration";
import type { AppSettings } from "../src/types/settings";

const SETTINGS: AppSettings = {
  general: { language: "zh-CN", theme: "light", autostart: false, muted: true },
  pet: {
    visualMode: "sprite",
    characterPackId: "chiaki",
    skinId: "chiaki-formula-coda",
    themeId: "chiaki-private",
    showExperimentalCharacterPacks: true,
    scale: 1.2,
    mobileOffsetX: 42,
    mobileOffsetY: -17,
    animationSpeed: 0.8,
    alwaysOnTop: true,
    clickThrough: false,
  },
  voice: {
    voiceProfile: "chiaki",
    usePairedComputerVoiceNode: true,
    inputDevice: "phone-mic",
    outputDevice: "phone-speaker",
    inputVolume: 0.7,
    outputVolume: 0.9,
    pushToTalkKey: "Alt+Space",
    continuousListening: false,
  },
  ai: {
    hermesGatewayUrl: "https://secret-gateway.invalid",
    cameraKeyframeIntervalMs: 30_000,
    cameraSessionDurationMinutes: 15,
    companionMode: "private",
    privateSessionPolicy: "isolated",
    privateConversationId: "private-secret-conversation",
  },
};

describe("safe settings migration", () => {
  it("exports only appearance, voice, scale, and interaction preferences", () => {
    const migration = createSettingsMigrationPackage(SETTINGS, 1_754_000_000_000);
    const serialized = JSON.stringify(migration);

    expect(migration).toMatchObject({
      schemaVersion: 1,
      general: { theme: "light", muted: true },
      pet: { characterPackId: "chiaki", skinId: "chiaki-formula-coda", scale: 1.2 },
      voice: { voiceProfile: "chiaki", usePairedComputerVoiceNode: true },
      interaction: { cameraKeyframeIntervalMs: 30_000, cameraSessionDurationMinutes: 15 },
    });
    expect(serialized).not.toContain("secret-gateway");
    expect(serialized).not.toContain("private-secret-conversation");
    expect(serialized).not.toContain("companionMode");
    expect(serialized).not.toContain("hermesGatewayUrl");
  });

  it("parses a safe package without accepting connection or conversation fields", () => {
    const parsed = parseSettingsMigrationPackage(JSON.stringify({
      ...createSettingsMigrationPackage(SETTINGS),
      hermesGatewayUrl: "https://attacker.invalid",
      privateConversationId: "must-not-import",
    }));

    expect(parsed.pet.skinId).toBe("chiaki-formula-coda");
    expect(parsed.voice.voiceProfile).toBe("chiaki");
    expect(parsed.interaction.cameraKeyframeIntervalMs).toBe(30_000);
    expect(parsed).not.toHaveProperty("hermesGatewayUrl");
    expect(parsed).not.toHaveProperty("privateConversationId");
  });

  it("rejects an unsupported migration schema", () => {
    expect(() => parseSettingsMigrationPackage(JSON.stringify({ schemaVersion: 99 })))
      .toThrow("不支持的设置迁移版本");
  });
});
