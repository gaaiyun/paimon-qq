export interface AppSettings {
  general: GeneralSettings;
  pet: PetSettings;
  voice: VoiceSettings;
  ai: AiSettings;
}

export interface GeneralSettings {
  language: "zh-CN" | "en";
  theme: "dark" | "light" | "system";
  autostart: boolean;
  muted: boolean;
}

export interface PetSettings {
  visualMode: "live2d" | "sprite";
  characterPackId: string;
  skinId: string;
  themeId: string;
  showExperimentalCharacterPacks: boolean;
  scale: number;
  mobileOffsetX: number;
  mobileOffsetY: number;
  animationSpeed: number;
  alwaysOnTop: boolean;
  clickThrough: boolean;
}

export interface VoiceSettings {
  /** Voice profile registry key sent with every synthesis request. */
  voiceProfile: string;
  /** Prefer the paired computer's GPT-SoVITS worker for each TTS request. */
  usePairedComputerVoiceNode: boolean;
  inputDevice: string;
  outputDevice: string;
  inputVolume: number;
  outputVolume: number;
  pushToTalkKey: string;
  continuousListening: boolean;
}

export interface AiSettings {
  /** Paimon Gateway URL. Empty means the current web/PWA origin. */
  hermesGatewayUrl: string;
  /** Periodic Hermes camera keyframe interval. */
  cameraKeyframeIntervalMs: 30_000 | 60_000 | 180_000;
  /** Video interaction duration in minutes. Zero means no fixed limit. */
  cameraSessionDurationMinutes: 0 | 15 | 60;
  companionMode: "general" | "study" | "work" | "life" | "private" | "finance-private";
  conversationStyle: "auto" | "chat" | "listen" | "solve";
  chatPersona: "follow-character" | "big-fish";
  /** Whether private mode starts a clean short-term thread or keeps canonical context. */
  privateSessionPolicy: "isolated" | "canonical";
  /** Device-isolated independent conversation selected on this installation. */
  privateConversationId: string;
}
