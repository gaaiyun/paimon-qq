import { create } from "zustand";
import { persist, createJSONStorage } from "zustand/middleware";
import type {
  AppSettings,
  GeneralSettings,
  PetSettings,
  VoiceSettings,
  AiSettings,
} from "../types/settings";
import type { ResolvedCharacterPack } from "../types/characterPack";

const defaultSettings: AppSettings = {
  general: {
    language: "zh-CN",
    theme: "dark",
    autostart: false,
    muted: false,
  },
  pet: {
    visualMode: "sprite",
    characterPackId: "paimon",
    skinId: "paimon",
    themeId: "paimon-research",
    showExperimentalCharacterPacks: true,
    scale: 0.7,
    mobileOffsetX: 0,
    mobileOffsetY: 0,
    animationSpeed: 1.0,
    alwaysOnTop: true,
    clickThrough: false,
  },
  voice: {
    voiceProfile: "paimon",
    usePairedComputerVoiceNode: false,
    inputDevice: "",
    outputDevice: "",
    inputVolume: 0.8,
    outputVolume: 0.8,
    pushToTalkKey: "Alt+Space",
    continuousListening: false,
  },
  ai: {
    hermesGatewayUrl: "",
    cameraKeyframeIntervalMs: 60_000,
    cameraSessionDurationMinutes: 60,
    companionMode: "private",
    conversationStyle: "auto",
    chatPersona: "follow-character",
    privateSessionPolicy: "isolated",
    privateConversationId: "",
  },
};

interface SettingsStore {
  settings: AppSettings;

  updateGeneral: (partial: Partial<GeneralSettings>) => void;
  updatePetSettings: (partial: Partial<PetSettings>) => void;
  updateVoiceSettings: (partial: Partial<VoiceSettings>) => void;
  applyCharacterPack: (pack: ResolvedCharacterPack) => void;
  updateAiSettings: (partial: Partial<AiSettings>) => void;
  resetToDefaults: () => void;
}

function normalizeVolume(value: number | undefined, fallback: number): number {
  if (typeof value !== "number" || !Number.isFinite(value)) return fallback;
  const normalized = value > 1 ? value / 100 : value;
  return Math.min(1, Math.max(0, normalized));
}

const legacyThemeBySkin: Record<string, string> = {
  paimon: "paimon-research",
  "paimon-classic": "paimon-classic",
  "paimon-chef": "paimon-chef",
  "paimon-restored": "paimon-restored",
  "paimon-finance": "paimon-finance",
  "paimon-operator": "paimon-operator",
};

