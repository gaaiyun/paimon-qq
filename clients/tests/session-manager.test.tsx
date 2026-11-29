import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { ComponentProps } from "react";
import characterPacks from "../public/character-packs/index.json";

const conversationState = vi.hoisted(() => ({
  items: [] as Array<{
    id: string;
    title: string;
    model: string;
    created_at: number;
    updated_at: number;
  }>,
}));

const sessionState = vi.hoisted(() => ({
  scope: "canonical" as "canonical" | "private",
  activeSessionId: "canonical-session",
}));

const hermes = vi.hoisted(() => ({
  connectionState: "connected" as const,
  statusText: "共享主对话已就绪",
  sessionFresh: false,
  sendText: vi.fn(),
  sendVision: vi.fn(),
  sendFile: vi.fn(),
  interrupt: vi.fn(),
  reloadSession: vi.fn(),
  createIndependentConversation: vi.fn(),
  listIndependentConversations: vi.fn(),
  openIndependentSession: vi.fn(),
  renameIndependentConversation: vi.fn(),
  deleteIndependentConversation: vi.fn(),
  exportIndependentConversation: vi.fn(),
  importIndependentConversation: vi.fn(),
  deleteIndependentMessage: vi.fn(),
  openCanonicalSession: vi.fn(),
  getModelOptions: vi.fn(),
  setModel: vi.fn(),
  pair: vi.fn(),
  respondApproval: vi.fn(),
}));

vi.mock("../src/hooks/useHermes", () => ({
  useHermes: () => ({
    ...hermes,
    sessionScope: sessionState.scope,
    activeSessionId: sessionState.activeSessionId,
  }),
}));

vi.mock("../src/PhaserWrapper", () => ({
  default: () => null,
}));

vi.mock("../src/components/CameraPanel", () => ({
  CameraPanel: ({ onCapture }: Pick<ComponentProps<typeof import("../src/components/CameraPanel").CameraPanel>, "onCapture">) => (
    <button onClick={() => void onCapture("data:image/png;base64,ZmFrZQ==", { mode: "monitor", sequence: 2 })}>
      送入测试关键帧
    </button>
  ),
}));

vi.mock("../src/services/hermes/speechInput", async (importOriginal) => ({
  ...await importOriginal<typeof import("../src/services/hermes/speechInput")>(),
  recognizeChineseSpeech: vi.fn(),
}));

vi.mock("../src/hooks/useAudio", () => ({
  useAudio: () => ({
    playBase64AudioSequence: vi.fn().mockResolvedValue(undefined),
    stop: vi.fn(),
  }),
}));

vi.mock("../src/services/characterPackService", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../src/services/characterPackService")>();
  return {
    ...actual,
    loadCharacterPackCatalog: vi.fn(() => new Promise(() => {})),
  };
});

import App from "../src/App";
import { resolveCharacterPack, validateCharacterPackCatalog } from "../src/services/characterPackService";
import { characterPersona } from "../src/services/characterPersona";
import { recognizeChineseSpeech } from "../src/services/hermes/speechInput";
import { useChatStore } from "../src/stores/chatStore";
import { useSettingsStore } from "../src/stores/settingsStore";

function conversation(id: string, title: string, model: string, updatedAt: number) {
  return {
    id,
    title,
    model,
    created_at: updatedAt - 60,
    updated_at: updatedAt,
  };
}

async function readBlob(blob: Blob): Promise<string> {
  return await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(reader.error);
    reader.readAsText(blob);
  });
}

