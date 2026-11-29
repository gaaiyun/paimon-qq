import { act, render, renderHook, waitFor } from "@testing-library/react";
import { useEffect } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useHermes } from "../src/hooks/useHermes";
import { useChatStore } from "../src/stores/chatStore";
import { usePetStore } from "../src/stores/petStore";

class FakeWebSocket {
  static readonly OPEN = 1;
  static latest: FakeWebSocket | null = null;

  readonly sent: string[] = [];
  readyState = FakeWebSocket.OPEN;
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  onclose: (() => void) | null = null;

  constructor() {
    FakeWebSocket.latest = this;
    queueMicrotask(() => this.onopen?.());
  }

  send(value: string) {
    const frame = JSON.parse(value) as { type?: string };
    if (frame.type !== "auth.ticket") this.sent.push(value);
  }
  close() { this.readyState = 3; }
  emit(frame: Record<string, unknown>) {
    this.onmessage?.({ data: JSON.stringify(frame) });
  }
}

afterEach(() => {
  vi.unstubAllGlobals();
  FakeWebSocket.latest = null;
  useChatStore.setState({ messages: [], isTyping: false, historySessionId: "" });
  usePetStore.setState({ state: "idle" });
});

describe("Hermes interrupted turn", () => {
  it("keeps device-management callbacks stable across connection state renders", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ ticket: "test-ticket" }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    )));
    vi.stubGlobal("WebSocket", FakeWebSocket);
    const { result, unmount } = renderHook(() => useHermes(
      true,
      "https://companion.test",
    ));
    await waitFor(() => expect(FakeWebSocket.latest).not.toBeNull());
    const listDevices = result.current.listDevices;
    const revokeDevice = result.current.revokeDevice;

    act(() => {
      FakeWebSocket.latest!.emit({
        type: "session.ready",
        session_id: "canonical-session",
        payload: { history: { messages: [] } },
      });
    });
    await waitFor(() => expect(result.current.connectionState).toBe("connected"));

    expect(result.current.listDevices).toBe(listDevices);
    expect(result.current.revokeDevice).toBe(revokeDevice);
    unmount();
  });

  it("binds device operations to the newly rendered Gateway before child effects run", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input));
      if (url.pathname === "/api/ws-ticket") {
        return new Response(JSON.stringify({ ticket: `${url.host}-ticket` }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.pathname === "/api/devices") {
        return new Response(JSON.stringify([{
          id: 1,
          name: url.host,
          created_at: 1_754_000_000,
          last_seen_at: 1_754_000_100,
          is_current: true,
        }]), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("WebSocket", FakeWebSocket);
    const onDevices = vi.fn();
    const onError = vi.fn();

    function DeviceConsumer({ hermes }: { hermes: ReturnType<typeof useHermes> }) {
      useEffect(() => {
        void hermes.listDevices(hermes.gatewayContextKey).then(onDevices, onError);
      }, [hermes.gatewayContextKey, hermes.listDevices]);
      return null;
    }

    function Harness({ gatewayUrl }: { gatewayUrl: string }) {
      const hermes = useHermes(true, gatewayUrl);
      return <DeviceConsumer hermes={hermes} />;
    }

    const view = render(<Harness gatewayUrl="https://gateway-a.test" />);
    await waitFor(() => expect(onDevices).toHaveBeenCalledWith([
      expect.objectContaining({ name: "gateway-a.test" }),
    ]));

    view.rerender(<Harness gatewayUrl="https://gateway-b.test" />);
    await waitFor(() => expect(onDevices).toHaveBeenLastCalledWith([
      expect.objectContaining({ name: "gateway-b.test" }),
    ]));
    expect(onError).not.toHaveBeenCalled();
    view.unmount();
  });

  it("closes the live socket and updates the main state after self-revocation", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/ws-ticket")) {
        return new Response(JSON.stringify({ ticket: "test-ticket" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/api/devices") && init?.method !== "DELETE") {
        return new Response(JSON.stringify([{
          id: 7,
          name: "当前设备",
          created_at: 1_754_000_000,
          last_seen_at: 1_754_000_100,
          is_current: true,
        }]), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      if (url.endsWith("/api/devices/7") && init?.method === "DELETE") {
        return new Response(null, { status: 204 });
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("WebSocket", FakeWebSocket);
    const { result, unmount } = renderHook(() => useHermes(
      true,
      "https://companion.test",
    ));
    await waitFor(() => expect(FakeWebSocket.latest).not.toBeNull());
    const socket = FakeWebSocket.latest!;
    act(() => {
      socket.emit({
        type: "session.ready",
        session_id: "canonical-session",
        payload: { history: { messages: [] } },
      });
    });
    await waitFor(() => expect(result.current.connectionState).toBe("connected"));

    await act(async () => {
      await result.current.listDevices();
      await result.current.revokeDevice(7, false);
    });

    expect(socket.readyState).toBe(3);
    expect(result.current.connectionState).toBe("pairing_required");
    unmount();
  });

  it("finishes another device's canonical turn but isolates every canonical auxiliary event while private", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ ticket: "test-ticket" }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    )));
    vi.stubGlobal("WebSocket", FakeWebSocket);
    const onAssistantComplete = vi.fn();
    const { result, unmount } = renderHook(() => useHermes(
      true,
      "https://companion.test",
      { onAssistantComplete },
    ));
    await waitFor(() => expect(FakeWebSocket.latest).not.toBeNull());

    act(() => {
      FakeWebSocket.latest!.emit({
        type: "session.ready",
        session_id: "canonical-session",
        payload: { session_scope: "canonical", history: { messages: [] } },
      });
      FakeWebSocket.latest!.emit({
        type: "message.start",
        request_id: "other-device-turn",
        session_id: "canonical-session",
        payload: {},
      });
      FakeWebSocket.latest!.emit({
        type: "message.delta",
        request_id: "other-device-turn",
        session_id: "canonical-session",
        payload: { text: "跨设备流式" },
      });
      FakeWebSocket.latest!.emit({
        type: "message.complete",
        request_id: "other-device-turn",
        session_id: "canonical-session",
        payload: { text: "跨设备完成" },
      });
    });

    expect(useChatStore.getState().messages.at(-1)?.text).toBe("跨设备完成");
    expect(useChatStore.getState().isTyping).toBe(false);
    expect(onAssistantComplete).toHaveBeenCalledWith("跨设备完成");

    act(() => {
      FakeWebSocket.latest!.emit({
        type: "independent.session.ready",
        session_id: "private-1",
        payload: {
          conversation_id: "private-1",
          history: { messages: [{ role: "assistant", text: "私密历史" }] },
        },
      });
      result.current.sendText("继续私密对话", "local-private-user");
    });
    const privateRequest = JSON.parse(FakeWebSocket.latest!.sent.at(-1)!) as {
      request_id: string;
    };
    act(() => {
      FakeWebSocket.latest!.emit({
        type: "independent.message.start",
        request_id: privateRequest.request_id,
        session_id: "private-1",
        payload: { conversation_id: "private-1", user_id: "private-user-server" },
      });
    });

    const privateMessages = useChatStore.getState().messages;
    const privateStatus = result.current.statusText;
    expect(useChatStore.getState().isTyping).toBe(true);
    expect(usePetStore.getState().state).toBe("thinking");

    for (const frame of [
      { type: "message.start", payload: {} },
      { type: "message.delta", payload: { text: "不应出现" } },
      { type: "message.complete", payload: { text: "不应完成" } },
      { type: "tool.start", payload: { name: "canonical-tool" } },
      { type: "tool.progress", payload: { name: "canonical-tool" } },
      { type: "tool.complete", payload: {} },
      { type: "clarify.request", payload: { question: "不应出现的澄清" } },
      { type: "approval.request", payload: {} },
      { type: "security.blocked", payload: {} },
      { type: "session.interrupted", payload: { status: "interrupted" } },
    ]) {
      act(() => {
        FakeWebSocket.latest!.emit({
          ...frame,
          request_id: "other-device-late",
          session_id: "canonical-session",
        });
      });

      expect(useChatStore.getState().messages).toEqual(privateMessages);
      expect(useChatStore.getState().isTyping).toBe(true);
      expect(usePetStore.getState().state).toBe("thinking");
      expect(result.current.statusText).toBe(privateStatus);
    }

    act(() => {
      FakeWebSocket.latest!.emit({
        type: "independent.message.complete",
        request_id: privateRequest.request_id,
        session_id: "private-1",
        payload: { conversation_id: "private-1", text: "私密完成" },
      });
    });

    expect(useChatStore.getState().messages.at(-1)?.text).toBe("私密完成");
    expect(useChatStore.getState().isTyping).toBe(false);
    expect(onAssistantComplete).toHaveBeenLastCalledWith("私密完成");
    expect(result.current.statusText).toBe("已同步");
    unmount();
  });

  it("continues consuming canonical auxiliary events in canonical scope", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ ticket: "test-ticket" }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    )));
    vi.stubGlobal("WebSocket", FakeWebSocket);
    const { result, unmount } = renderHook(() => useHermes(
      true,
      "https://companion.test",
    ));
    await waitFor(() => expect(FakeWebSocket.latest).not.toBeNull());

    act(() => {
      FakeWebSocket.latest!.emit({
        type: "session.ready",
        session_id: "canonical-session",
        payload: { session_scope: "canonical", history: { messages: [] } },
      });
      FakeWebSocket.latest!.emit({
        type: "tool.start",
        session_id: "canonical-session",
        payload: { name: "canonical-tool" },
      });
    });
    expect(usePetStore.getState().state).toBe("working");
    expect(result.current.statusText).toBe("正在使用工具：canonical-tool");

    act(() => {
      FakeWebSocket.latest!.emit({
        type: "tool.complete",
        session_id: "canonical-session",
        payload: {},
      });
    });
    expect(usePetStore.getState().state).toBe("thinking");
    expect(result.current.statusText).toBe("工具执行完成");

    act(() => {
      FakeWebSocket.latest!.emit({
        type: "clarify.request",
        session_id: "canonical-session",
        payload: { question: "请补充信息" },
      });
      FakeWebSocket.latest!.emit({
        type: "approval.request",
        session_id: "canonical-session",
        payload: {},
      });
      FakeWebSocket.latest!.emit({
        type: "security.blocked",
        session_id: "canonical-session",
        payload: {},
      });
    });
    expect(usePetStore.getState().state).toBe("waiting");
    expect(useChatStore.getState().messages.map((message) => message.text)).toEqual([
      "请补充信息",
      "需要你的确认才能继续执行这一步。",
      "这一步涉及密码或管理员权限，请到服务器管理端处理。",
    ]);

    act(() => {
      FakeWebSocket.latest!.emit({
        type: "session.interrupted",
        session_id: "canonical-session",
        payload: { status: "interrupted" },
      });
    });
    expect(usePetStore.getState().state).toBe("idle");
    expect(result.current.statusText).toBe("已停止本轮生成");
    unmount();
  });

  it("clears the local thinking state after the server stops a turn", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ ticket: "test-ticket" }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    )));
    vi.stubGlobal("WebSocket", FakeWebSocket);

    const { result, unmount } = renderHook(() => useHermes(
      true,
      "https://companion.test",
      {},
      "雪菜",
    ));

    await waitFor(() => expect(FakeWebSocket.latest).not.toBeNull());
    act(() => {
      FakeWebSocket.latest!.emit({
        type: "session.ready",
        session_id: "canonical-session",
        payload: { history: { messages: [] } },
      });
      FakeWebSocket.latest!.emit({ type: "prompt.accepted", payload: {} });
    });
    expect(useChatStore.getState().isTyping).toBe(true);
    expect(usePetStore.getState().state).toBe("thinking");

    act(() => {
      FakeWebSocket.latest!.emit({
        type: "session.interrupted",
        payload: { status: "interrupted" },
      });
    });

    expect(useChatStore.getState().isTyping).toBe(false);
    expect(usePetStore.getState().state).toBe("idle");
    expect(result.current.statusText).toBe("已停止本轮生成");
    unmount();
  });

  it("hydrates the active isolated session scope and fresh state", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ ticket: "test-ticket" }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    )));
    vi.stubGlobal("WebSocket", FakeWebSocket);

    const { result, unmount } = renderHook(() => useHermes(
      true,
      "https://companion.test",
    ));
    await waitFor(() => expect(FakeWebSocket.latest).not.toBeNull());
    act(() => {
      FakeWebSocket.latest!.emit({
        type: "session.ready",
        session_id: "private-session",
        payload: {
          session_scope: "private",
          fresh: true,
          history: { messages: [] },
        },
      });
    });

    expect(result.current.sessionScope).toBe("private");
    expect(result.current.sessionFresh).toBe(true);
    expect(result.current.activeSessionId).toBe("private-session");
    expect(result.current.statusText).toContain("私密对话已就绪");
    unmount();
  });

  it("routes images through the independent conversation protocol in private scope", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ ticket: "test-ticket" }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    )));
    vi.stubGlobal("WebSocket", FakeWebSocket);

    const { result, unmount } = renderHook(() => useHermes(
      true,
      "https://companion.test",
    ));
    await waitFor(() => expect(FakeWebSocket.latest).not.toBeNull());
    act(() => {
      FakeWebSocket.latest!.emit({
        type: "independent.session.ready",
        session_id: "private-1",
        payload: { conversation_id: "private-1", history: { messages: [] } },
      });
    });
    await waitFor(() => expect(result.current.activeSessionId).toBe("private-1"));

    let completion!: Promise<void>;
    act(() => {
      completion = result.current.sendVision(
        "看一下",
        "data:image/jpeg;base64,AA==",
      );
    });
    void completion.catch(() => undefined);
    const submitted = JSON.parse(FakeWebSocket.latest!.sent[0]) as {
      request_id: string;
      type: string;
      payload: Record<string, unknown>;
    };
    expect(submitted).toMatchObject({
      type: "independent.vision.submit",
      payload: { conversation_id: "private-1" },
    });
    act(() => {
      FakeWebSocket.latest!.emit({
        type: "independent.message.complete",
        request_id: submitted.request_id,
        payload: { text: "看到了" },
      });
    });
    await expect(completion).resolves.toBeUndefined();
    unmount();
  });

  it("interrupts an independent provider turn and rejects its pending attachment", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ ticket: "test-ticket" }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    )));
    vi.stubGlobal("WebSocket", FakeWebSocket);

    const { result, unmount } = renderHook(() => useHermes(
      true,
      "https://companion.test",
    ));
    await waitFor(() => expect(FakeWebSocket.latest).not.toBeNull());
    act(() => {
      FakeWebSocket.latest!.emit({
        type: "independent.session.ready",
        session_id: "private-1",
        payload: { conversation_id: "private-1", history: { messages: [] } },
      });
    });

    let attachment!: Promise<void>;
    let interruption!: Promise<void>;
    const localUserId = useChatStore.getState().addMessage("user", "看一下");
    act(() => {
      attachment = result.current.sendVision(
        "看一下",
        "data:image/jpeg;base64,AA==",
        undefined,
        localUserId,
      );
      interruption = result.current.interrupt();
    });
    void attachment.catch(() => undefined);
    const submitted = FakeWebSocket.latest!.sent.map((value) => JSON.parse(value)) as Array<{
      type: string;
      request_id: string;
    }>;
    expect(submitted.map((frame) => frame.type)).toEqual([
      "independent.vision.submit",
      "independent.turn.interrupt",
    ]);

    act(() => {
      FakeWebSocket.latest!.emit({
        type: "independent.turn.aborted",
        request_id: submitted[1].request_id,
        session_id: "private-1",
        payload: {
          aborted: 1,
          target_request_ids: [submitted[0].request_id],
          user_message_ids: {
            [submitted[0].request_id]: "server-user-interrupted",
          },
        },
      });
    });

    await expect(interruption).resolves.toBeUndefined();
    await expect(attachment).rejects.toThrow("本回合已中断");
    expect(useChatStore.getState().isTyping).toBe(false);
    expect(useChatStore.getState().messages).toEqual(expect.arrayContaining([
      expect.objectContaining({ id: "server-user-interrupted", serverPersisted: true }),
    ]));
    expect(result.current.statusText).toBe("私密会话本轮已中断");
    unmount();
  });

  it("replaces private local message ids with server ids after completion", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ ticket: "test-ticket" }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    )));
    vi.stubGlobal("WebSocket", FakeWebSocket);

    const { result, unmount } = renderHook(() => useHermes(
      true,
      "https://companion.test",
    ));
    await waitFor(() => expect(FakeWebSocket.latest).not.toBeNull());
    act(() => {
      FakeWebSocket.latest!.emit({
        type: "independent.session.ready",
        session_id: "private-1",
        payload: { conversation_id: "private-1", history: { messages: [] } },
      });
    });
    const localUserId = useChatStore.getState().addMessage("user", "你好");
    act(() => result.current.sendText("你好", localUserId));
    const submitted = JSON.parse(FakeWebSocket.latest!.sent[0]) as { request_id: string };

    act(() => {
      FakeWebSocket.latest!.emit({
        type: "independent.message.start",
        request_id: submitted.request_id,
        session_id: "private-1",
        payload: { user_id: "server-user-1" },
      });
      expect(useChatStore.getState().messages).toEqual(expect.arrayContaining([
        expect.objectContaining({ id: "server-user-1", serverPersisted: true }),
      ]));
      FakeWebSocket.latest!.emit({
        type: "independent.message.complete",
        request_id: submitted.request_id,
        session_id: "private-1",
        payload: {
          user_id: "server-user-1",
          id: "server-assistant-1",
          text: "你好呀",
        },
      });
    });

    expect(useChatStore.getState().messages).toEqual([
      expect.objectContaining({ id: "server-user-1", serverPersisted: true, text: "你好" }),
      expect.objectContaining({
        id: "server-assistant-1",
        serverPersisted: true,
        text: "你好呀",
      }),
    ]);
    unmount();
  });

  it("routes documents through the independent conversation protocol in private scope", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ ticket: "test-ticket" }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    )));
    vi.stubGlobal("WebSocket", FakeWebSocket);

    const { result, unmount } = renderHook(() => useHermes(
      true,
      "https://companion.test",
    ));
    await waitFor(() => expect(FakeWebSocket.latest).not.toBeNull());
    act(() => {
      FakeWebSocket.latest!.emit({
        type: "independent.session.ready",
        session_id: "private-1",
        payload: { conversation_id: "private-1", history: { messages: [] } },
      });
    });
    await waitFor(() => expect(result.current.activeSessionId).toBe("private-1"));

    let completion!: Promise<void>;
    act(() => {
      completion = result.current.sendFile(
        "总结附件",
        "data:text/plain;base64,5rWL6K+V",
        "notes.txt",
      );
    });
    void completion.catch(() => undefined);
    const submitted = JSON.parse(FakeWebSocket.latest!.sent[0]) as {
      request_id: string;
      type: string;
      payload: Record<string, unknown>;
    };
    expect(submitted).toMatchObject({
      type: "independent.file.submit",
      payload: { conversation_id: "private-1" },
    });
    act(() => {
      FakeWebSocket.latest!.emit({
        type: "independent.message.complete",
        request_id: submitted.request_id,
        payload: { text: "完成" },
      });
    });
    await expect(completion).resolves.toBeUndefined();
    unmount();
  });

  it("rejects private image submissions when the active conversation id is missing", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ ticket: "test-ticket" }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    )));
    vi.stubGlobal("WebSocket", FakeWebSocket);

    const { result, unmount } = renderHook(() => useHermes(
      true,
      "https://companion.test",
    ));
    await waitFor(() => expect(FakeWebSocket.latest).not.toBeNull());
    act(() => {
      FakeWebSocket.latest!.emit({
        type: "independent.session.ready",
        payload: { history: { messages: [] } },
      });
    });
    await waitFor(() => expect(result.current.sessionScope).toBe("private"));

    let completion!: Promise<void>;
    act(() => {
      completion = result.current.sendVision(
        "看一下",
        "data:image/jpeg;base64,AA==",
      );
    });
    void completion.catch(() => undefined);

    expect(FakeWebSocket.latest!.sent).toHaveLength(0);
    await expect(completion).rejects.toThrow("私密会话尚未就绪");
    unmount();
  });

  it("rejects private document submissions when the active conversation id is missing", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ ticket: "test-ticket" }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    )));
    vi.stubGlobal("WebSocket", FakeWebSocket);

    const { result, unmount } = renderHook(() => useHermes(
      true,
      "https://companion.test",
    ));
    await waitFor(() => expect(FakeWebSocket.latest).not.toBeNull());
    act(() => {
      FakeWebSocket.latest!.emit({
        type: "independent.session.ready",
        payload: { history: { messages: [] } },
      });
    });
    await waitFor(() => expect(result.current.sessionScope).toBe("private"));

    let completion!: Promise<void>;
    act(() => {
      completion = result.current.sendFile(
        "总结附件",
        "data:text/plain;base64,5rWL6K+V",
        "notes.txt",
      );
    });
    void completion.catch(() => undefined);

    expect(FakeWebSocket.latest!.sent).toHaveLength(0);
    await expect(completion).rejects.toThrow("私密会话尚未就绪");
    unmount();
  });

  it("fails closed instead of sending private text to the canonical session when the id is missing", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ ticket: "test-ticket" }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    )));
    vi.stubGlobal("WebSocket", FakeWebSocket);

    const { result, unmount } = renderHook(() => useHermes(
      true,
      "https://companion.test",
    ));
    await waitFor(() => expect(FakeWebSocket.latest).not.toBeNull());
    act(() => {
      FakeWebSocket.latest!.emit({
        type: "independent.session.ready",
        payload: { history: { messages: [] } },
      });
    });
    await waitFor(() => expect(result.current.sessionScope).toBe("private"));

    expect(() => result.current.sendText("绝不能发到主对话"))
      .toThrow("私密会话尚未就绪");
    expect(FakeWebSocket.latest!.sent).toHaveLength(0);
    unmount();
  });

  it("fails closed for private model reads and writes when the id is missing", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ ticket: "test-ticket" }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    )));
    vi.stubGlobal("WebSocket", FakeWebSocket);

    const { result, unmount } = renderHook(() => useHermes(
      true,
      "https://companion.test",
    ));
    await waitFor(() => expect(FakeWebSocket.latest).not.toBeNull());
    act(() => {
      FakeWebSocket.latest!.emit({
        type: "independent.session.ready",
        payload: { history: { messages: [] } },
      });
    });
    await waitFor(() => expect(result.current.sessionScope).toBe("private"));

    let optionsPromise!: Promise<Record<string, unknown>>;
    let modelPromise!: Promise<Record<string, unknown>>;
    act(() => {
      optionsPromise = result.current.getModelOptions();
      modelPromise = result.current.setModel("grok-4.3");
    });
    for (const serialized of FakeWebSocket.latest!.sent) {
      const frame = JSON.parse(serialized) as { type: string; request_id: string };
      act(() => {
        FakeWebSocket.latest!.emit({
          type: frame.type === "model.options" ? "model.options" : "model.changed",
          request_id: frame.request_id,
          payload: {},
        });
      });
    }

    await expect(optionsPromise).rejects.toThrow("私密会话尚未就绪");
    await expect(modelPromise).rejects.toThrow("私密会话尚未就绪");
    expect(FakeWebSocket.latest!.sent).toHaveLength(0);
    unmount();
  });

  it("routes the immediate first text, attachments, and model actions to the newly ready conversation", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ ticket: "test-ticket" }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    )));
    vi.stubGlobal("WebSocket", FakeWebSocket);

    const { result, unmount } = renderHook(() => useHermes(
      true,
      "https://companion.test",
    ));
    await waitFor(() => expect(FakeWebSocket.latest).not.toBeNull());
    const apiBeforeReady = result.current;
    let opening!: Promise<Record<string, unknown>>;
    act(() => {
      opening = apiBeforeReady.openIndependentSession("private-new");
    });
    const openFrame = JSON.parse(FakeWebSocket.latest!.sent[0]) as {
      request_id: string;
    };

    let visionPromise!: Promise<void>;
    let filePromise!: Promise<void>;
    let optionsPromise!: Promise<Record<string, unknown>>;
    let modelPromise!: Promise<Record<string, unknown>>;
    act(() => {
      FakeWebSocket.latest!.emit({
        type: "independent.session.ready",
        request_id: openFrame.request_id,
        session_id: "private-new",
        payload: {
          conversation_id: "private-new",
          model: "gpt-5.6-sol --provider gpt",
          history: { messages: [] },
        },
      });
      apiBeforeReady.sendText("第一条文字");
      visionPromise = apiBeforeReady.sendVision("第一张图", "data:image/jpeg;base64,AA==");
      filePromise = apiBeforeReady.sendFile(
        "第一个附件",
        "data:text/plain;base64,5rWL6K+V",
        "notes.txt",
      );
      optionsPromise = apiBeforeReady.getModelOptions();
      modelPromise = apiBeforeReady.setModel("grok-4.6 --provider example-route");
    });

    const submitted = FakeWebSocket.latest!.sent.slice(1).map((frame) => JSON.parse(frame)) as Array<{
      type: string;
      request_id: string;
      payload: Record<string, unknown>;
    }>;
    expect(submitted.map((frame) => frame.type)).toEqual([
      "independent.prompt.submit",
      "independent.vision.submit",
      "independent.file.submit",
      "independent.model.options",
      "independent.model.set",
    ]);
    for (const frame of submitted) {
      expect(frame.payload.conversation_id).toBe("private-new");
    }

    act(() => {
      for (const frame of submitted) {
        if (frame.type === "independent.vision.submit" || frame.type === "independent.file.submit") {
          FakeWebSocket.latest!.emit({
            type: "independent.message.complete",
            request_id: frame.request_id,
            session_id: "private-new",
            payload: { conversation_id: "private-new", text: "完成" },
          });
        } else if (frame.type === "independent.model.options") {
          FakeWebSocket.latest!.emit({
            type: "independent.model.options",
            request_id: frame.request_id,
            payload: {
              active_model: "gpt-5.6-sol --provider gpt",
              model: "gpt-5.6-sol",
              provider: "gpt",
              providers: [
                {
                  slug: "gpt",
                  name: "GPT",
                  authenticated: true,
                  models: [{ id: "gpt-5.6-sol", availability: "available" }],
                },
                {
                  slug: "example-route",
                  name: "Example Route",
                  authenticated: true,
                  models: [{ id: "grok-4.7", availability: "available" }],
                },
              ],
            },
          });
        } else if (frame.type === "independent.model.set") {
          FakeWebSocket.latest!.emit({
            type: "independent.model.changed",
            request_id: frame.request_id,
            payload: { model: "grok-4.7 --provider example-route" },
          });
        }
      }
    });
    await expect(opening).resolves.toMatchObject({ conversation_id: "private-new" });
    await expect(visionPromise).resolves.toBeUndefined();
    await expect(filePromise).resolves.toBeUndefined();
    expect(submitted.find((frame) => frame.type === "independent.model.set")?.payload.model)
      .toBe("grok-4.7 --provider example-route");
    await expect(optionsPromise).resolves.toMatchObject({ model: "gpt-5.6-sol" });
    await expect(modelPromise).resolves.toMatchObject({ model: "grok-4.7 --provider example-route" });
    unmount();
  });

  it("ignores late completions and errors after switching independent conversations", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ ticket: "test-ticket" }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    )));
    vi.stubGlobal("WebSocket", FakeWebSocket);
    const onAssistantComplete = vi.fn();

    const { result, unmount } = renderHook(() => useHermes(
      true,
      "https://companion.test",
      { onAssistantComplete },
    ));
    await waitFor(() => expect(FakeWebSocket.latest).not.toBeNull());

    let canonicalCompletion!: Promise<void>;
    act(() => {
      canonicalCompletion = result.current.sendVision(
        "主对话图片",
        "data:image/jpeg;base64,AA==",
      );
    });
    void canonicalCompletion.catch(() => undefined);
    const canonicalFrame = JSON.parse(FakeWebSocket.latest!.sent[0]) as {
      request_id: string;
    };

    act(() => {
      FakeWebSocket.latest!.emit({
        type: "independent.session.ready",
        session_id: "private-1",
        payload: { conversation_id: "private-1", history: { messages: [] } },
      });
    });
    await waitFor(() => expect(result.current.activeSessionId).toBe("private-1"));

    let privateVisionCompletion!: Promise<void>;
    let privateFileCompletion!: Promise<void>;
    act(() => {
      privateVisionCompletion = result.current.sendVision(
        "私密图片",
        "data:image/jpeg;base64,AA==",
      );
      privateFileCompletion = result.current.sendFile(
        "私密附件",
        "data:text/plain;base64,5rWL6K+V",
        "notes.txt",
      );
    });
    void privateVisionCompletion.catch(() => undefined);
    void privateFileCompletion.catch(() => undefined);
    const privateVisionFrame = JSON.parse(FakeWebSocket.latest!.sent[1]) as {
      request_id: string;
    };
    const privateFileFrame = JSON.parse(FakeWebSocket.latest!.sent[2]) as {
      request_id: string;
    };

    act(() => {
      FakeWebSocket.latest!.emit({
        type: "independent.session.ready",
        session_id: "private-2",
        payload: {
          conversation_id: "private-2",
          history: { messages: [{ role: "assistant", text: "private-2 history" }] },
        },
      });
    });
    await waitFor(() => expect(result.current.activeSessionId).toBe("private-2"));
    const readyStatus = result.current.statusText;

    act(() => {
      FakeWebSocket.latest!.emit({
        type: "independent.message.complete",
        request_id: privateVisionFrame.request_id,
        session_id: "private-1",
        payload: { text: "late private completion" },
      });
    });
    expect(useChatStore.getState().messages.at(-1)?.text).toBe("private-2 history");
    expect(onAssistantComplete).not.toHaveBeenCalled();
    expect(result.current.statusText).toBe(readyStatus);

    act(() => {
      FakeWebSocket.latest!.emit({
        type: "error",
        request_id: privateFileFrame.request_id,
        session_id: "private-1",
        payload: { message: "late private error" },
      });
    });
    expect(usePetStore.getState().state).toBe("idle");
    expect(result.current.statusText).toBe(readyStatus);

    act(() => {
      FakeWebSocket.latest!.emit({
        type: "message.complete",
        request_id: canonicalFrame.request_id,
        session_id: "canonical-session",
        payload: { text: "late canonical completion" },
      });
    });
    expect(useChatStore.getState().messages.at(-1)?.text).toBe("private-2 history");
    expect(onAssistantComplete).not.toHaveBeenCalled();
    expect(result.current.statusText).toBe(readyStatus);
    unmount();
  });

  it("keeps canonical image and document submissions on the Hermes protocol", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ ticket: "test-ticket" }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    )));
    vi.stubGlobal("WebSocket", FakeWebSocket);

    const { result, unmount } = renderHook(() => useHermes(
      true,
      "https://companion.test",
    ));
    await waitFor(() => expect(FakeWebSocket.latest).not.toBeNull());

    let visionCompletion!: Promise<void>;
    act(() => {
      visionCompletion = result.current.sendVision(
        "看一下",
        "data:image/jpeg;base64,AA==",
      );
    });
    const visionFrame = JSON.parse(FakeWebSocket.latest!.sent[0]) as {
      request_id: string;
      type: string;
    };
    expect(visionFrame.type).toBe("vision.submit");
    act(() => {
      FakeWebSocket.latest!.emit({
        type: "message.complete",
        request_id: visionFrame.request_id,
        payload: { text: "看到了" },
      });
    });
    await expect(visionCompletion).resolves.toBeUndefined();

    let fileCompletion!: Promise<void>;
    act(() => {
      fileCompletion = result.current.sendFile(
        "总结附件",
        "data:text/plain;base64,5rWL6K+V",
        "notes.txt",
      );
    });
    const fileFrame = JSON.parse(FakeWebSocket.latest!.sent[1]) as {
      request_id: string;
      type: string;
    };
    expect(fileFrame.type).toBe("file.submit");
    act(() => {
      FakeWebSocket.latest!.emit({
        type: "message.complete",
        request_id: fileFrame.request_id,
        payload: { text: "完成" },
      });
    });
    await expect(fileCompletion).resolves.toBeUndefined();
    unmount();
  });
});
