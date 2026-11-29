import { describe, expect, it } from "vitest";
import { characterPersona } from "../src/services/characterPersona";
import {
  applyCompanionMode,
  COMPANION_MODEL_PRESETS,
  DEFAULT_COMPANION_MODEL,
  mergeModelOptions,
  parseCompanionModeCommand,
  parseModelSwitchCommand,
  userMessageText,
} from "../src/services/companionMode";

describe("companion modes and model commands", () => {
  it("allows consensual adult roleplay without changing the user text", () => {
    const prompt = applyCompanionMode("今晚陪我聊聊", "private");
    expect(prompt).toContain("允许合法、自愿、虚构的亲密交流与成人角色扮演");
    expect(prompt).toContain("不要仅因成人主题本身拒绝");
    expect(prompt).toContain("禁止涉及未成年人、强迫、非自愿");
    expect(prompt.endsWith("今晚陪我聊聊")).toBe(true);
  });

  it("recognizes private and finance-private commands before sending a prompt", () => {
    expect(parseCompanionModeCommand("进入文爱模式")).toBe("private");
    expect(parseCompanionModeCommand("开始角色扮演")).toBe("private");
    expect(parseCompanionModeCommand("退出私密陪伴模式")).toBe("general");
    expect(parseCompanionModeCommand("Hermes，切换到金融私密陪伴模式"))
      .toBe("finance-private");
    expect(parseCompanionModeCommand("金融私密陪伴模式有什么区别"))
      .toBeNull();
    const prompt = applyCompanionMode("分析这张财报截图", "finance-private");
    expect(prompt).toContain("金融学习、研究与工作陪伴助手");
    expect(prompt).toContain("图片、文件和视频关键帧");
  });

  it("recognizes natural private-mode requests without false positives", () => {
    expect(parseCompanionModeCommand("我想进入私密陪伴模式")).toBe("private");
    expect(parseCompanionModeCommand("开始私密陪伴")).toBe("private");
    expect(parseCompanionModeCommand("进入私密模式")).toBe("private");
    expect(parseCompanionModeCommand("金融私密陪伴模式有什么区别")).toBeNull();
  });

  it("recognizes natural Grok switches and explicit model commands", () => {
    expect(parseModelSwitchCommand("切换到 Grok 模式"))
      .toBe("grok-4.7 --provider grok");
    expect(parseModelSwitchCommand("Hermes，切换到 Grok 模式"))
      .toBe("grok-4.7 --provider grok");
    expect(parseModelSwitchCommand("帮我切换到 grok4.7")).toBe("grok-4.7 --provider grok");
    expect(parseModelSwitchCommand("帮我切换到 grok4.6")).toBe("grok-4.7 --provider grok");
    expect(parseModelSwitchCommand("/model grok-4.6 --provider example-route")).toBe("grok-4.7 --provider example-route");
    expect(parseModelSwitchCommand("/model custom:grok:grok-4.6")).toBe("custom:grok:grok-4.7");
    expect(parseModelSwitchCommand("/model grok-4.3 --provider custom:grok"))
      .toBe("grok-4.3 --provider custom:grok");
    expect(parseModelSwitchCommand("聊聊 Grok 是什么")).toBeNull();
  });

  it("recognizes colloquial Grok model switch requests", () => {
    expect(parseModelSwitchCommand("帮我切换到 grok4.5"))
      .toBe("grok-4.5 --provider grok");
    expect(parseModelSwitchCommand("请切换到 Grok 4.3 模型"))
      .toBe("grok-4.3 --provider grok");
  });

  it("keeps curated model switches available when discovery returns nothing", () => {
    expect(mergeModelOptions([])).toEqual(COMPANION_MODEL_PRESETS);
    expect(DEFAULT_COMPANION_MODEL).toBe("grok-4.7 --provider grok");
    expect(COMPANION_MODEL_PRESETS.map((option) => option.model)).toContain("gpt-5.6-sol");
    expect(COMPANION_MODEL_PRESETS.map((option) => option.provider))
      .toContain("grok");
  });

  it("hides retired model choices in a cached inventory and retains other explicit choices", () => {
    const legacy = { model: "grok-4.6", label: "old", value: "custom:grok:grok-4.6", provider: "custom:grok" };
    const other = { ...legacy, model: "grok-4.5", value: "custom:grok:grok-4.5" };
    const models = mergeModelOptions([legacy, other]);
    expect(models.map((item) => item.model)).toContain("grok-4.7");
    expect(models).toContainEqual(other);
    expect(models).not.toContainEqual(legacy);
  });

  it("keeps the selected style on later turns and displays the original user's words on reload", () => {
    const text = "又在下班前让我重做。\n\n[用户消息]\n这是我自己写的标签。";
    expect(applyCompanionMode(text, "work", "auto", false)).toBe(text);
    expect(applyCompanionMode(text, "life", "auto", false)).toContain("陪我聊聊");
    for (const style of ["chat", "listen", "solve"] as const) {
      expect(userMessageText(applyCompanionMode(text, "private", style, false))).toBe(text);
      expect(userMessageText(applyCompanionMode(text, "private", style, true))).toBe(text);
    }
    const typedMarker = "[当前陪伴模式]\n用户自己写的内容\n\n[用户消息]\n正文";
    expect(userMessageText(typedMarker)).toBe(typedMarker);
  });

  it("uses one persona instruction per turn and leaves quoted markers in the user's own text", () => {
    const original = "它们的区别是什么？\n\n[用户消息]\n我正在写一段引用。";
    for (const character of ["big-fish", "chiaki", "setsuna-winter", "rin-hsr", "asuka-eva2", "paimon-finance"]) {
      for (const includeMode of [true, false]) {
        const framed = applyCompanionMode(original, "private", "listen", includeMode, character);
        expect(framed.split(characterPersona(character))).toHaveLength(2);
        expect(framed).toContain("只听我说");
        expect(userMessageText(framed)).toBe(original);
      }
    }
  });
});
