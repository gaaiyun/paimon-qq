import type {
  CharacterPackCatalog,
  CharacterPackEntry,
  CharacterIdentityCopy,
  ResolvedCharacterPack,
} from "../types/characterPack";
import { loadSkinCatalog } from "./skinService";

export const DEFAULT_CHARACTER_COPY: CharacterIdentityCopy = {
  characterName: "角色伴侣",
  title: "Hermes 角色伴侣",
  subtitle: "共享记忆 · 多端同行",
  settingsTitle: "角色伴侣设置",
  settingsSubtitle: "HERMES COMPANION · PRIVATE CLIENT",
  inputPlaceholder: "说点什么…（Shift + Enter 换行）",
  thinkingLabel: "正在思考",
  cameraAction: "看看当前画面",
  cameraPrompt: "请看看这张刚从我的摄像头拍下的照片，简短自然地告诉我你看到了什么；如果有值得提醒我的事情也请说出来。",
  aboutDescription: "连接同一 Hermes Agent 的多端角色伴侣",
};

const PAIMON_CHARACTER_COPY: CharacterIdentityCopy = {
  characterName: "派蒙",
  title: "派蒙",
  subtitle: "星海同行 · Hermes",
  settingsTitle: "派蒙设置",
  settingsSubtitle: "PAIMON COMPANION · 星海终端",
  inputPlaceholder: "和派蒙说点什么…（Shift + Enter 换行）",
  thinkingLabel: "派蒙正在想",
  cameraAction: "让派蒙看一眼",
  cameraPrompt: "请看看这张刚从我的摄像头拍下的照片，简短自然地告诉我你看到了什么；如果有值得提醒我的事情也请说出来。",
  aboutDescription: "派蒙多端桌面伴侣",
};

export async function loadCharacterPackCatalog(): Promise<CharacterPackCatalog> {
  const response = await fetch("/character-packs/index.json", { cache: "no-cache" });
  if (!response.ok) throw new Error(`角色包目录加载失败：HTTP ${response.status}`);
  const catalog = validateCharacterPackCatalog(await response.json());
  const availableSkinIds = new Set((await loadSkinCatalog()).map((skin) => skin.id));
  const packs = catalog.packs.filter((pack) => availableSkinIds.has(pack.binding.skinId));
  if (!packs.length) throw new Error("当前安装没有可用的角色素材");
  const defaultPackId = packs.some((pack) => pack.id === catalog.defaultPackId)
    ? catalog.defaultPackId
    : packs[0].id;
  return { ...catalog, defaultPackId, packs };
}

export function resolveCharacterTheme(
  catalog: CharacterPackCatalog,
  requestedId: string,
) {
  const requested = catalog.themes.find((theme) => theme.id === requestedId);
  if (requested) return requested;
  const defaultPack = catalog.packs.find((pack) => pack.id === catalog.defaultPackId);
  const fallback = catalog.themes.find((theme) => theme.id === defaultPack?.binding.themeId);
  if (!fallback) throw new Error("角色包目录没有可用的默认主题");
  return fallback;
}

function hexToRgb(hex: string): string {
  const match = /^#([0-9a-f]{6})$/i.exec(hex);
  if (!match) throw new Error(`无效主题颜色：${hex}`);
  const value = Number.parseInt(match[1], 16);
  return `${value >> 16} ${(value >> 8) & 255} ${value & 255}`;
}

function validateHexColor(hex: string): string {
  hexToRgb(hex);
  return hex;
}

