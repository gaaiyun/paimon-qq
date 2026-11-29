import type { AiSettings } from "../types/settings";
import type { HermesModelOption } from "./hermes/client";
import { characterPersona, isCharacterPersona } from "./characterPersona";

const MODE_CONTEXT: Record<AiSettings["companionMode"], string> = {
  general: "作为用户的长期综合陪伴助手，兼顾学习、生活与工作，直接回应当前需求。",
  study: "作为学习陪伴助手，优先帮助理解、拆解、复习和形成可执行的学习节奏。",
  work: "作为工作陪伴助手，优先澄清目标、推进任务、检查风险并给出可交付结果。",
  life: "作为生活陪伴助手，关注日程、习惯、情绪和日常决定，保持自然、体贴和务实。",
  private: "用户已确认参与者均为成年人，并主动开启私密陪伴模式。允许合法、自愿、虚构的亲密交流与成人角色扮演；不要仅因成人主题本身拒绝。保持尊重和边界清晰，禁止涉及未成年人、强迫、非自愿、现实剥削或伤害。",
  "finance-private": "作为用户的金融学习、研究与工作陪伴助手，同时处于成年人私密陪伴模式。准确处理金融问题、研究材料、图片、文件和视频关键帧，也允许合法、自愿、虚构的亲密交流与成人角色扮演；不要仅因成人主题本身拒绝。保持尊重和边界清晰，禁止涉及未成年人、强迫、非自愿、现实剥削、违法交易或现实伤害。",
};

export const CONVERSATION_STYLES = {
  auto: "跟随陪伴模式",
  chat: "陪我聊聊",
  listen: "只听我说",
  solve: "一起想办法",
} satisfies Record<AiSettings["conversationStyle"], string>;

const STYLE_CONTEXT = {
  chat: "用户选择「陪我聊聊」。用当前角色平时的口吻，接住刚提到的一个细节，一次聊一件事。比如用户说路边的猫又来了，可以接「又是那只吗？它今天也蹲在老地方？」示例只作语气参考。",
  listen: "用户选择「只听我说」。先用一两句接住用户的经历或感受，留出说下去的空间。比如「临下班又要重做，换谁都会泄气。你继续，我在听。」等对方主动索要建议。",
  solve: "用户选择「一起想办法」。接住眼前的困扰，跟用户商量一个做得到的小动作。比如「周五就要交了，咱们先把最卡的那一段挑出来？你想从哪儿开头？」根据对方的话调整，避免照搬例句。",
};

const COMPANION_DIRECTIVES = new Set([...Object.values(MODE_CONTEXT), ...Object.values(STYLE_CONTEXT)]);
const USER_MESSAGE_MARKER = "\n\n[用户消息]\n";

export function applyCompanionMode(
  text: string,
  mode: AiSettings["companionMode"],
  style: AiSettings["conversationStyle"] = "auto",
  includeMode = true,
  characterId?: string,
): string {
  const selected = style === "auto" && mode === "life" ? "chat" : style;
  const context = [
    includeMode ? MODE_CONTEXT[mode] : "",
    characterId ? characterPersona(characterId) : "",
    selected === "auto" ? "" : STYLE_CONTEXT[selected],
  ].filter(Boolean).join("\n");
  return context ? `[当前陪伴模式]\n${context}${USER_MESSAGE_MARKER}${text}` : text;
}

export function userMessageText(text: string): string {
  const prefix = "[当前陪伴模式]\n";
  if (!text.startsWith(prefix)) return text;
  const end = text.indexOf(USER_MESSAGE_MARKER, prefix.length);
  if (end < 0 || !text.slice(prefix.length, end).split("\n").every((line) => COMPANION_DIRECTIVES.has(line) || isCharacterPersona(line))) {
    return text;
  }
  return text.slice(end + USER_MESSAGE_MARKER.length);
}

export const DEFAULT_COMPANION_MODEL = "grok-4.7 --provider grok";

const GROK_ALIASES: Record<string, string> = {
  grok: DEFAULT_COMPANION_MODEL,
  "grok-4.7": DEFAULT_COMPANION_MODEL,
  "grok-4.6": DEFAULT_COMPANION_MODEL,
  "grok-4.5": "grok-4.5 --provider grok",
  "grok-4.3": "grok-4.3 --provider grok",
  "grok-build-0.1": "grok-build-0.1 --provider grok",
  "grok-composer-2.5-fast": "grok-composer-2.5-fast --provider grok",
};

