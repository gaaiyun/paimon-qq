import type {
  AiSettings,
  AppSettings,
  GeneralSettings,
  PetSettings,
  VoiceSettings,
} from "../types/settings";

export interface SettingsMigrationPackage {
  schemaVersion: 1;
  exportedAt: string;
  general: Pick<GeneralSettings, "theme" | "muted">;
  pet: Omit<PetSettings, "showExperimentalCharacterPacks">;
  voice: VoiceSettings;
  interaction: Pick<AiSettings, "cameraKeyframeIntervalMs" | "cameraSessionDurationMinutes">;
}

function record(value: unknown, label: string): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error(`${label}格式不正确`);
  }
  return value as Record<string, unknown>;
}

function text(value: unknown, label: string): string {
  if (typeof value !== "string") throw new Error(`${label}格式不正确`);
  return value;
}

function bool(value: unknown, label: string): boolean {
  if (typeof value !== "boolean") throw new Error(`${label}格式不正确`);
  return value;
}

function finite(value: unknown, label: string): number {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new Error(`${label}格式不正确`);
  }
  return value;
}

export function createSettingsMigrationPackage(
  settings: AppSettings,
  now = Date.now(),
): SettingsMigrationPackage {
  const { showExperimentalCharacterPacks: _ignored, ...pet } = settings.pet;
  return {
    schemaVersion: 1,
    exportedAt: new Date(now).toISOString(),
    general: {
      theme: settings.general.theme,
      muted: settings.general.muted,
    },
    pet,
    voice: { ...settings.voice },
    interaction: {
      cameraKeyframeIntervalMs: settings.ai.cameraKeyframeIntervalMs,
      cameraSessionDurationMinutes: settings.ai.cameraSessionDurationMinutes,
    },
  };
}

export function parseSettingsMigrationPackage(serialized: string): SettingsMigrationPackage {
  let decoded: unknown;
  try {
    decoded = JSON.parse(serialized);
  } catch {
    throw new Error("设置迁移文件不是有效的 JSON");
  }
  const root = record(decoded, "设置迁移文件");
  if (root.schemaVersion !== 1) throw new Error("不支持的设置迁移版本");
  const general = record(root.general, "通用设置");
  const pet = record(root.pet, "角色设置");
  const voice = record(root.voice, "语音设置");
  const interaction = record(root.interaction, "交互设置");
  const theme = text(general.theme, "主题");
  const visualMode = text(pet.visualMode, "显示模式");
  const cameraKeyframeIntervalMs = finite(
    interaction.cameraKeyframeIntervalMs,
    "画面分析间隔",
  );
  const cameraSessionDurationMinutes = finite(
    interaction.cameraSessionDurationMinutes,
    "视频会话时长",
  );
  if (!["dark", "light", "system"].includes(theme)) throw new Error("主题设置不受支持");
  if (!["live2d", "sprite"].includes(visualMode)) throw new Error("显示模式不受支持");
  if (![30_000, 60_000, 180_000].includes(cameraKeyframeIntervalMs)) {
    throw new Error("画面分析间隔不受支持");
  }
  if (![0, 15, 60].includes(cameraSessionDurationMinutes)) {
    throw new Error("视频会话时长不受支持");
  }
  return {
    schemaVersion: 1,
    exportedAt: text(root.exportedAt, "导出时间"),
    general: {
      theme: theme as GeneralSettings["theme"],
      muted: bool(general.muted, "静音设置"),
    },
    pet: {
      visualMode: visualMode as PetSettings["visualMode"],
      characterPackId: text(pet.characterPackId, "角色包"),
      skinId: text(pet.skinId, "角色皮肤"),
      themeId: text(pet.themeId, "角色主题"),
      scale: finite(pet.scale, "角色缩放"),
      mobileOffsetX: finite(pet.mobileOffsetX, "角色横向位置"),
      mobileOffsetY: finite(pet.mobileOffsetY, "角色纵向位置"),
      animationSpeed: finite(pet.animationSpeed, "动作速度"),
      alwaysOnTop: bool(pet.alwaysOnTop, "置顶设置"),
      clickThrough: bool(pet.clickThrough, "点击穿透设置"),
    },
    voice: {
      voiceProfile: text(voice.voiceProfile, "角色语音"),
      usePairedComputerVoiceNode: bool(
        voice.usePairedComputerVoiceNode,
        "配对电脑语音节点设置",
      ),
      inputDevice: text(voice.inputDevice, "输入设备"),
      outputDevice: text(voice.outputDevice, "输出设备"),
      inputVolume: finite(voice.inputVolume, "输入音量"),
      outputVolume: finite(voice.outputVolume, "输出音量"),
      pushToTalkKey: text(voice.pushToTalkKey, "按键说话快捷键"),
      continuousListening: bool(voice.continuousListening, "连续聆听设置"),
    },
    interaction: {
      cameraKeyframeIntervalMs: cameraKeyframeIntervalMs as AiSettings["cameraKeyframeIntervalMs"],
      cameraSessionDurationMinutes: cameraSessionDurationMinutes as AiSettings["cameraSessionDurationMinutes"],
    },
  };
}
