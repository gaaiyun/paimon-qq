import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MantineProvider } from "@mantine/core";
import type { ReactNode } from "react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { CameraPanel } from "../src/components/CameraPanel";
import { GeneralSettings } from "../src/settings/GeneralSettings";
import { SettingsPanel } from "../src/settings/SettingsPanel";
import { VoiceSettings } from "../src/settings/VoiceSettings";
import { PetSettings } from "../src/settings/PetSettings";
import PhaserWrapper from "../src/PhaserWrapper";
import { useSettingsStore } from "../src/stores/settingsStore";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  Object.defineProperty(window, "innerWidth", { configurable: true, value: 1024 });
  localStorage.clear();
  useSettingsStore.setState(useSettingsStore.getInitialState());
});

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
  class ResizeObserverMock {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  globalThis.ResizeObserver = ResizeObserverMock;
});

function renderWithMantine(node: ReactNode) {
  return render(<MantineProvider env="test">{node}</MantineProvider>);
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

function jsonResponse(value: unknown): Response {
  return new Response(JSON.stringify(value), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function availableSkinFetch(
  characterCatalog: unknown,
  skinIds: string[],
): (input: RequestInfo | URL) => Promise<Response> {
  return async (input) => {
    const url = String(input);
    if (url === "/character-packs/index.json") return jsonResponse(characterCatalog);
    if (url === "/skins/index.json") {
      return jsonResponse({
        skins: skinIds.map((id) => ({
          id,
          displayName: id,
          manifest: `/skins/${id}/manifest.json`,
          preview: `/skins/${id}/preview.webp`,
        })),
      });
    }
    if (url.endsWith("/manifest.json")) return jsonResponse({ schemaVersion: 1 });
    if (url.endsWith("/preview.webp")) {
      return new Response(new Uint8Array([1]), {
        status: 200,
        headers: { "Content-Type": "image/webp" },
      });
    }
    return new Response("missing", { status: 404 });
  };
}

describe("settings capability boundaries", () => {
  it("shows six settings tabs and the current app version", async () => {
    renderWithMantine(<SettingsPanel />);
    expect(screen.getAllByRole("tab")).toHaveLength(6);
    fireEvent.click(screen.getByRole("tab", { name: /关于/ }));
    expect(await screen.findByText("v1.5.2 · Hermes Companion")).toBeTruthy();
    expect(screen.getByText(/旧后端配置不会被应用加载/)).toBeTruthy();
  });

  it("lists paired devices, marks the current one, and shows recent use", async () => {
    const listDevices = vi.fn().mockResolvedValue([
      {
        id: 7,
        name: "派蒙桌面",
        created_at: 1_754_000_000,
        last_seen_at: 1_754_000_100,
        is_current: true,
      },
      {
        id: 8,
        name: "派蒙手机",
        created_at: 1_754_000_200,
        last_seen_at: 1_754_000_300,
        is_current: false,
      },
    ]);
    renderWithMantine(<SettingsPanel listDevices={listDevices} revokeDevice={vi.fn()} />);

    fireEvent.click(screen.getByRole("tab", { name: "设备" }));

    expect(await screen.findByText("派蒙桌面")).toBeTruthy();
    expect(screen.getByText("派蒙手机")).toBeTruthy();
    expect(screen.getByText("当前设备")).toBeTruthy();
    expect(screen.getAllByText(/最近使用：/)).toHaveLength(2);
  });

  it("requires confirmation and only displays a rotated pairing code in memory", async () => {
    const rotatePairingCode = vi.fn().mockResolvedValue("new-one-time-pairing-code");
    renderWithMantine(
      <SettingsPanel
        gatewayContextKey="gateway-a"
        listDevices={vi.fn().mockResolvedValue([])}
        revokeDevice={vi.fn()}
        rotatePairingCode={rotatePairingCode}
      />,
    );
    fireEvent.click(screen.getByRole("tab", { name: "设备" }));

    fireEvent.click(screen.getByRole("button", { name: "轮换配对码" }));
    expect(rotatePairingCode).not.toHaveBeenCalled();
    expect(screen.getByText(/旧配对码会立即失效/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "确认轮换配对码" }));
    await waitFor(() => expect(rotatePairingCode).toHaveBeenCalledWith("gateway-a"));
    expect(await screen.findByText("new-one-time-pairing-code")).toBeTruthy();
  });

  it("ignores a late device response after switching Gateways", async () => {
    const gatewayA = deferred<Array<{
      id: number;
      name: string;
      created_at: number;
      last_seen_at: number;
      is_current: boolean;
    }>>();
    const gatewayB = deferred<Array<{
      id: number;
      name: string;
      created_at: number;
      last_seen_at: number;
      is_current: boolean;
    }>>();
    const view = renderWithMantine(
      <SettingsPanel
        gatewayContextKey="gateway-a"
        listDevices={() => gatewayA.promise}
        revokeDevice={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole("tab", { name: "设备" }));

    view.rerender(
      <MantineProvider env="test">
        <SettingsPanel
          gatewayContextKey="gateway-b"
          listDevices={() => gatewayB.promise}
          revokeDevice={vi.fn()}
        />
      </MantineProvider>,
    );
    await act(async () => {
      gatewayB.resolve([{
        id: 2,
        name: "Gateway B 设备",
        created_at: 1_754_000_000,
        last_seen_at: 1_754_000_100,
        is_current: true,
      }]);
    });
    expect(await screen.findByText("Gateway B 设备")).toBeTruthy();

    await act(async () => {
      gatewayA.resolve([{
        id: 1,
        name: "Gateway A 迟到设备",
        created_at: 1_754_000_000,
        last_seen_at: 1_754_000_100,
        is_current: true,
      }]);
    });
    await waitFor(() => expect(screen.queryByText("Gateway A 迟到设备")).toBeNull());
    expect(screen.getByText("Gateway B 设备")).toBeTruthy();
  });

  it("fails closed when an old device card is clicked after switching Gateways", async () => {
    const revokeGatewayA = vi.fn().mockResolvedValue(undefined);
    const revokeGatewayB = vi.fn().mockResolvedValue(undefined);
    const gatewayB = deferred<never[]>();
    const view = renderWithMantine(
      <SettingsPanel
        gatewayContextKey="gateway-a"
        listDevices={vi.fn().mockResolvedValue([{
          id: 7,
          name: "Gateway A 设备",
          created_at: 1_754_000_000,
          last_seen_at: 1_754_000_100,
          is_current: false,
        }])}
        revokeDevice={revokeGatewayA}
      />,
    );
    fireEvent.click(screen.getByRole("tab", { name: "设备" }));
    const oldButton = await screen.findByRole("button", { name: "注销Gateway A 设备" });

    view.rerender(
      <MantineProvider env="test">
        <SettingsPanel
          gatewayContextKey="gateway-b"
          listDevices={() => gatewayB.promise}
          revokeDevice={revokeGatewayB}
        />
      </MantineProvider>,
    );
    fireEvent.click(oldButton);

    expect(revokeGatewayA).not.toHaveBeenCalled();
    expect(revokeGatewayB).not.toHaveBeenCalled();
    await act(async () => gatewayB.resolve([]));
  });

  it("does not carry an old private-data confirmation to a new Gateway with the same device id", async () => {
    const revokeGatewayA = vi.fn().mockResolvedValue(undefined);
    const revokeGatewayB = vi.fn().mockResolvedValue(undefined);
    const view = renderWithMantine(
      <SettingsPanel
        gatewayContextKey="gateway-a"
        listDevices={vi.fn().mockResolvedValue([{
          id: 7,
          name: "Gateway A 设备",
          created_at: 1_754_000_000,
          last_seen_at: 1_754_000_100,
          is_current: false,
        }])}
        revokeDevice={revokeGatewayA}
      />,
    );
    fireEvent.click(screen.getByRole("tab", { name: "设备" }));
    await screen.findByText("Gateway A 设备");
    fireEvent.click(screen.getByRole("button", { name: "注销并删除Gateway A 设备的私密数据" }));
    const oldConfirm = screen.getByRole("button", { name: "确认注销并删除" });

    view.rerender(
      <MantineProvider env="test">
        <SettingsPanel
          gatewayContextKey="gateway-b"
          listDevices={vi.fn().mockResolvedValue([{
            id: 7,
            name: "Gateway B 设备",
            created_at: 1_754_000_000,
            last_seen_at: 1_754_000_100,
            is_current: false,
          }])}
          revokeDevice={revokeGatewayB}
        />
      </MantineProvider>,
    );
    expect(await screen.findByText("Gateway B 设备")).toBeTruthy();
    expect(screen.queryByRole("alertdialog")).toBeNull();
    fireEvent.click(oldConfirm);

    expect(revokeGatewayA).not.toHaveBeenCalled();
    expect(revokeGatewayB).not.toHaveBeenCalled();
  });

  it("does not let an old Gateway mutation keep the new Gateway busy", async () => {
    const oldMutation = deferred<void>();
    const revokeGatewayA = vi.fn(() => oldMutation.promise);
    const revokeGatewayB = vi.fn().mockResolvedValue(undefined);
    const view = renderWithMantine(
      <SettingsPanel
        gatewayContextKey="gateway-a"
        listDevices={vi.fn().mockResolvedValue([{
          id: 7,
          name: "Gateway A 设备",
          created_at: 1_754_000_000,
          last_seen_at: 1_754_000_100,
          is_current: false,
        }])}
        revokeDevice={revokeGatewayA}
      />,
    );
    fireEvent.click(screen.getByRole("tab", { name: "设备" }));
    fireEvent.click(await screen.findByRole("button", { name: "注销Gateway A 设备" }));
    expect(revokeGatewayA).toHaveBeenCalledTimes(1);

    view.rerender(
      <MantineProvider env="test">
        <SettingsPanel
          gatewayContextKey="gateway-b"
          listDevices={vi.fn().mockResolvedValue([{
            id: 8,
            name: "Gateway B 设备",
            created_at: 1_754_000_000,
            last_seen_at: 1_754_000_100,
            is_current: false,
          }])}
          revokeDevice={revokeGatewayB}
        />
      </MantineProvider>,
    );
    const newGatewayButton = await screen.findByRole("button", { name: "注销Gateway B 设备" });
    expect((newGatewayButton as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(newGatewayButton);
    await waitFor(() => expect(revokeGatewayB).toHaveBeenCalledWith(8, false, "gateway-b"));

    await act(async () => oldMutation.resolve());
  });

  it("requires a second confirmation before deleting a device and its private data", async () => {
    const listDevices = vi.fn()
      .mockResolvedValueOnce([
        {
          id: 8,
          name: "派蒙手机",
          created_at: 1_754_000_200,
          last_seen_at: 1_754_000_300,
          is_current: false,
        },
      ])
      .mockResolvedValueOnce([]);
    const revokeDevice = vi.fn().mockResolvedValue(undefined);
    renderWithMantine(<SettingsPanel listDevices={listDevices} revokeDevice={revokeDevice} />);
    fireEvent.click(screen.getByRole("tab", { name: "设备" }));
    expect(await screen.findByText("派蒙手机")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "注销并删除派蒙手机的私密数据" }));
    expect(revokeDevice).not.toHaveBeenCalled();
    expect(screen.getByText(/不可恢复/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "确认注销并删除" }));
    await waitFor(() => expect(revokeDevice).toHaveBeenCalledWith(8, true));
    await waitFor(() => expect(screen.queryByText("派蒙手机")).toBeNull());
  });

  it("keeps a device visible and reports the error when logout fails", async () => {
    const listDevices = vi.fn().mockResolvedValue([
      {
        id: 8,
        name: "派蒙手机",
        created_at: 1_754_000_200,
        last_seen_at: 1_754_000_300,
        is_current: false,
      },
    ]);
    const revokeDevice = vi.fn().mockRejectedValue(new Error("Gateway offline"));
    renderWithMantine(<SettingsPanel listDevices={listDevices} revokeDevice={revokeDevice} />);
    fireEvent.click(screen.getByRole("tab", { name: "设备" }));
    expect(await screen.findByText("派蒙手机")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "注销派蒙手机" }));

    expect(await screen.findByText(/Gateway offline/)).toBeTruthy();
    expect(screen.getByText("派蒙手机")).toBeTruthy();
    expect(listDevices).toHaveBeenCalledTimes(1);
  });

  it("prompts for pairing again after the current device signs out", async () => {
    const listDevices = vi.fn().mockResolvedValue([
      {
        id: 7,
        name: "派蒙桌面",
        created_at: 1_754_000_000,
        last_seen_at: 1_754_000_100,
        is_current: true,
      },
    ]);
    const revokeDevice = vi.fn().mockResolvedValue(undefined);
    renderWithMantine(<SettingsPanel listDevices={listDevices} revokeDevice={revokeDevice} />);
    fireEvent.click(screen.getByRole("tab", { name: "设备" }));
    expect(await screen.findByText("派蒙桌面")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "注销派蒙桌面" }));

    expect(await screen.findByText("此设备已注销，请重新配对。")) .toBeTruthy();
    expect(listDevices).toHaveBeenCalledTimes(1);
  });

  it("describes independent private conversations as device-isolated without Hermes memory or tools", async () => {
    renderWithMantine(<SettingsPanel />);

    fireEvent.click(screen.getByRole("tab", { name: "Hermes" }));

    expect(await screen.findByText(/设备隔离，不接入 Hermes 记忆或工具/)).toBeTruthy();
    expect(screen.queryByText(/独立对话使用同一个 Hermes Agent、工具和长期记忆/)).toBeNull();
    expect(screen.queryByText(/独立私密对话只隔离短期上下文/)).toBeNull();
  });

  it("uses the selected character identity throughout the settings shell", async () => {
    renderWithMantine(
      <SettingsPanel
        characterCopy={{
          characterName: "千晶",
          title: "和泉千晶",
          subtitle: "安静陪伴 · Hermes",
          settingsTitle: "千晶设置",
          settingsSubtitle: "CHIAKI COMPANION · PRIVATE ROOM",
          inputPlaceholder: "和千晶说点什么…",
          thinkingLabel: "千晶正在想",
          cameraAction: "让千晶看一眼",
          cameraPrompt: "请看看照片。",
          aboutDescription: "和泉千晶角色桌面伴侣",
        }}
      />,
    );
    expect(screen.getByText("千晶设置")).toBeTruthy();
    expect(screen.queryByText("派蒙设置")).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: /关于/ }));
    expect(
      await screen.findByText((_, element) =>
        element?.tagName === "P"
        && element.textContent?.includes("和泉千晶角色桌面伴侣") === true,
      ),
    ).toBeTruthy();
  });

  it("keeps unimplemented language and autostart controls disabled", () => {
    renderWithMantine(<GeneralSettings />);
    expect((screen.getByRole("combobox", { name: "界面语言" }) as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByRole("switch", { name: /桌宠开机自启/ }) as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByRole("combobox", { name: "外观主题" }) as HTMLInputElement).disabled).toBe(false);
  });

  it("shows the paired-computer voice preference on web and mobile without starting it", () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(jsonResponse({
      voice_worker_connected: true,
    }));
    renderWithMantine(<VoiceSettings />);
    expect(screen.getByText(/优先使用系统识别/)).toBeTruthy();
    expect(screen.getByText("播放音量")).toBeTruthy();
    expect(screen.queryByText("麦克风设备")).toBeNull();
    expect(screen.queryByText("持续聆听")).toBeNull();
    expect(screen.getByText("GPT-SoVITS 高质量语音")).toBeTruthy();
    const toggle = screen.getByRole("switch", {
      name: "优先使用已配对电脑上的 GPT-SoVITS",
    }) as HTMLInputElement;
    expect(toggle.checked).toBe(false);
    expect(screen.getByText("未启用")).toBeTruthy();
    expect(screen.getByText(/当前音色档案：paimon/)).toBeTruthy();
    expect(screen.getByText(/关闭时：Noiz 优先，配对电脑 GPT-SoVITS 回退/)).toBeTruthy();
    expect(screen.getByText(/手机只保存配对会话，不保存 Noiz 密钥或语音节点凭据/)).toBeTruthy();
    expect(screen.getByText(/Gateway ↔ 已配对电脑本地语音节点/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "启动高质量语音" })).toBeNull();

    fireEvent.click(toggle);
    expect(useSettingsStore.getState().settings.voice.usePairedComputerVoiceNode).toBe(true);
    expect(screen.getByText(/开启时：配对电脑 GPT-SoVITS 优先，Noiz 回退/)).toBeTruthy();
  });

  it("reports checking and connected from the real gateway voice-worker health", async () => {
    useSettingsStore.getState().updateVoiceSettings({ usePairedComputerVoiceNode: true });
    let finishHealth: ((response: Response) => void) | undefined;
    vi.spyOn(globalThis, "fetch").mockImplementation(() => new Promise<Response>((resolve) => {
      finishHealth = resolve;
    }));

    renderWithMantine(<VoiceSettings />);
    expect(screen.getByText("检测中")).toBeTruthy();
    finishHealth?.(jsonResponse({ voice_worker_connected: true }));

    expect(await screen.findByText("已连接")).toBeTruthy();
    expect(globalThis.fetch).toHaveBeenCalledWith(
      expect.stringMatching(/\/health$/),
      expect.objectContaining({ credentials: "include" }),
    );
  });

  it("shows cloud Noiz availability separately from the paired local worker", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(jsonResponse({
      voice_worker_connected: false,
      voice_ready: true,
      voice_cloud_enabled: true,
      voice_cloud_profiles: ["paimon"],
    }));

    renderWithMantine(<VoiceSettings />);

    expect(await screen.findByText("Noiz 在线")).toBeTruthy();
  });

  it("reports unavailable when the paired computer voice worker is offline", async () => {
    useSettingsStore.getState().updateVoiceSettings({ usePairedComputerVoiceNode: true });
    vi.spyOn(globalThis, "fetch").mockResolvedValue(jsonResponse({
      voice_worker_connected: false,
    }));

    renderWithMantine(<VoiceSettings />);

    expect(await screen.findByText("不可用")).toBeTruthy();
    expect(screen.getByText(/不会在手机本机加载模型/)).toBeTruthy();
    expect(screen.getByText(/本次语音会自动回退 Noiz/)).toBeTruthy();
  });

  it("keeps the experimental-pack filter after settings remount", async () => {
    const catalogBody = JSON.stringify({
      schemaVersion: 1,
      defaultPackId: "stable",
      themes: [{ id: "theme", displayName: "Theme", accent: "#112233", accentDeep: "#001122" }],
      voiceProfiles: [{ id: "voice", displayName: "Voice", enginePolicy: "unconfigured" }],
      packs: [
        {
          id: "stable", displayName: "Stable", status: "stable", enabled: true,
          binding: { skinId: "stable", themeId: "theme", voiceProfile: "voice" },
          quality: { status: "unverified", checklistVersion: 1 },
          license: { assetLicense: "noassertion", usageScope: "unresolved", notice: "test" },
        },
        {
          id: "experimental", displayName: "Experimental", status: "experimental", enabled: true,
          binding: { skinId: "experimental", themeId: "theme", voiceProfile: "voice" },
          quality: { status: "unverified", checklistVersion: 1 },
          license: { assetLicense: "noassertion", usageScope: "unresolved", notice: "test" },
        },
      ],
    });
    vi.spyOn(globalThis, "fetch").mockImplementation(availableSkinFetch(
      JSON.parse(catalogBody),
      ["stable", "experimental"],
    ));

    const first = renderWithMantine(<PetSettings />);
    const toggle = await screen.findByRole("switch", { name: /显示实验角色包/ });
    expect((toggle as HTMLInputElement).checked).toBe(true);
    fireEvent.click(toggle);
    expect(useSettingsStore.getState().settings.pet.showExperimentalCharacterPacks).toBe(false);
    first.unmount();

    renderWithMantine(<PetSettings />);
    expect((await screen.findByRole("switch", { name: /显示实验角色包/ }) as HTMLInputElement).checked)
      .toBe(false);
    fireEvent.click(screen.getByRole("combobox", { name: "角色包" }));
    expect(screen.queryByRole("option", { name: "Experimental" })).toBeNull();
  });

  it("keeps preview skin cards keyboard-scrollable at narrow width and persists the selection", async () => {
    Object.defineProperty(window, "innerWidth", { configurable: true, value: 360 });
    window.dispatchEvent(new Event("resize"));
    const catalog = {
      schemaVersion: 1,
      defaultPackId: "paimon",
      themes: [{ id: "theme", displayName: "Theme", accent: "#112233", accentDeep: "#001122" }],
      voiceProfiles: [{ id: "voice", displayName: "Voice", enginePolicy: "unconfigured" }],
      packs: [{
        id: "paimon", displayName: "千晶", status: "stable", enabled: true,
        binding: { skinId: "chiaki", themeId: "theme", voiceProfile: "voice" },
        skinIds: ["chiaki", "chiaki-formula-coda"],
        quality: { status: "unverified", checklistVersion: 1 },
        license: { assetLicense: "noassertion", usageScope: "unresolved", notice: "test" },
      }],
    };
    vi.spyOn(globalThis, "fetch").mockImplementation(availableSkinFetch(
      catalog,
      ["chiaki", "chiaki-formula-coda"],
    ));

    const first = renderWithMantine(<PetSettings />);
    const skinRegion = await screen.findByRole("region", { name: "角色皮肤选项" });
    const originalCard = screen.getByRole("button", { name: "chiaki" });
    const formulaCard = screen.getByRole("button", { name: "chiaki-formula-coda" });

    expect(skinRegion.getAttribute("tabindex")).toBe("0");
    expect(originalCard.getAttribute("aria-pressed")).toBe("true");
    expect(formulaCard.getAttribute("aria-pressed")).toBe("false");
    expect(formulaCard.querySelector('img[src="/skins/chiaki-formula-coda/preview.webp"]'))
      .not.toBeNull();

    fireEvent.click(formulaCard);

    expect(useSettingsStore.getState().settings.pet.skinId).toBe("chiaki-formula-coda");
    expect(useSettingsStore.getState().settings.pet.characterPackId).toBe("paimon");
    expect(formulaCard.getAttribute("aria-pressed")).toBe("true");
    expect(localStorage.getItem("paimon-pet-settings")).toContain("chiaki-formula-coda");

    first.unmount();
    renderWithMantine(<PetSettings />);
    expect((await screen.findByRole("button", { name: "chiaki-formula-coda" }))
      .getAttribute("aria-pressed")).toBe("true");
  });

  it("hides a character pack already represented by another character's skin variants", async () => {
    const catalog = {
      schemaVersion: 1,
      defaultPackId: "setsuna",
      themes: [{ id: "setsuna", displayName: "Theme", accent: "#112233", accentDeep: "#001122" }],
      voiceProfiles: [{ id: "setsuna", displayName: "Voice", enginePolicy: "unconfigured" }],
      packs: [
        {
          id: "setsuna", displayName: "小木曾雪菜", status: "stable", enabled: true,
          binding: { skinId: "setsuna", themeId: "setsuna", voiceProfile: "setsuna" },
          skinIds: ["setsuna", "setsuna-winter"],
          quality: { status: "unverified", checklistVersion: 1 },
          license: { assetLicense: "noassertion", usageScope: "unresolved", notice: "test" },
        },
        {
          id: "setsuna-winter", displayName: "雪菜冬装角色", status: "stable", enabled: true,
          binding: { skinId: "setsuna-winter", themeId: "setsuna", voiceProfile: "setsuna" },
          quality: { status: "unverified", checklistVersion: 1 },
          license: { assetLicense: "noassertion", usageScope: "unresolved", notice: "test" },
        },
      ],
    };
    vi.spyOn(globalThis, "fetch").mockImplementation(availableSkinFetch(
      catalog,
      ["setsuna", "setsuna-winter"],
    ));

    renderWithMantine(<PetSettings />);
    const select = await screen.findByRole("combobox", { name: "角色包" });
    fireEvent.click(select);

    expect(await screen.findByRole("option", { name: "小木曾雪菜" })).toBeTruthy();
    expect(screen.queryByRole("option", { name: "雪菜冬装角色" })).toBeNull();
  });

  it("shows a character-pack resolve error without changing settings", async () => {
    const catalog = {
      schemaVersion: 1,
      defaultPackId: "paimon",
      themes: [{ id: "theme", displayName: "Theme", accent: "#112233", accentDeep: "#001122" }],
      voiceProfiles: [],
      packs: [{
        id: "broken", displayName: "Broken", status: "stable", enabled: true,
        binding: { skinId: "broken", themeId: "theme", voiceProfile: "missing" },
        quality: { status: "unverified", checklistVersion: 1 },
        license: { assetLicense: "noassertion", usageScope: "unresolved", notice: "test" },
      }],
    };
    vi.spyOn(globalThis, "fetch").mockImplementation(availableSkinFetch(catalog, ["broken"]));

    renderWithMantine(<PetSettings />);
    const select = await screen.findByRole("combobox", { name: "角色包" });
    fireEvent.click(select);
    fireEvent.click(await screen.findByRole("option", { name: "Broken" }));

    expect(await screen.findByText(/绑定不完整/)).toBeTruthy();
    expect(useSettingsStore.getState().settings.pet.characterPackId).toBe("paimon");
  });
});

