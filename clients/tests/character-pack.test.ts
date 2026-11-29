import { describe, expect, it } from "vitest";
import characterPackCatalogJson from "../public/character-packs/index.json";
import skinCatalogJson from "../public/skins/index.json";
import chiakiManifestJson from "../public/skins/chiaki/manifest.json";
import chiakiFormulaManifestJson from "../public/skins/chiaki-formula-coda/manifest.json";
import setsunaManifestJson from "../public/skins/setsuna/manifest.json";
import setsunaWinterManifestJson from "../public/skins/setsuna-winter/manifest.json";
import setsunaBusinessManifestJson from "../public/skins/setsuna-business/manifest.json";
import setsunaCasualManifestJson from "../public/skins/setsuna-casual-coda/manifest.json";
import {
  applyCharacterTheme,
  clearCharacterTheme,
  resolveCharacterCopy,
  resolveCharacterPack,
  resolveCharacterTheme,
  selectableCharacterPacks,
  validateCharacterPackCatalog,
} from "../src/services/characterPackService";
import type { CharacterPackCatalog } from "../src/types/characterPack";

const catalog: CharacterPackCatalog = {
  schemaVersion: 1,
  defaultPackId: "stable",
  themes: [
    {
      id: "theme",
      displayName: "Theme",
      accent: "#60b0a0",
      accentDeep: "#376f71",
    },
    {
      id: "chiaki",
      displayName: "Chiaki",
      accent: "#c96f63",
      accentDeep: "#514843",
      surface: "#302725",
      surfaceDeep: "#181312",
      gold: "#c99578",
    },
  ],
  voiceProfiles: [{ id: "voice", displayName: "Voice", enginePolicy: "unconfigured" }],
  packs: [
    {
      id: "stable", displayName: "Stable", status: "stable", enabled: true,
      identityPreset: "paimon",
      binding: { skinId: "skin", themeId: "theme", voiceProfile: "voice" },
      quality: { status: "unverified", checklistVersion: 1 },
      license: { assetLicense: "noassertion", usageScope: "unresolved", notice: "test" },
    },
    {
      id: "experimental", displayName: "Experimental", status: "experimental", enabled: true,
      binding: { skinId: "skin-2", themeId: "theme", voiceProfile: "voice" },
      quality: { status: "unverified", checklistVersion: 1 },
      license: { assetLicense: "noassertion", usageScope: "unresolved", notice: "test" },
    },
    {
      id: "draft", displayName: "Draft", status: "draft", enabled: false,
      binding: { skinId: "missing", themeId: "theme", voiceProfile: "voice" },
      quality: { status: "not-generated", checklistVersion: 1 },
      license: { assetLicense: "noassertion", usageScope: "unresolved", notice: "test" },
    },
  ],
};