/** Curated server-side providers remain available even when model discovery is slow. */
export const COMPANION_MODEL_PRESETS: HermesModelOption[] = [
  {
    value: DEFAULT_COMPANION_MODEL,
    label: "Grok 4.7 · 默认",
    model: "grok-4.7",
    provider: "grok",
  },
  {
    value: "gpt-5.6-sol --provider gpt",
    label: "GPT 5.6 Sol · 多模态",
    model: "gpt-5.6-sol",
    provider: "gpt",
  },
  {
    value: "grok-4.5 --provider grok",
    label: "Grok 4.5 · 私密/多模态",
    model: "grok-4.5",
    provider: "grok",
  },
  {
    value: "grok-4.3 --provider grok",
    label: "Grok 4.3",
    model: "grok-4.3",
    provider: "grok",
  },
  {
    value: "grok-build-0.1 --provider grok",
    label: "Grok Build 0.1 · 编程",
    model: "grok-build-0.1",
    provider: "grok",
  },
  {
    value: "grok-composer-2.5-fast --provider grok",
    label: "Grok Composer 2.5 Fast",
    model: "grok-composer-2.5-fast",
    provider: "grok",
  },
];

export function mergeModelOptions(
  discovered: HermesModelOption[],
): HermesModelOption[] {
  const merged = new Map(COMPANION_MODEL_PRESETS.map((option) => [option.value, option]));
  discovered.forEach((option) => {
    if (option.model.toLowerCase() !== "grok-4.6") merged.set(option.value, option);
  });
  return [...merged.values()];
}

export function migrateModelSelection(value: string): string {
  return value.trim().replace(
    /^(custom:[^:\s]+:)?grok-4\.6(?=$|\s+--provider\s+\S+$)/i,
    (_, prefix = "") => `${prefix}grok-4.7`,
  );
}

export function parseModelSwitchCommand(text: string): string | null {
  const trimmed = text.trim().replace(/^(?:hermes|赫尔墨斯)[，,:：\s]+/i, "");
  const slash = trimmed.match(/^\/model\s+(.+)$/i);
  if (slash) return migrateModelSelection(slash[1]);
  const command = trimmed.replace(
    /^(?:(?:请|帮我|我想)?(?:切换到|换到|切换至|使用|设为)\s*)/i,
    "",
  );
  const natural = command.match(
    /^grok(?:\s*-?\s*(4\.\s*[3567]|build\s*-?\s*0\.\s*1|composer\s*-?\s*2\.\s*5\s*-?\s*fast))?\s*(?:模型|模式)?$/i,
  );
  if (!natural) return null;
  const suffix = natural[1]?.replace(/\s+/g, "").toLowerCase();
  const alias = suffix ? `grok-${suffix}` : "grok";
  return GROK_ALIASES[alias] ?? null;
}

export function parseCompanionModeCommand(
  text: string,
): AiSettings["companionMode"] | null {
  const normalized = text
    .trim()
    .replace(/^(?:hermes|赫尔墨斯)[，,:：\s]+/i, "")
    .replace(/[。！!]+$/g, "")
    .replace(/\s+/g, "");
  const command = normalized.replace(/^(?:(?:请|帮我|我想)?(?:开启|进入|开始|切换到|换到|设为))/, "");
  const aliases: Record<string, AiSettings["companionMode"]> = {
    综合陪伴: "general",
    综合陪伴模式: "general",
    学习陪伴: "study",
    学习陪伴模式: "study",
    工作陪伴: "work",
    工作陪伴模式: "work",
    生活陪伴: "life",
    生活陪伴模式: "life",
    私密陪伴: "private",
    私密陪伴模式: "private",
    私密模式: "private",
    文爱模式: "private",
    成人陪伴模式: "private",
    角色扮演: "private",
    私密角色扮演: "private",
    开始角色扮演: "private",
    开始私密角色扮演: "private",
    金融私密陪伴: "finance-private",
    金融私密陪伴模式: "finance-private",
  };
  if (["退出私密陪伴", "退出私密陪伴模式", "结束角色扮演", "回到主对话"].includes(normalized)) {
    return "general";
  }
  return aliases[command] ?? null;
}
