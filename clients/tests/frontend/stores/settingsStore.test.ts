import { describe, it, expect, beforeEach } from "vitest";
import { useSettingsStore } from "../../../src/stores/settingsStore";
import { useChatStore } from "../../../src/stores/chatStore";
import { sha256Hex } from "../../../src/utils/sha256";

describe("settingsStore", () => {
  it("uses a real SHA-256 digest for local message identifiers", () => {
    expect(sha256Hex("abc"))
      .toBe("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
  });
  beforeEach(() => {
    localStorage.clear();
    useSettingsStore.setState(useSettingsStore.getInitialState());
    useChatStore.setState(useChatStore.getInitialState());
  });

  it("has correct default values", () => {
    const state = useSettingsStore.getState();
    expect(state.settings.pet.visualMode).toBe("sprite");
    expect(state.settings.pet.characterPackId).toBe("paimon");
    expect(state.settings.pet.skinId).toBe("paimon");
    expect(state.settings.pet.themeId).toBe("paimon-research");
    expect(state.settings.pet.showExperimentalCharacterPacks).toBe(true);
    expect(state.settings.pet.scale).toBe(0.7);
    expect(state.settings.ai.hermesGatewayUrl).toBe("");
    expect(state.settings.ai.cameraKeyframeIntervalMs).toBe(60_000);
    expect(state.settings.ai.cameraSessionDurationMinutes).toBe(60);
    expect(state.settings.ai.companionMode).toBe("private");
    expect(state.settings.ai.privateSessionPolicy).toBe("isolated");
    expect(state.settings.general.language).toBe("zh-CN");
    expect(state.settings.general.muted).toBe(false);
    expect(state.settings.voice.inputVolume).toBe(0.8);
    expect(state.settings.voice.outputVolume).toBe(0.8);
    expect(state.settings.voice.voiceProfile).toBe("paimon");
    expect(state.settings.voice.usePairedComputerVoiceNode).toBe(false);
  });

  it("updates pet settings", () => {
    useSettingsStore.getState().updatePetSettings({ scale: 1.5 });
    const state = useSettingsStore.getState();
    expect(state.settings.pet.scale).toBe(1.5);
    expect(state.settings.pet.visualMode).toBe("sprite");
  });

  it("updates Hermes gateway settings", () => {
    useSettingsStore.getState().updateAiSettings({ hermesGatewayUrl: "https://paimon.test" });
    expect(useSettingsStore.getState().settings.ai.hermesGatewayUrl).toBe("https://paimon.test");
  });

  it("persists video interaction cadence and duration", () => {
    useSettingsStore.getState().updateAiSettings({
      cameraKeyframeIntervalMs: 30_000,
      cameraSessionDurationMinutes: 0,
    });
    const ai = useSettingsStore.getState().settings.ai;
    expect(ai.cameraKeyframeIntervalMs).toBe(30_000);
    expect(ai.cameraSessionDurationMinutes).toBe(0);
  });

  it("persists the experimental character-pack preference", () => {
    useSettingsStore.getState().updatePetSettings({ showExperimentalCharacterPacks: false });

    const persisted = JSON.parse(localStorage.getItem("paimon-pet-settings") ?? "{}") as {
      state?: { settings?: { pet?: { showExperimentalCharacterPacks?: boolean } } };
    };
    expect(persisted.state?.settings?.pet?.showExperimentalCharacterPacks).toBe(false);
  });

  it("persists the paired-computer voice preference", () => {
    useSettingsStore.getState().updateVoiceSettings({ usePairedComputerVoiceNode: true });

    const persisted = JSON.parse(localStorage.getItem("paimon-pet-settings") ?? "{}") as {
      state?: { settings?: { voice?: { usePairedComputerVoiceNode?: boolean } } };
    };
    expect(persisted.state?.settings?.voice?.usePairedComputerVoiceNode).toBe(true);
  });

  it("reveals bundled character packs once when migrating legacy settings", async () => {
    localStorage.setItem("paimon-pet-settings", JSON.stringify({
      state: {
        settings: {
          general: { language: "zh-CN" },
          pet: { skinId: "paimon", showExperimentalCharacterPacks: false },
        },
      },
      version: 0,
    }));
    await useSettingsStore.persist.rehydrate();
    expect(useSettingsStore.getState().settings.pet.showExperimentalCharacterPacks).toBe(true);
  });

  it("applies a character pack atomically", () => {
    useSettingsStore.getState().applyCharacterPack({
      pack: {
        id: "test-pack",
        displayName: "Test",
        status: "stable",
        enabled: true,
        binding: { skinId: "test-skin", themeId: "test-theme", voiceProfile: "test-voice" },
        quality: { status: "unverified", checklistVersion: 1 },
        license: { assetLicense: "noassertion", usageScope: "unresolved", notice: "test only" },
      },
      theme: {
        id: "test-theme",
        displayName: "Test theme",
        accent: "#112233",
        accentDeep: "#001122",
      },
      voiceProfile: {
        id: "test-voice",
        displayName: "Test voice",
        enginePolicy: "unconfigured",
      },
    });
    const state = useSettingsStore.getState().settings;
    expect(state.pet.characterPackId).toBe("test-pack");
    expect(state.pet.skinId).toBe("test-skin");
    expect(state.pet.themeId).toBe("test-theme");
    expect(state.voice.voiceProfile).toBe("test-voice");
  });

  it("migrates a legacy skin selection to the same-named character pack", async () => {
    localStorage.setItem("paimon-pet-settings", JSON.stringify({
      state: {
        settings: {
          general: { language: "en", autostart: true },
          pet: { skinId: "paimon-finance" },
        },
      },
      version: 0,
    }));
    await useSettingsStore.persist.rehydrate();
    const pet = useSettingsStore.getState().settings.pet;
    expect(pet.skinId).toBe("paimon-finance");
    expect(pet.characterPackId).toBe("paimon-finance");
    expect(pet.themeId).toBe("paimon-finance");
    expect(useSettingsStore.getState().settings.general.language).toBe("zh-CN");
    expect(useSettingsStore.getState().settings.general.autostart).toBe(false);
  });

  it("has Hermes-only chat defaults", () => {
    const ai = useSettingsStore.getState().settings.ai;
    expect(ai.hermesGatewayUrl).toBe("");
    expect(Object.keys(ai)).toEqual([
      "hermesGatewayUrl",
      "cameraKeyframeIntervalMs",
      "cameraSessionDurationMinutes",
      "companionMode",
      "conversationStyle",
      "chatPersona",
      "privateSessionPolicy",
      "privateConversationId",
    ]);
    expect(ai.privateConversationId).toBe("");
    expect(ai.conversationStyle).toBe("auto");
    expect(ai.chatPersona).toBe("follow-character");
  });

  it("migrates the legacy Setsuna winter character pack into Setsuna's selected skin", async () => {
    localStorage.setItem("paimon-pet-settings", JSON.stringify({
      state: {
        settings: {
          pet: {
            characterPackId: "setsuna-winter",
            skinId: "setsuna-winter",
            themeId: "setsuna",
          },
          voice: { voiceProfile: "setsuna" },
        },
      },
      version: 2,
    }));

    await useSettingsStore.persist.rehydrate();

    const settings = useSettingsStore.getState().settings;
    expect(settings.pet.characterPackId).toBe("setsuna");
    expect(settings.pet.skinId).toBe("setsuna-winter");
    expect(settings.pet.themeId).toBe("setsuna");
    expect(settings.voice.voiceProfile).toBe("setsuna");
  });

  it("toggles muted", () => {
    useSettingsStore.getState().updateGeneral({ muted: true });
    expect(useSettingsStore.getState().settings.general.muted).toBe(true);
  });

  it("resets to defaults", () => {
    useSettingsStore.getState().updatePetSettings({ scale: 2.0 });
    useSettingsStore.getState().updateVoiceSettings({ outputVolume: 0.2 });
    useSettingsStore.getState().resetToDefaults();
    expect(useSettingsStore.getState().settings.pet.scale).toBe(0.7);
    expect(useSettingsStore.getState().settings.voice.outputVolume).toBe(0.8);
  });

  it("hides a deleted message again when shared history is rehydrated", () => {
    const store = useChatStore.getState();
    store.hydrateMessages([{ id: "server-message-1", role: "assistant", text: "可删除记录" }], "session-a");
    const id = useChatStore.getState().messages[0].id;
    useChatStore.getState().removeMessage(id);
    useChatStore.getState().hydrateMessages(
      [{ id: "server-message-1", role: "assistant", text: "可删除记录" }],
      "session-a",
    );
    expect(useChatStore.getState().messages).toEqual([]);
    expect(localStorage.getItem("paimon-pet-hidden-message-ids-v4:session-a"))
      .not.toContain("可删除记录");
    const stored = JSON.parse(
      localStorage.getItem("paimon-pet-hidden-message-ids-v4:session-a") ?? "[]",
    ) as string[];
    expect(stored).toHaveLength(1);
    expect(stored[0]).toMatch(/^[0-9a-f]{64}$/);
    expect(stored[0]).not.toBe("server-message-1");
  });

  it("purges every legacy v3 plaintext signature key", () => {
    localStorage.setItem(
      "paimon-pet-hidden-message-signatures-v3",
      JSON.stringify(["assistant:根会话敏感文本"]),
    );
    localStorage.setItem(
      "paimon-pet-hidden-message-signatures-v3:session-a",
      JSON.stringify(["user:会话 A 敏感文本"]),
    );
    localStorage.setItem(
      "paimon-pet-hidden-message-signatures-v3:session-b",
      JSON.stringify(["assistant:会话 B 敏感文本"]),
    );

    useChatStore.getState().hydrateMessages([], "session-a");

    expect([...Array(localStorage.length)].map((_, index) => localStorage.key(index)))
      .not.toEqual(expect.arrayContaining([
        expect.stringMatching(/^paimon-pet-hidden-message-signatures-v3/),
      ]));
  });

  it("hides only the selected server message when text is duplicated", () => {
    const history = [
      { id: "same-text-a", role: "assistant" as const, text: "相同文本" },
      { id: "same-text-b", role: "assistant" as const, text: "相同文本" },
    ];
    useChatStore.getState().hydrateMessages(history, "session-a");
    useChatStore.getState().removeMessage("same-text-a");
    useChatStore.getState().hydrateMessages(history, "session-a");

    expect(useChatStore.getState().messages.map((message) => message.id)).toEqual([
      "same-text-b",
    ]);
  });

  it("does not hide migrated history in a different canonical session", () => {
    const store = useChatStore.getState();
    store.hydrateMessages([{ role: "assistant", text: "迁移后应恢复" }], "old-session");
    const id = useChatStore.getState().messages[0].id;
    useChatStore.getState().removeMessage(id);

    useChatStore.getState().hydrateMessages(
      [{ role: "assistant", text: "迁移后应恢复" }],
      "new-session",
    );
    expect(useChatStore.getState().messages).toHaveLength(1);
  });

  it("restores history hidden by the 1.4.0 local visibility key", () => {
    localStorage.setItem(
      "paimon-pet-hidden-message-signatures-v2:session-a",
      JSON.stringify(["assistant:升级后应重新显示"]),
    );

    useChatStore.getState().hydrateMessages(
      [{ role: "assistant", text: "升级后应重新显示" }],
      "session-a",
    );

    expect(useChatStore.getState().messages).toHaveLength(1);
  });

  it("restores locally hidden messages from canonical history on demand", () => {
    const history = [{ role: "assistant" as const, text: "共享历史应可恢复" }];
    useChatStore.getState().hydrateMessages(history, "session-a");
    useChatStore.getState().clearMessages();
    useChatStore.getState().hydrateMessages(history, "session-a");
    expect(useChatStore.getState().messages).toEqual([]);

    useChatStore.getState().restoreSharedHistory();
    useChatStore.getState().hydrateMessages(history, "session-a");
    expect(useChatStore.getState().messages).toHaveLength(1);
  });

});