describe("character pack registry", () => {
  it("publishes Setsuna's installed skins by default with one voice", () => {
    const publishedCatalog = validateCharacterPackCatalog(characterPackCatalogJson);
    const theme = publishedCatalog.themes.find((candidate) => candidate.id === "setsuna");
    const voiceProfile = publishedCatalog.voiceProfiles.find((candidate) => candidate.id === "setsuna");
    const pack = publishedCatalog.packs.find((candidate) => candidate.id === "setsuna");
    const winterPack = publishedCatalog.packs.find((candidate) => candidate.id === "setsuna-winter");

    expect(theme).toEqual({
      id: "setsuna",
      displayName: "雪菜·冬蔷薇",
      accent: "#b96f7d",
      accentDeep: "#6f4652",
      surface: "#27272d",
      surfaceDeep: "#15161a",
      cream: "#fff7f2",
      pearl: "#f2edf0",
      gold: "#b99a6b",
      goldLight: "#e5cfaa",
      text: "#f8f1f2",
      subtle: "#cabec4",
    });
    expect(voiceProfile).toEqual({
      id: "setsuna",
      displayName: "雪菜（Noiz v2 / SoVITS）",
      enginePolicy: "noiz-cloud-first-gptsovits-fallback",
    });
    expect(pack).toMatchObject({
      id: "setsuna",
      displayName: "小木曾雪菜",
      status: "stable",
      enabled: true,
      binding: { skinId: "setsuna", themeId: "setsuna", voiceProfile: "setsuna" },
      skinIds: ["setsuna", "setsuna-winter", "setsuna-business", "setsuna-casual-coda"],
      copy: {
        characterName: "雪菜",
        title: "小木曾雪菜",
        subtitle: "温柔陪伴 · Hermes",
        settingsTitle: "雪菜设置",
        settingsSubtitle: "SETSUNA COMPANION · MUSIC ROOM",
        inputPlaceholder: "和雪菜说点什么…（Shift + Enter 换行）",
        thinkingLabel: "雪菜正在想",
        cameraAction: "让雪菜看一眼",
        cameraPrompt: "请观察这张照片，用雪菜温柔、体贴而坦率的语气告诉我你看到了什么；有值得关心或提醒我的事情也请直接说。",
        aboutDescription: "小木曾雪菜私人角色桌面伴侣",
      },
      quality: { status: "unverified", checklistVersion: 1 },
    });
    expect(winterPack).toMatchObject({
      id: "setsuna-winter",
      status: "stable",
      enabled: true,
      binding: { skinId: "setsuna-winter", themeId: "setsuna", voiceProfile: "setsuna" },
    });
    expect(selectableCharacterPacks(publishedCatalog, false).filter((candidate) => candidate.id.startsWith("setsuna")))
      .toEqual([pack]);
    expect(selectableCharacterPacks(publishedCatalog, true).filter((candidate) => candidate.id.startsWith("setsuna")))
      .toEqual([pack]);
    expect(resolveCharacterPack(publishedCatalog, "setsuna-winter").voiceProfile.id).toBe("setsuna");
    expect(skinCatalogJson.skins.find((skin) => skin.id === "setsuna-casual-coda")).toMatchObject({
      displayName: "成年雪菜·Coda 日常装",
      manifest: "/skins/setsuna-casual-coda/manifest.json",
    });
    expect(skinCatalogJson.skins.some((skin) => skin.id === "setsuna-casual-coda-v1")).toBe(false);
    expect(skinCatalogJson.skins.filter((skin) => skin.id.startsWith("setsuna"))).toHaveLength(4);
    expect(publishedCatalog.voiceProfiles.find((profile) => profile.id === "rin-hsr")?.enginePolicy)
      .toBe("noiz-cloud-first-gptsovits-fallback");
    expect(publishedCatalog.voiceProfiles.find((profile) => profile.id === "asuka-eva2")?.enginePolicy)
      .toBe("noiz-cloud-first-gptsovits-fallback");
    expect(publishedCatalog.packs
      .filter((candidate) => candidate.id.startsWith("paimon"))
      .every((candidate) => candidate.identityPreset === "paimon"))
      .toBe(true);
  });

  it("resolves all three bindings from one pack", () => {
    const resolved = resolveCharacterPack(catalog, "experimental");
    expect(resolved.pack.binding.skinId).toBe("skin-2");
    expect(resolved.theme.id).toBe("theme");
    expect(resolved.voiceProfile.id).toBe("voice");
  });

  it("publishes Chiaki's Formula Coda skin with the existing Chiaki theme and voice", () => {
    const publishedCatalog = validateCharacterPackCatalog(characterPackCatalogJson);
    const pack = publishedCatalog.packs.find((candidate) => candidate.id === "chiaki");

    expect(pack).toMatchObject({
      binding: { skinId: "chiaki", themeId: "chiaki", voiceProfile: "chiaki" },
      skinIds: ["chiaki", "chiaki-formula-coda"],
    });
    expect(skinCatalogJson.skins.find((skin) => skin.id === "chiaki-formula-coda")).toMatchObject({
      displayName: "成年千晶·公式书成熟装",
      manifest: "/skins/chiaki-formula-coda/manifest.json",
      preview: "/sprites/chiaki-formula-coda/frames-hd/idle/00.png",
    });
  });

  it("uses concise, consistent names in both the skin catalog and manifests", () => {
    const expectedNames = {
      chiaki: "千晶·原版",
      "chiaki-formula-coda": "成年千晶·公式书成熟装",
      setsuna: "雪菜·原版",
      "setsuna-winter": "雪菜·冬日外套",
      "setsuna-business": "雪菜·深蓝职业装",
      "setsuna-casual-coda": "成年雪菜·Coda 日常装",
    };

    expect(Object.fromEntries(
      skinCatalogJson.skins
        .filter((skin) => skin.id in expectedNames)
        .map((skin) => [skin.id, skin.displayName]),
    )).toEqual(expectedNames);
    expect({
      chiaki: chiakiManifestJson.displayName,
      "chiaki-formula-coda": chiakiFormulaManifestJson.displayName,
      setsuna: setsunaManifestJson.displayName,
      "setsuna-winter": setsunaWinterManifestJson.displayName,
      "setsuna-business": setsunaBusinessManifestJson.displayName,
      "setsuna-casual-coda": setsunaCasualManifestJson.displayName,
    }).toEqual(expectedNames);
  });

  it("hides experimental and disabled draft packs by default", () => {
    expect(selectableCharacterPacks(catalog, false).map((pack) => pack.id)).toEqual(["stable"]);
    expect(selectableCharacterPacks(catalog, true).map((pack) => pack.id)).toEqual([
      "stable", "experimental",
    ]);
  });

  it("does not hide a stable child when its parent is disabled", () => {
    const disabledParent = {
      ...catalog.packs[0],
      id: "disabled-parent",
      displayName: "Disabled parent",
      enabled: false,
      binding: { ...catalog.packs[0].binding, skinId: "parent-skin" },
      skinIds: ["child-skin"],
    };
    const stableChild = {
      ...catalog.packs[0],
      id: "stable-child",
      displayName: "Stable child",
      binding: { ...catalog.packs[0].binding, skinId: "child-skin" },
    };

    expect(selectableCharacterPacks({ ...catalog, packs: [disabledParent, stableChild] }, false)
      .map((pack) => pack.id)).toEqual(["stable-child"]);
  });

  it("does not hide a stable child when its experimental parent is not allowed", () => {
    const experimentalParent = {
      ...catalog.packs[0],
      id: "experimental-parent",
      displayName: "Experimental parent",
      status: "experimental" as const,
      binding: { ...catalog.packs[0].binding, skinId: "parent-skin" },
      skinIds: ["child-skin"],
    };
    const stableChild = {
      ...catalog.packs[0],
      id: "stable-child",
      displayName: "Stable child",
      binding: { ...catalog.packs[0].binding, skinId: "child-skin" },
    };

    expect(selectableCharacterPacks({ ...catalog, packs: [experimentalParent, stableChild] }, false)
      .map((pack) => pack.id)).toEqual(["stable-child"]);
  });

  it("rejects a disabled draft instead of silently switching characters", () => {
    expect(() => resolveCharacterPack(catalog, "draft")).toThrow(/尚未启用/);
  });

  it("applies the selected character theme to shared CSS variables", () => {
    const theme = resolveCharacterTheme(catalog, "theme");
    applyCharacterTheme(theme);
    expect(document.documentElement.dataset.characterTheme).toBe("theme");
    expect(document.documentElement.style.getPropertyValue("--paimon-blue")).toBe("#60b0a0");
    expect(document.documentElement.style.getPropertyValue("--paimon-blue-rgb")).toBe("96 176 160");
  });

  it("does not partially apply a theme when any CSS color is invalid", () => {
    document.documentElement.dataset.characterTheme = "previous";
    document.documentElement.style.setProperty("--paimon-blue", "#112233");

    expect(() => applyCharacterTheme({
      id: "broken",
      displayName: "Broken",
      accent: "#abcdef",
      accentDeep: "not-a-color",
    })).toThrow(/无效主题颜色/);

    expect(document.documentElement.dataset.characterTheme).toBe("previous");
    expect(document.documentElement.style.getPropertyValue("--paimon-blue")).toBe("#112233");
    clearCharacterTheme();
  });

  it("uses an explicit identity preset instead of inferring from the pack id", () => {
    const presetPack = { ...catalog.packs[0], id: "research-companion" };
    expect(resolveCharacterCopy(presetPack).characterName).toBe("派蒙");

    const genericPack = { ...catalog.packs[0], id: "paimon-impostor", identityPreset: undefined };
    expect(resolveCharacterCopy(genericPack).characterName).toBe("角色伴侣");
  });

  it("applies Chiaki's restrained coral and warm-charcoal palette without purple", () => {
    const theme = resolveCharacterTheme(catalog, "chiaki");
    applyCharacterTheme(theme);
    expect(document.documentElement.dataset.characterTheme).toBe("chiaki");
    expect(document.documentElement.style.getPropertyValue("--paimon-blue")).toBe("#c96f63");
    expect(document.documentElement.style.getPropertyValue("--paimon-blue-deep")).toBe("#514843");
    expect(document.documentElement.style.getPropertyValue("--paimon-blue-rgb")).toBe("201 111 99");
    expect(document.documentElement.style.getPropertyValue("--paimon-navy")).toBe("#302725");
    expect(document.documentElement.style.getPropertyValue("--paimon-gold")).toBe("#c99578");
  });

  it("rejects an unsupported registry schema", () => {
    expect(() => validateCharacterPackCatalog({ schemaVersion: 2 })).toThrow();
  });

  it("does not expose private Windows paths in the runtime catalog", () => {
    expect(JSON.stringify(characterPackCatalogJson)).not.toMatch(/[A-Z]:[\\/]/i);
  });
});