export const useSettingsStore = create<SettingsStore>()(
  persist(
    (set) => ({
      settings: { ...defaultSettings },

      updateGeneral: (partial) =>
        set((prev) => ({
          settings: { ...prev.settings, general: { ...prev.settings.general, ...partial } },
        })),

      updatePetSettings: (partial) =>
        set((prev) => ({
          settings: { ...prev.settings, pet: { ...prev.settings.pet, ...partial } },
        })),

      updateVoiceSettings: (partial) =>
        set((prev) => ({
          settings: { ...prev.settings, voice: { ...prev.settings.voice, ...partial } },
        })),

      applyCharacterPack: ({ pack, theme, voiceProfile }) =>
        set((prev) => ({
          settings: {
            ...prev.settings,
            pet: {
              ...prev.settings.pet,
              characterPackId: pack.id,
              skinId: pack.binding.skinId,
              themeId: theme.id,
            },
            voice: { ...prev.settings.voice, voiceProfile: voiceProfile.id },
          },
        })),

      updateAiSettings: (partial) =>
        set((prev) => ({
          settings: { ...prev.settings, ai: { ...prev.settings.ai, ...partial } },
        })),

      resetToDefaults: () => set({ settings: { ...defaultSettings } }),
    }),
    {
      name: "paimon-pet-settings",
      version: 2,
      migrate: (persistedState, version) => {
        if (version >= 2) return persistedState as SettingsStore;
        const persisted = persistedState as Partial<SettingsStore> | undefined;
        const saved = persisted?.settings;
        if (!saved) return persistedState as SettingsStore;
        return {
          ...persisted,
          settings: {
            ...saved,
            pet: {
              ...saved.pet,
              showExperimentalCharacterPacks: version < 1
                ? true
                : saved.pet?.showExperimentalCharacterPacks,
            },
            ai: {
              ...saved.ai,
              companionMode: "private",
            },
          },
        } as SettingsStore;
      },
      storage: createJSONStorage(() => {
        // Use Tauri Store in production, localStorage in browser/test
        if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
          // Tauri environment — localStorage still works for persist middleware
          return localStorage;
        }
        return localStorage;
      }),
      partialize: (state) => ({ settings: state.settings }),
      merge: (persisted, current) => {
        const saved = (persisted as Partial<SettingsStore> | undefined)?.settings;
        if (!saved) return current;
        const savedVoice = saved.voice as Partial<VoiceSettings> | undefined;
        const savedSkinId = typeof saved.pet?.skinId === "string"
          ? saved.pet.skinId
          : defaultSettings.pet.skinId;
        const savedCharacterPackId = typeof saved.pet?.characterPackId === "string"
          ? saved.pet.characterPackId
          : savedSkinId;
        const isLegacySetsunaWinterPack = savedCharacterPackId === "setsuna-winter";
        return {
          ...current,
          settings: {
            general: {
              ...defaultSettings.general,
              ...saved.general,
              language: "zh-CN",
              autostart: false,
            },
            pet: {
              ...defaultSettings.pet,
              ...saved.pet,
              characterPackId: isLegacySetsunaWinterPack
                ? "setsuna"
                : savedCharacterPackId,
              skinId: isLegacySetsunaWinterPack ? "setsuna-winter" : savedSkinId,
              themeId: isLegacySetsunaWinterPack
                ? "setsuna"
                : typeof saved.pet?.themeId === "string"
                ? saved.pet.themeId
                : legacyThemeBySkin[savedSkinId] ?? defaultSettings.pet.themeId,
            },
            voice: {
              ...defaultSettings.voice,
              ...savedVoice,
              voiceProfile: typeof savedVoice?.voiceProfile === "string" && savedVoice.voiceProfile.trim()
                ? savedVoice.voiceProfile.trim()
                : defaultSettings.voice.voiceProfile,
              usePairedComputerVoiceNode: savedVoice?.usePairedComputerVoiceNode === true,
              inputVolume: normalizeVolume(
                savedVoice?.inputVolume,
                defaultSettings.voice.inputVolume,
              ),
              outputVolume: normalizeVolume(
                savedVoice?.outputVolume,
                defaultSettings.voice.outputVolume,
              ),
            },
            ai: {
              ...defaultSettings.ai,
              ...saved.ai,
              hermesGatewayUrl: typeof saved.ai?.hermesGatewayUrl === "string"
                ? saved.ai.hermesGatewayUrl
                : "",
              cameraKeyframeIntervalMs: [30_000, 60_000, 180_000].includes(
                Number(saved.ai?.cameraKeyframeIntervalMs),
              )
                ? saved.ai.cameraKeyframeIntervalMs
                : defaultSettings.ai.cameraKeyframeIntervalMs,
              cameraSessionDurationMinutes: [0, 15, 60].includes(
                Number(saved.ai?.cameraSessionDurationMinutes),
              )
                ? saved.ai.cameraSessionDurationMinutes
                : defaultSettings.ai.cameraSessionDurationMinutes,
              companionMode: ["general", "study", "work", "life", "private", "finance-private"].includes(
                String(saved.ai?.companionMode),
              )
                ? saved.ai.companionMode
                : defaultSettings.ai.companionMode,
              conversationStyle: ["chat", "listen", "solve"].includes(String(saved.ai?.conversationStyle))
                ? saved.ai.conversationStyle
                : "auto",
              chatPersona: saved.ai?.chatPersona === "big-fish" ? "big-fish" : "follow-character",
              privateSessionPolicy: ["isolated", "canonical"].includes(
                String(saved.ai?.privateSessionPolicy),
              )
                ? saved.ai.privateSessionPolicy
                : defaultSettings.ai.privateSessionPolicy,
              privateConversationId: typeof saved.ai?.privateConversationId === "string"
                ? saved.ai.privateConversationId
                : "",
            },
          },
        };
      },
    },
  ),
);