describe("independent conversation manager", () => {
  beforeAll(() => {
    Element.prototype.scrollIntoView = vi.fn();
    // jsdom lacks the native dialog methods used by WebView2 and Android WebView.
    HTMLDialogElement.prototype.showModal ??= function () { this.open = true; };
    HTMLDialogElement.prototype.close ??= function () { this.open = false; };
  });

  beforeEach(() => {
    localStorage.clear();
    useChatStore.getState().clearMessages();
    useSettingsStore.getState().resetToDefaults();
    vi.clearAllMocks();
    sessionState.scope = "canonical";
    sessionState.activeSessionId = "canonical-session";
    conversationState.items = [
      conversation("private-1", "研究会话", "grok-4.3", 1_754_000_000),
      conversation("private-2", "生活会话", "grok-4.5", 1_754_100_000),
    ];
    hermes.listIndependentConversations.mockImplementation(async () => (
      conversationState.items.map((item) => ({ ...item }))
    ));
    hermes.openIndependentSession.mockImplementation(async (conversationId: string) => {
      const selected = conversationState.items.find((item) => item.id === conversationId);
      if (!selected) throw new Error("HTTP 404");
      sessionState.scope = "private";
      sessionState.activeSessionId = conversationId;
      return { conversation_id: conversationId, model: selected.model, history: { messages: [] } };
    });
    hermes.openCanonicalSession.mockImplementation(async () => {
      sessionState.scope = "canonical";
      sessionState.activeSessionId = "canonical-session";
      return { session_scope: "canonical", model: "glm-5.2" };
    });
    hermes.createIndependentConversation.mockImplementation(async () => {
      const created = conversation("private-3", "新私密会话", "grok-4.3", 1_754_200_000);
      conversationState.items = [created, ...conversationState.items];
      return created;
    });
    hermes.renameIndependentConversation.mockImplementation(async (id: string, title: string) => {
      const selected = conversationState.items.find((item) => item.id === id)!;
      const renamed = { ...selected, title, updated_at: selected.updated_at + 1 };
      conversationState.items = conversationState.items.map((item) => item.id === id ? renamed : item);
      return renamed;
    });
    hermes.deleteIndependentConversation.mockImplementation(async (id: string) => {
      conversationState.items = conversationState.items.filter((item) => item.id !== id);
    });
    hermes.exportIndependentConversation.mockResolvedValue({
      version: 1,
      package: "encrypted-package",
      title: "不应导出的标题",
      messages: [{ text: "不应导出的明文" }],
    });
    hermes.importIndependentConversation.mockImplementation(async () => {
      const imported = conversation("private-imported", "导入会话", "grok-4.3", 1_754_300_000);
      conversationState.items = [imported, ...conversationState.items];
      return imported;
    });
    hermes.getModelOptions.mockResolvedValue({
      providers: [{ slug: "grok", name: "Grok", authenticated: true, models: ["grok-4.5"] }],
      provider: "grok",
      model: "grok-4.5",
    });
    hermes.setModel.mockResolvedValue({ value: "grok-4.5" });
    hermes.deleteIndependentMessage.mockResolvedValue(undefined);
    vi.spyOn(window, "confirm").mockReturnValue(true);
  });

  it("keeps an offline commission across restarts and only shares a draft when asked", async () => {
    useSettingsStore.getState().updateAiSettings({ chatPersona: "big-fish" });
    const first = render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "冒险手账" }));
    let journal = screen.getByRole("dialog", { name: "冒险手账" });
    fireEvent.change(within(journal).getByLabelText("这次想做哪一件小事？"), { target: { value: "散步看晚霞" } });
    fireEvent.click(within(journal).getByRole("button", { name: "认领委托" }));
    expect(within(journal).getByText("进行中 · 散步看晚霞")).toBeInTheDocument();
    first.unmount();
    render(<App />);
    const composer = screen.getByRole("textbox");
    fireEvent.change(composer, { target: { value: "已有草稿" } });
    fireEvent.click(await screen.findByRole("button", { name: "冒险手账" }));
    journal = screen.getByRole("dialog", { name: "冒险手账" });
    expect(within(journal).getByRole("button", { name: "和大肥鱼商量" })).toBeInTheDocument();
    fireEvent.click(within(journal).getByRole("button", { name: "我做到了" }));
    expect(within(journal).getByText("上次交付 · 散步看晚霞")).toBeInTheDocument();
    fireEvent.click(within(journal).getByRole("button", { name: "聊聊这次交付" }));
    expect(composer).toHaveValue("已有草稿\n我完成了手账里的「散步看晚霞」。想跟你讲讲事情的经过。");
    expect(hermes.sendText).not.toHaveBeenCalled();
  });

  it("keeps the first user bubble in the destination session and submits a duplicated Enter only once", async () => {
    useSettingsStore.getState().updateAiSettings({ companionMode: "private", privateConversationId: "private-1" });
    let ready!: () => void;
    const opening = new Promise<void>((resolve) => { ready = resolve; });
    hermes.openIndependentSession.mockImplementationOnce(async () => {
      await opening;
      sessionState.scope = "private";
      sessionState.activeSessionId = "private-1";
      useChatStore.getState().hydrateMessages([], "private-1");
      return { conversation_id: "private-1", model: "grok-4.5", history: { messages: [] } };
    });
    render(<App />);
    const input = screen.getByRole("textbox");
    fireEvent.change(input, { target: { value: "刚刚看到一片红叶" } });
    fireEvent.keyDown(input, { key: "Enter" });
    fireEvent.keyDown(input, { key: "Enter" });
    await waitFor(() => expect(hermes.openIndependentSession).toHaveBeenCalledTimes(1));
    expect(hermes.sendText).not.toHaveBeenCalled();
    await act(async () => { ready(); });
    await waitFor(() => expect(hermes.sendText).toHaveBeenCalledTimes(1));
    const displayed = useChatStore.getState().messages.filter((message) => message.role === "user");
    expect(displayed).toHaveLength(1);
    expect(displayed[0].text).toBe("刚刚看到一片红叶");
    expect(hermes.sendText.mock.lastCall?.[1]).toBe(displayed[0].id);
    expect(input).toHaveValue("");
  });

  it("preserves a failed draft until manual retry and creates one sent user bubble", async () => {
    useSettingsStore.getState().updateAiSettings({ companionMode: "general" });
    hermes.sendText.mockImplementationOnce(() => { throw new Error("socket closed"); });
    render(<App />);
    const input = screen.getByRole("textbox");
    fireEvent.change(input, { target: { value: "明天一起散步" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(await screen.findByText(/Hermes 连接失败.*socket closed/)).toBeInTheDocument();
    expect(input).toHaveValue("明天一起散步");
    expect(useChatStore.getState().messages.filter((message) => message.role === "user")).toHaveLength(0);
    expect(hermes.sendText).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(input, { key: "Enter" });
    await waitFor(() => expect(input).toHaveValue(""));
    expect(hermes.sendText).toHaveBeenCalledTimes(2);
    expect(useChatStore.getState().messages.filter((message) => message.role === "user")).toHaveLength(1);
  });

  it("resumes a missed riddle and unlocks the next recipe only after a correct guess", async () => {
    const first = render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "冒险手账" }));
    let journal = screen.getByRole("dialog", { name: "冒险手账" });
    fireEvent.click(within(journal).getByRole("button", { name: "苹果" }));
    expect(within(journal).getByText(/和鸡蛋炒成/)).toBeInTheDocument();
    expect(within(journal).queryByRole("button", { name: "下一道谜" })).toBeNull();
    first.unmount();
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "冒险手账" }));
    journal = screen.getByRole("dialog", { name: "冒险手账" });
    expect(within(journal).getByRole("button", { name: "苹果" })).toBeDisabled();
    fireEvent.click(within(journal).getByRole("button", { name: "番茄" }));
    expect(within(journal).getByText(/给营地菜单添一道番茄炒蛋/)).toBeInTheDocument();
    fireEvent.click(within(journal).getByRole("button", { name: "下一道谜" }));
    expect(within(journal).getByRole("button", { name: "土豆" })).toBeEnabled();
    expect(hermes.sendText).not.toHaveBeenCalled();
  });

  it("lists every device-isolated conversation and continues the selected model without a hardcoded switch", async () => {
    useSettingsStore.getState().updateAiSettings({ privateConversationId: "private-1" });
    render(<App />);

    fireEvent.click(await screen.findByRole("button", { name: "管理会话" }));
    const drawer = screen.getByRole("dialog", { name: "会话管理" });
    const research = await within(drawer).findByRole("article", { name: "研究会话" });
    const life = within(drawer).getByRole("article", { name: "生活会话" });
    expect(within(research).getByText("grok-4.3")).toBeInTheDocument();
    expect(within(life).getByText("grok-4.5")).toBeInTheDocument();
    expect(within(research).getByText("已选择")).toBeInTheDocument();
    expect(within(drawer).getByText("设备隔离，不接入 Hermes 记忆或工具")).toBeInTheDocument();
    expect(within(drawer).queryByText(/Hermes 当前只维护一个私密对话入口/)).not.toBeInTheDocument();
    expect(within(drawer).queryByText(/共享长期记忆与工具/)).not.toBeInTheDocument();

    fireEvent.click(within(life).getByRole("button", { name: "继续生活会话" }));

    await waitFor(() => expect(hermes.openIndependentSession).toHaveBeenCalledWith("private-2"));
    expect(hermes.interrupt.mock.invocationCallOrder[0])
      .toBeLessThan(hermes.openIndependentSession.mock.invocationCallOrder[0]);
    expect(useSettingsStore.getState().settings.ai.privateConversationId).toBe("private-2");
    expect(hermes.setModel).not.toHaveBeenCalled();
    expect(await within(drawer).findByText("当前：grok-4.5")).toBeInTheDocument();
  });

  it.each(["private", "canonical"] as const)("changes how the pet responds inside the existing %s session", async (scope) => {
    sessionState.scope = scope;
    sessionState.activeSessionId = scope === "private" ? "private-2" : "canonical-session";
    useSettingsStore.getState().updateAiSettings({
      privateSessionPolicy: scope === "private" ? "isolated" : "canonical",
      privateConversationId: "private-2",
    });
    render(<App />);
    const style = await screen.findByRole("combobox", { name: "陪聊方式" });
    const input = screen.getByRole("textbox");
    for (const [value, label, message] of [
      ["listen", "只听我说", "早会上又没轮到我发言。"],
      ["solve", "一起想办法", "下一次怎么争取？"],
    ]) {
      fireEvent.change(style, { target: { value } });
      fireEvent.change(input, { target: { value: message } });
      fireEvent.keyDown(input, { key: "Enter" });
      await waitFor(() => expect(hermes.sendText).toHaveBeenLastCalledWith(
        expect.stringContaining(`用户选择「${label}」`), expect.any(String),
      ));
      expect(hermes.sendText.mock.lastCall?.[0]).toMatch(message);
      expect(screen.getByText(message)).toBeInTheDocument();
    }
    expect(hermes.openCanonicalSession).not.toHaveBeenCalled();
    expect(hermes.openIndependentSession).not.toHaveBeenCalled();
    expect(hermes.setModel).not.toHaveBeenCalled();
  });

  it.each(["private", "canonical"] as const)("uses the currently selected persona on every turn in the same %s conversation", async (scope) => {
    sessionState.scope = scope;
    sessionState.activeSessionId = scope === "private" ? "private-2" : "canonical-session";
    const settings = useSettingsStore.getState();
    settings.updateAiSettings({
      privateSessionPolicy: scope === "private" ? "isolated" : "canonical",
      privateConversationId: "private-2",
    });
    const catalog = validateCharacterPackCatalog(characterPacks);
    const applyPack = (id: string) => act(() => settings.applyCharacterPack(resolveCharacterPack(catalog, id)));
    render(<App />);
    const selector = await screen.findByRole("combobox", { name: "聊天人格" });
    const input = screen.getByRole("textbox");
    const say = async (text: string, id: string) => {
      fireEvent.change(input, { target: { value: text } });
      fireEvent.keyDown(input, { key: "Enter" });
      await waitFor(() => expect(hermes.sendText.mock.lastCall?.[0]).toContain(text));
      const prompt = hermes.sendText.mock.lastCall?.[0] as string;
      expect(prompt).toContain(characterPersona(id));
      expect(prompt.match(/本轮聊天人设：/g)).toHaveLength(1);
      expect(screen.getByText(text)).toBeInTheDocument();
      expect(screen.queryByText(characterPersona(id), { exact: false })).not.toBeInTheDocument();
      expect(useChatStore.getState().messages.filter((m) => m.role === "user").at(-1)?.text).toBe(text);
    };

    expect(selector).toHaveValue("follow-character");
    await say("早餐吃什么？", "paimon");
    applyPack("chiaki");
    await say("猫又回来啦。", "chiaki");
    fireEvent.change(selector, { target: { value: "big-fish" } });
    await say("午饭要加菜吗？", "big-fish");
    expect(useSettingsStore.getState().settings.voice.voiceProfile).toBe("chiaki");
    applyPack("setsuna-winter");
    await say("换件冬装出门吧。", "big-fish");
    fireEvent.change(selector, { target: { value: "follow-character" } });
    await say("到家了，想听首歌。", "setsuna-winter");
    expect(useSettingsStore.getState().settings.voice.voiceProfile).toBe("setsuna");
    expect(useSettingsStore.getState().settings.pet.characterPackId).toBe("setsuna-winter");
    expect(hermes.openCanonicalSession).not.toHaveBeenCalled();
    expect(hermes.openIndependentSession).not.toHaveBeenCalled();
    expect(hermes.setModel).not.toHaveBeenCalled();
  });

  it("carries the persona through microphone, image, document and video-keyframe inputs", async () => {
    useSettingsStore.getState().updateAiSettings({ privateSessionPolicy: "canonical" });
    vi.mocked(recognizeChineseSpeech).mockResolvedValue({ text: "窗边有只猫。", engine: "system" });
    const { container } = render(<App />);
    const selector = await screen.findByRole("combobox", { name: "聊天人格" });
    fireEvent.change(selector, { target: { value: "big-fish" } });
    const persona = characterPersona("big-fish");
    fireEvent.click(screen.getByTitle("语音输入"));
    await waitFor(() => expect(hermes.sendText).toHaveBeenCalledWith(expect.stringContaining(persona), expect.any(String)));
    expect(screen.getByText("窗边有只猫。")).toBeInTheDocument();

    const upload = container.querySelector<HTMLInputElement>("input.attachment-input")!;
    fireEvent.change(upload, { target: { files: [new File(["fake image"], "cat.png", { type: "image/png" })] } });
    await waitFor(() => expect(hermes.sendVision).toHaveBeenCalledWith(expect.stringContaining(persona), expect.stringMatching(/^data:image\/png;/), undefined, expect.any(String)));
    fireEvent.change(upload, { target: { files: [new File(["note"], "note.txt", { type: "text/plain" })] } });
    await waitFor(() => expect(hermes.sendFile).toHaveBeenCalledWith(expect.stringContaining(persona), expect.stringMatching(/^data:text\/plain;/), "note.txt", expect.any(String)));

    fireEvent.click(screen.getByTitle(/摄像头$/));
    fireEvent.click(await screen.findByRole("button", { name: "送入测试关键帧" }));
    await waitFor(() => expect(hermes.sendVision).toHaveBeenCalledTimes(2));
    expect(hermes.sendVision.mock.lastCall?.[0]).toContain(persona);
    expect(hermes.sendVision.mock.lastCall?.[0]).toContain("第 2 个节流关键帧");
    expect(useChatStore.getState().messages.filter((m) => m.role === "user").every((m) => !m.text.includes(persona))).toBe(true);
  });

  it("creates a new independent conversation and selects its server model", async () => {
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "管理会话" }));
    const drawer = screen.getByRole("dialog", { name: "会话管理" });

    fireEvent.click(await within(drawer).findByRole("button", { name: "新建独立对话" }));

    await waitFor(() => expect(hermes.createIndependentConversation).toHaveBeenCalledWith("新私密会话"));
    expect(hermes.openIndependentSession).toHaveBeenCalledWith("private-3");
    expect(useSettingsStore.getState().settings.ai.privateConversationId).toBe("private-3");
    expect(await within(drawer).findByRole("article", { name: "新私密会话" })).toBeInTheDocument();
    expect(within(drawer).getByText("当前：grok-4.3")).toBeInTheDocument();
  });

  it("renames and deletes only the saved independent id, retaining it after a 404", async () => {
    useSettingsStore.getState().updateAiSettings({ privateConversationId: "private-1" });
    const prompt = vi.spyOn(window, "prompt").mockReturnValue("重命名后");
    hermes.deleteIndependentConversation.mockRejectedValueOnce(new Error("HTTP 404"));
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "管理会话" }));
    const drawer = screen.getByRole("dialog", { name: "会话管理" });
    const research = await within(drawer).findByRole("article", { name: "研究会话" });

    fireEvent.click(within(research).getByRole("button", { name: "重命名研究会话" }));
    await waitFor(() => expect(hermes.renameIndependentConversation)
      .toHaveBeenCalledWith("private-1", "重命名后"));
    expect(prompt).toHaveBeenCalled();

    const renamed = await within(drawer).findByRole("article", { name: "重命名后" });
    fireEvent.click(within(renamed).getByRole("button", { name: "删除重命名后" }));
    await waitFor(() => expect(within(drawer).getByRole("status")).toHaveTextContent("HTTP 404"));
    expect(useSettingsStore.getState().settings.ai.privateConversationId).toBe("private-1");
    expect(within(drawer).getByRole("article", { name: "重命名后" })).toBeInTheDocument();

    fireEvent.click(within(renamed).getByRole("button", { name: "删除重命名后" }));
    await waitFor(() => expect(useSettingsStore.getState().settings.ai.privateConversationId).toBe(""));
    expect(hermes.deleteIndependentConversation.mock.calls).toEqual([
      ["private-1"],
      ["private-1"],
    ]);
    expect(hermes.deleteIndependentConversation).not.toHaveBeenCalledWith("canonical-session");
    expect(within(drawer).queryByRole("article", { name: "重命名后" })).not.toBeInTheDocument();
  });

  it("exports only the encrypted archive and imports it through a local file", async () => {
    useSettingsStore.getState().updateAiSettings({ privateConversationId: "private-1" });
    let downloadedBlob: Blob | undefined;
    Object.defineProperty(URL, "createObjectURL", {
      configurable: true,
      value: vi.fn((blob: Blob) => {
        downloadedBlob = blob;
        return "blob:private-export";
      }),
    });
    Object.defineProperty(URL, "revokeObjectURL", {
      configurable: true,
      value: vi.fn(),
    });
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "管理会话" }));
    const drawer = screen.getByRole("dialog", { name: "会话管理" });
    const research = await within(drawer).findByRole("article", { name: "研究会话" });

    fireEvent.click(within(research).getByRole("button", { name: "导出研究会话" }));
    await waitFor(() => expect(hermes.exportIndependentConversation).toHaveBeenCalledWith("private-1"));
    expect(JSON.parse(await readBlob(downloadedBlob!))).toEqual({
      version: 1,
      package: "encrypted-package",
    });

    const archive = new File(
      [JSON.stringify({ version: 1, package: "encrypted-package" })],
      "private-conversation.paimon-private.json",
      { type: "application/json" },
    );
    fireEvent.change(within(drawer).getByLabelText("导入加密私密会话"), {
      target: { files: [archive] },
    });

    await waitFor(() => expect(hermes.importIndependentConversation).toHaveBeenCalledWith({
      version: 1,
      package: "encrypted-package",
    }));
    expect(useSettingsStore.getState().settings.ai.privateConversationId).toBe("private-imported");
    expect(await within(drawer).findByRole("article", { name: "导入会话" })).toBeInTheDocument();
  });

  it("returns to the canonical conversation only after interrupting the selected private session", async () => {
    sessionState.scope = "private";
    sessionState.activeSessionId = "private-1";
    useSettingsStore.getState().updateAiSettings({ privateConversationId: "private-1" });
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "管理会话" }));
    const drawer = screen.getByRole("dialog", { name: "会话管理" });

    fireEvent.click(within(drawer).getByRole("button", { name: "回到共享主对话" }));

    await waitFor(() => expect(hermes.openCanonicalSession).toHaveBeenCalledTimes(1));
    expect(hermes.interrupt.mock.invocationCallOrder[0])
      .toBeLessThan(hermes.openCanonicalSession.mock.invocationCallOrder[0]);
  });

  it("physically deletes persisted private messages only after the server confirms", async () => {
    sessionState.scope = "private";
    sessionState.activeSessionId = "private-1";
    useChatStore.getState().hydrateMessages([
      { id: "server-message-1", role: "assistant", text: "需要永久删除" },
    ], "private-1");
    hermes.deleteIndependentMessage.mockRejectedValueOnce(new Error("HTTP 503"));
    render(<App />);

    const deleteButton = await screen.findByRole("button", {
      name: "从服务器永久删除这条消息",
    });
    fireEvent.click(deleteButton);
    await waitFor(() => expect(hermes.deleteIndependentMessage).toHaveBeenCalledWith(
      "private-1",
      "server-message-1",
    ));
    expect(screen.getByText("需要永久删除")).toBeInTheDocument();

    fireEvent.click(deleteButton);
    await waitFor(() => expect(screen.queryByText("需要永久删除")).not.toBeInTheDocument());
    expect(hermes.deleteIndependentMessage).toHaveBeenCalledTimes(2);
  });
});