describe("skin failure boundary", () => {
  it("shows a neutral non-clickable empty state when the skin cannot load", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("offline"));
    render(<PhaserWrapper onClick={vi.fn()} clickThrough={false} />);

    expect(await screen.findByText("角色外观暂时无法加载，请在设置中重试。")).toBeTruthy();
    expect(screen.queryByRole("img")).toBeNull();
  });
});

describe("camera capability boundary", () => {
  it("shows a readable error without attempting capture when camera APIs are absent", async () => {
    const onCapture = vi.fn();
    render(<CameraPanel onClose={vi.fn()} onCapture={onCapture} />);
    expect(await screen.findByText(/不支持摄像头访问/)).toBeTruthy();
    expect(onCapture).not.toHaveBeenCalled();
    expect((screen.getByRole("button", { name: "拍照并询问角色伴侣" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "开始视频互动" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("keeps voice, text, transcript, reply, and keyframe controls inside the video panel", () => {
    const onVoiceInput = vi.fn();
    const onTextInput = vi.fn();
    render(
      <CameraPanel
        onClose={vi.fn()}
        onCapture={vi.fn()}
        onVoiceInput={onVoiceInput}
        onTextInput={onTextInput}
        userTranscript="帮我看看桌面"
        assistantText="**收到**，我正在看。"
      />,
    );

    expect(screen.getByText("帮我看看桌面")).toBeTruthy();
    expect(screen.getByText("收到")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "语音输入" }));
    expect(onVoiceInput).toHaveBeenCalledOnce();

    fireEvent.change(screen.getByRole("textbox", { name: "视频互动文字输入" }), {
      target: { value: "这里有什么变化？" },
    });
    fireEvent.click(screen.getByRole("button", { name: "发送" }));
    expect(onTextInput).toHaveBeenCalledWith("这里有什么变化？");

    const shortMode = screen.getByRole("button", { name: "短时 30 秒" });
    fireEvent.click(shortMode);
    expect(shortMode.className).toContain("active");

    const unlimited = screen.getByRole("button", { name: "不限" });
    fireEvent.click(unlimited);
    expect(unlimited.className).toContain("active");
  });

  it("allows voice capture to interrupt an in-flight video keyframe", () => {
    const onVoiceInput = vi.fn();
    const { rerender } = render(
      <CameraPanel
        onClose={vi.fn()}
        onCapture={vi.fn()}
        onVoiceInput={onVoiceInput}
        interactionBusy
      />,
    );

    const busyVoice = screen.getByRole("button", { name: "语音输入" }) as HTMLButtonElement;
    expect(busyVoice.disabled).toBe(false);
    fireEvent.click(busyVoice);
    expect(onVoiceInput).toHaveBeenCalledTimes(1);

    rerender(
      <CameraPanel
        onClose={vi.fn()}
        onCapture={vi.fn()}
        onVoiceInput={onVoiceInput}
        interactionBusy
        recording
        speechStatus="本机 Whisper 录音中"
      />,
    );
    const stopVoice = screen.getByRole("button", { name: "停止录音" }) as HTMLButtonElement;
    expect(stopVoice.disabled).toBe(false);
  });
});