export function applyCharacterTheme(
  theme: CharacterPackCatalog["themes"][number],
  root: HTMLElement = document.documentElement,
): void {
  const accent = validateHexColor(theme.accent);
  const accentDeep = validateHexColor(theme.accentDeep);
  const surface = validateHexColor(theme.surface ?? "#18233d");
  const surfaceDeep = validateHexColor(theme.surfaceDeep ?? "#1f3053");
  const cream = validateHexColor(theme.cream ?? "#fff9eb");
  const pearl = validateHexColor(theme.pearl ?? "#f6f8ff");
  const gold = validateHexColor(theme.gold ?? "#e7bd68");
  const goldLight = validateHexColor(theme.goldLight ?? "#ffe9ac");
  const text = validateHexColor(theme.text ?? "#ecf4ff");
  const subtle = validateHexColor(theme.subtle ?? "#c5def5");
  const values = {
    "--paimon-blue": accent,
    "--paimon-blue-deep": accentDeep,
    "--paimon-blue-rgb": hexToRgb(accent),
    "--paimon-navy": surface,
    "--paimon-surface-deep": surfaceDeep,
    "--paimon-surface-rgb": hexToRgb(surface),
    "--paimon-surface-deep-rgb": hexToRgb(surfaceDeep),
    "--paimon-cream": cream,
    "--paimon-pearl": pearl,
    "--paimon-gold": gold,
    "--paimon-gold-light": goldLight,
    "--paimon-gold-rgb": hexToRgb(gold),
    "--paimon-text": text,
    "--paimon-subtle": subtle,
  };
  root.dataset.characterTheme = theme.id;
  for (const [name, value] of Object.entries(values)) root.style.setProperty(name, value);
}

const CHARACTER_THEME_PROPERTIES = [
  "--paimon-blue",
  "--paimon-blue-deep",
  "--paimon-blue-rgb",
  "--paimon-navy",
  "--paimon-surface-deep",
  "--paimon-surface-rgb",
  "--paimon-surface-deep-rgb",
  "--paimon-cream",
  "--paimon-pearl",
  "--paimon-gold",
  "--paimon-gold-light",
  "--paimon-gold-rgb",
  "--paimon-text",
  "--paimon-subtle",
] as const;

export function clearCharacterTheme(root: HTMLElement = document.documentElement): void {
  delete root.dataset.characterTheme;
  for (const name of CHARACTER_THEME_PROPERTIES) root.style.removeProperty(name);
}

export function resolveCharacterCopy(pack: CharacterPackEntry): CharacterIdentityCopy {
  return {
    ...(pack.identityPreset === "paimon" ? PAIMON_CHARACTER_COPY : DEFAULT_CHARACTER_COPY),
    ...pack.copy,
  };
}

export function validateCharacterPackCatalog(value: unknown): CharacterPackCatalog {
  if (!value || typeof value !== "object") throw new Error("角色包目录格式无效");
  const catalog = value as Partial<CharacterPackCatalog>;
  if (catalog.schemaVersion !== 1) throw new Error("不支持的角色包目录版本");
  if (!Array.isArray(catalog.packs) || !Array.isArray(catalog.themes) || !Array.isArray(catalog.voiceProfiles)) {
    throw new Error("角色包目录缺少 packs、themes 或 voiceProfiles");
  }
  if (typeof catalog.defaultPackId !== "string") throw new Error("角色包目录缺少默认角色包");
  return catalog as CharacterPackCatalog;
}

export function resolveCharacterPack(
  catalog: CharacterPackCatalog,
  requestedId: string,
): ResolvedCharacterPack {
  const pack = catalog.packs.find((candidate) => candidate.id === requestedId && candidate.enabled);
  if (!pack) throw new Error(`角色包不存在或尚未启用：${requestedId}`);

  const theme = catalog.themes.find((candidate) => candidate.id === pack.binding.themeId);
  const voiceProfile = catalog.voiceProfiles.find(
    (candidate) => candidate.id === pack.binding.voiceProfile,
  );
  if (!theme || !voiceProfile) throw new Error(`角色包 ${pack.id} 的绑定不完整`);
  return { pack, theme, voiceProfile };
}

export function selectableCharacterPacks(
  catalog: CharacterPackCatalog,
  includeExperimental: boolean,
): CharacterPackEntry[] {
  return catalog.packs.filter((pack) =>
    pack.enabled
    && (pack.status === "stable" || (includeExperimental && pack.status === "experimental"))
    && !catalog.packs.some((parent) =>
      parent.id !== pack.id
      && parent.enabled
      && (parent.status === "stable" || (includeExperimental && parent.status === "experimental"))
      && parent.skinIds?.includes(pack.binding.skinId)
    )
  );
}
