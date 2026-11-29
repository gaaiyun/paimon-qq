import { afterEach, describe, expect, it, vi } from "vitest";
import { applyCompanionMode } from "../src/services/companionMode";
import { normalizeModelInventory, PaimonHermesClient } from "../src/services/hermes/client";

class FakeWebSocket {
  static readonly OPEN = 1;
  static latest: FakeWebSocket | null = null;
  static instances: FakeWebSocket[] = [];
  static autoOpen = true;

  readonly sent: string[] = [];
  readyState = FakeWebSocket.OPEN;
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  onclose: (() => void) | null = null;

  constructor(readonly url: string) {
    FakeWebSocket.latest = this;
    FakeWebSocket.instances.push(this);
    if (FakeWebSocket.autoOpen) queueMicrotask(() => this.onopen?.());
  }

  send(value: string) {
    this.sent.push(value);
  }

  close() {
    this.readyState = 3;
  }

  emit(frame: Record<string, unknown>) {
    this.onmessage?.({ data: JSON.stringify(frame) });
  }

  fail() {
    this.onerror?.();
    this.onclose?.();
  }
}

afterEach(() => {
  vi.unstubAllGlobals();
  FakeWebSocket.latest = null;
  FakeWebSocket.instances = [];
  FakeWebSocket.autoOpen = true;
});

async function connectedClient() {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(
    JSON.stringify({ ticket: "test-ticket" }),
    { status: 200, headers: { "Content-Type": "application/json" } },
  )));
  vi.stubGlobal("WebSocket", FakeWebSocket);
  const onEvent = vi.fn();
  const onStateChange = vi.fn();
  const client = new PaimonHermesClient({
    gatewayUrl: "https://companion.test",
    onEvent,
    onStateChange,
  });
  const connecting = client.connect();
  await vi.waitFor(() => expect(FakeWebSocket.latest).not.toBeNull());
  const socket = FakeWebSocket.latest!;
  await vi.waitFor(() => expect(socket.sent).toHaveLength(1));
  expect(new URL(socket.url).searchParams.has("ticket")).toBe(false);
  expect(JSON.parse(socket.sent[0])).toEqual({
    type: "auth.ticket",
    payload: { ticket: "test-ticket" },
  });
  socket.emit({
    type: "session.ready",
    session_id: "canonical-session",
    payload: { history: { count: 0, messages: [] } },
  });
  await connecting;
  socket.sent.length = 0;
  return { client, socket, onEvent, onStateChange };
}

describe("Hermes session readiness", () => {
  it("exposes the connection after shared history is delivered", async () => {
    const { client, socket, onEvent, onStateChange } = await connectedClient();

    expect(onStateChange).toHaveBeenLastCalledWith("connected");
    expect(onEvent).toHaveBeenCalledWith(expect.objectContaining({ type: "session.ready" }));
    expect(socket.sent).toEqual([]);
    client.close();
  });

  it("correlates private and canonical scope controls with session.ready", async () => {
    const { client, socket } = await connectedClient();
    const privatePromise = client.openPrivateSession(true);
    const privateRequest = JSON.parse(socket.sent[0]) as {
      type: string;
      request_id: string;
      payload: { fresh: boolean };
    };
    expect(privateRequest).toMatchObject({
      type: "session.private.open",
      payload: { fresh: true },
    });
    socket.emit({
      type: "session.ready",
      request_id: privateRequest.request_id,
      session_id: "private-session",
      payload: { session_scope: "private", fresh: true, history: { messages: [] } },
    });
    await expect(privatePromise).resolves.toMatchObject({ session_scope: "private" });

    const canonicalPromise = client.openCanonicalSession();
    const canonicalRequest = JSON.parse(socket.sent[1]) as { type: string; request_id: string };
    expect(canonicalRequest.type).toBe("session.canonical.open");
    socket.emit({
      type: "session.ready",
      request_id: canonicalRequest.request_id,
      session_id: "canonical-session",
      payload: { session_scope: "canonical", fresh: false, history: { messages: [] } },
    });
    await expect(canonicalPromise).resolves.toMatchObject({ session_scope: "canonical" });
    client.close();
  });
});

describe("paired device management", () => {
  it("lists paired devices with the current-device marker", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify([
      {
        id: 7,
        name: "派蒙桌面",
        created_at: 1_754_000_000,
        last_seen_at: 1_754_000_100,
        is_current: true,
      },
    ]), { status: 200, headers: { "Content-Type": "application/json" } }));
    vi.stubGlobal("fetch", fetchMock);
    const client = new PaimonHermesClient({
      gatewayUrl: "https://companion.test",
      onEvent: vi.fn(),
      onStateChange: vi.fn(),
    });

    await expect(client.listDevices()).resolves.toEqual([
      expect.objectContaining({ id: 7, name: "派蒙桌面", is_current: true }),
    ]);
    expect(fetchMock).toHaveBeenCalledWith(
      "https://companion.test/api/devices",
      expect.objectContaining({ credentials: "include" }),
    );
  });

  it("rotates the pairing code through an authenticated no-cache request", async () => {
    const fetchMock = vi.fn(async () => new Response(
      JSON.stringify({ pairing_code: "new-one-time-pairing-code" }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    ));
    vi.stubGlobal("fetch", fetchMock);
    const client = new PaimonHermesClient({
      gatewayUrl: "https://companion.test",
      onEvent: vi.fn(),
      onStateChange: vi.fn(),
    });

    await expect(client.rotatePairingCode()).resolves.toBe("new-one-time-pairing-code");
    expect(fetchMock).toHaveBeenCalledWith(
      "https://companion.test/api/pairing-code/rotate",
      expect.objectContaining({ method: "POST", credentials: "include" }),
    );
  });

  it("closes the active socket and requires pairing when listing devices returns 401", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ ticket: "test-ticket" }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ))
      .mockResolvedValueOnce(new Response(null, { status: 401 }));
    const onStateChange = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("WebSocket", FakeWebSocket);
    const client = new PaimonHermesClient({
      gatewayUrl: "https://companion.test",
      onEvent: vi.fn(),
      onStateChange,
    });
    const connecting = client.connect();
    await vi.waitFor(() => expect(FakeWebSocket.latest?.sent).toHaveLength(1));
    const socket = FakeWebSocket.latest!;
    socket.emit({
      type: "session.ready",
      session_id: "canonical-session",
      payload: { history: { messages: [] } },
    });
    await connecting;

    await expect(client.listDevices()).rejects.toThrow("设备配对已失效");
    expect(socket.readyState).toBe(3);
    expect(onStateChange).toHaveBeenLastCalledWith("pairing_required");
  });

  it("revokes a device with optional private-data deletion and only signs out locally after success", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify([
        {
          id: 7,
          name: "派蒙桌面",
          created_at: 1_754_000_000,
          last_seen_at: 1_754_000_100,
          is_current: true,
        },
      ]), { status: 200, headers: { "Content-Type": "application/json" } }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }));
    const onStateChange = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const client = new PaimonHermesClient({
      gatewayUrl: "https://companion.test",
      onEvent: vi.fn(),
      onStateChange,
    });

    await client.listDevices();
    await client.revokeDevice(7, true);

    expect(fetchMock).toHaveBeenLastCalledWith(
      "https://companion.test/api/devices/7?delete_private_data=true",
      expect.objectContaining({ method: "DELETE", credentials: "include" }),
    );
    expect(onStateChange).toHaveBeenLastCalledWith("pairing_required");
  });

  it("keeps the local pairing state when revocation fails", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify([
        {
          id: 7,
          name: "派蒙桌面",
          created_at: 1_754_000_000,
          last_seen_at: 1_754_000_100,
          is_current: true,
        },
      ]), { status: 200, headers: { "Content-Type": "application/json" } }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: "failed" }), {
        status: 500,
        headers: { "Content-Type": "application/json" },
      }));
    const onStateChange = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const client = new PaimonHermesClient({
      gatewayUrl: "https://companion.test",
      onEvent: vi.fn(),
      onStateChange,
    });

    await client.listDevices();
    await expect(client.revokeDevice(7, false)).rejects.toThrow("HTTP 500");
    expect(onStateChange).not.toHaveBeenCalledWith("pairing_required");
  });
});

describe("Hermes reconnect single-flight", () => {
  it("keeps the ticket out of the URL and waits for session.ready", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ ticket: "first-frame-ticket" }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    )));
    vi.stubGlobal("WebSocket", FakeWebSocket);
    const client = new PaimonHermesClient({
      gatewayUrl: "https://companion.test",
      onEvent: vi.fn(),
      onStateChange: vi.fn(),
    });

    let connected = false;
    const pending = client.connect().then(() => { connected = true; });
    await vi.waitFor(() => expect(FakeWebSocket.latest?.sent).toHaveLength(1));
    const socket = FakeWebSocket.latest!;
    expect(socket.url).toBe("wss://companion.test/api/ws");
    expect(JSON.parse(socket.sent[0])).toEqual({
      type: "auth.ticket",
      payload: { ticket: "first-frame-ticket" },
    });
    await Promise.resolve();
    expect(connected).toBe(false);

    socket.emit({
      type: "session.ready",
      session_id: "canonical-session",
      payload: { history: { messages: [] } },
    });
    await pending;
    expect(connected).toBe(true);
    client.close();
  });

  it("coalesces concurrent connect calls", async () => {
    const fetchMock = vi.fn(async () => new Response(
      JSON.stringify({ ticket: "test-ticket" }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    ));
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("WebSocket", FakeWebSocket);
    const client = new PaimonHermesClient({
      gatewayUrl: "https://companion.test",
      onEvent: vi.fn(),
      onStateChange: vi.fn(),
    });

    const first = client.connect();
    const second = client.connect();
    await vi.waitFor(() => expect(FakeWebSocket.latest).not.toBeNull());
    FakeWebSocket.latest!.emit({
      type: "session.ready",
      session_id: "canonical-session",
      payload: { history: { messages: [] } },
    });
    await Promise.all([first, second]);

    expect(fetchMock).toHaveBeenCalledTimes(1);
    client.close();
  });

  it("keeps only one reconnect timer when error and close fire together", async () => {
    const { client, socket } = await connectedClient();
    vi.useFakeTimers();
    socket.onclose?.();
    FakeWebSocket.autoOpen = false;
    await vi.advanceTimersByTimeAsync(1_000);
    const reconnecting = FakeWebSocket.latest!;
    reconnecting.fail();
    await vi.advanceTimersByTimeAsync(0);

    expect(vi.getTimerCount()).toBe(1);
    client.close();
    vi.useRealTimers();
  });

  it("does not open another socket when connect is called while already connected", async () => {
    const { client } = await connectedClient();
    const fetchMock = vi.mocked(fetch);

    await client.connect();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(FakeWebSocket.instances).toHaveLength(1);
    client.close();
  });

  it("cancels an old reconnect timer after a successful explicit connection", async () => {
    const { client, socket } = await connectedClient();
    vi.useFakeTimers();
    socket.onclose?.();
    expect(vi.getTimerCount()).toBe(1);

    const reconnecting = client.connect();
    await vi.advanceTimersByTimeAsync(0);
    expect(FakeWebSocket.instances).toHaveLength(2);
    const explicitSocket = FakeWebSocket.instances[1];
    explicitSocket.emit({
      type: "session.ready",
      session_id: "canonical-session",
      payload: { history: { messages: [] } },
    });
    await reconnecting;
    await vi.advanceTimersByTimeAsync(1_000);

    expect(FakeWebSocket.instances).toHaveLength(2);
    client.close();
    vi.useRealTimers();
  });
});

describe("Hermes vision request lifecycle", () => {
  it("resolves only when the matching visual turn completes", async () => {
    const { client, socket } = await connectedClient();
    let settled = false;
    const completion = client.sendVisionPrompt("看一下", "data:image/jpeg;base64,AA==")
      .then(() => { settled = true; });
    const submitted = JSON.parse(socket.sent[0]) as { request_id: string };

    await Promise.resolve();
    expect(settled).toBe(false);
    socket.emit({
      type: "message.complete",
      request_id: submitted.request_id,
      payload: { text: "看到了" },
    });

    await completion;
    expect(settled).toBe(true);
    client.close();
  });

  it("surfaces a matching Gateway visual error", async () => {
    const { client, socket } = await connectedClient();
    const completion = client.sendVisionPrompt("看一下", "data:image/jpeg;base64,AA==");
    const submitted = JSON.parse(socket.sent[0]) as { request_id: string };

    socket.emit({
      type: "error",
      request_id: submitted.request_id,
      payload: { message: "视觉请求超时，请重试。" },
    });

    await expect(completion).rejects.toThrow("视觉请求超时");
    client.close();
  });

  it("cancels local monitoring wait when the user stops monitoring", async () => {
    const { client } = await connectedClient();
    const controller = new AbortController();
    const completion = client.sendVisionPrompt(
      "监控画面",
      "data:image/jpeg;base64,AA==",
      controller.signal,
    );

    controller.abort();

    await expect(completion).rejects.toMatchObject({ name: "AbortError" });
    client.close();
  });

  it("uploads documents and waits for the matching Hermes turn", async () => {
    const { client, socket } = await connectedClient();
    const completion = client.sendFilePrompt(
      "总结附件",
      "data:text/plain;base64,5rWL6K+V",
      "notes.txt",
    );
    const submitted = JSON.parse(socket.sent[0]) as { request_id: string; type: string };
    expect(submitted.type).toBe("file.submit");
    socket.emit({
      type: "message.complete",
      request_id: submitted.request_id,
      payload: { text: "完成" },
    });
    await expect(completion).resolves.toBeUndefined();
    client.close();
  });
});

describe("independent private conversations", () => {
  it("fails closed for private text, vision, file, and model operations without an id", async () => {
    const { client, socket } = await connectedClient();

    expect(() => client.sendIndependentPrompt("", "私密消息"))
      .toThrow("必须明确指定私密会话 ID");
    await expect(client.sendIndependentVisionPrompt("", "看一下", "data:image/jpeg;base64,AA=="))
      .rejects.toThrow("必须明确指定私密会话 ID");
    await expect(client.sendIndependentFilePrompt("", "总结", "data:text/plain;base64,AA==", "a.txt"))
      .rejects.toThrow("必须明确指定私密会话 ID");
    await expect(client.getIndependentModelOptions(""))
      .rejects.toThrow("必须明确指定私密会话 ID");
    await expect(client.setIndependentModel("", "grok-4.3"))
      .rejects.toThrow("必须明确指定私密会话 ID");
    await expect(client.openIndependentSession(""))
      .rejects.toThrow("必须明确指定私密会话 ID");
    expect(socket.sent).toHaveLength(0);
    client.close();
  });

  it("creates and deletes a server-side private conversation", async () => {
    const fetchMock = vi.fn(async (input: string | URL | Request, init?: RequestInit) => {
      const url = String(input);
      if (init?.method === "POST") {
        return new Response(JSON.stringify({ id: "private-1", title: "新会话", model: "grok-4.5" }), {
          status: 201,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(null, { status: 204 });
    });
    vi.stubGlobal("fetch", fetchMock);
    const client = new PaimonHermesClient({
      gatewayUrl: "https://companion.test",
      onEvent: vi.fn(),
      onStateChange: vi.fn(),
    });

    await expect(client.createIndependentConversation("新会话")).resolves.toMatchObject({
      id: "private-1",
      model: "grok-4.5",
    });
    await expect(client.deleteIndependentConversation("private-1")).resolves.toBeUndefined();
    expect(fetchMock.mock.calls[0][0]).toContain("/api/private-conversations");
  });

  it("treats only HTTP 204 as a physically deleted conversation", async () => {
    const fetchMock = vi.fn(async () => new Response(
      JSON.stringify({ detail: "Private conversation does not exist" }),
      { status: 404, headers: { "Content-Type": "application/json" } },
    ));
    vi.stubGlobal("fetch", fetchMock);
    const client = new PaimonHermesClient({
      gatewayUrl: "https://companion.test",
      onEvent: vi.fn(),
      onStateChange: vi.fn(),
    });

    await expect(client.deleteIndependentConversation("private-404"))
      .rejects.toThrow("HTTP 404");
    expect(fetchMock).toHaveBeenCalledWith(
      "https://companion.test/api/private-conversations/private-404",
      expect.objectContaining({ method: "DELETE", credentials: "include" }),
    );
  });

  it("wraps rename, encrypted export/import, and physical message deletion routes", async () => {
    const fetchMock = vi.fn(async (input: string | URL | Request, init?: RequestInit) => {
      const url = String(input);
      if (init?.method === "PATCH") {
        return new Response(JSON.stringify({
          id: "private-1",
          title: "重命名后",
          model: "grok-4.3",
          updated_at: 2,
        }), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      if (url.endsWith("/private-1/export")) {
        return new Response(JSON.stringify({ version: 1, package: "encrypted-package" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/private-conversations/import")) {
        return new Response(JSON.stringify({
          id: "private-imported",
          title: "已导入",
          model: "grok-4.3",
        }), { status: 201, headers: { "Content-Type": "application/json" } });
      }
      return new Response(null, { status: 204 });
    });
    vi.stubGlobal("fetch", fetchMock);
    const client = new PaimonHermesClient({
      gatewayUrl: "https://companion.test",
      onEvent: vi.fn(),
      onStateChange: vi.fn(),
    });

    await expect(client.renameIndependentConversation("private-1", "重命名后"))
      .resolves.toMatchObject({ title: "重命名后", model: "grok-4.3" });
    await expect(client.exportIndependentConversation("private-1"))
      .resolves.toEqual({ version: 1, package: "encrypted-package" });
    await expect(client.importIndependentConversation({ version: 1, package: "encrypted-package" }))
      .resolves.toMatchObject({ id: "private-imported", model: "grok-4.3" });
    await expect(client.deleteIndependentMessage("private-1", "message-1"))
      .resolves.toBeUndefined();

    expect(fetchMock.mock.calls).toEqual([
      [
        "https://companion.test/api/private-conversations/private-1",
        expect.objectContaining({
          method: "PATCH",
          credentials: "include",
          body: JSON.stringify({ title: "重命名后" }),
        }),
      ],
      [
        "https://companion.test/api/private-conversations/private-1/export",
        expect.objectContaining({ method: "POST", credentials: "include" }),
      ],
      [
        "https://companion.test/api/private-conversations/import",
        expect.objectContaining({
          method: "POST",
          credentials: "include",
          body: JSON.stringify({ version: 1, package: "encrypted-package" }),
        }),
      ],
      [
        "https://companion.test/api/private-conversations/private-1/messages/message-1",
        expect.objectContaining({ method: "DELETE", credentials: "include" }),
      ],
    ]);
  });

  it("opens and submits to the selected independent conversation", async () => {
    const { client, socket } = await connectedClient();
    const opening = client.openIndependentSession("private-1");
    const openFrame = JSON.parse(socket.sent[0]);
    expect(openFrame).toMatchObject({
      type: "independent.session.open",
      payload: { conversation_id: "private-1" },
    });
    socket.emit({
      type: "independent.session.ready",
      request_id: openFrame.request_id,
      session_id: "private-1",
      payload: { conversation_id: "private-1", history: { messages: [] } },
    });
    await expect(opening).resolves.toMatchObject({ conversation_id: "private-1" });

    client.sendIndependentPrompt("private-1", "私密消息");
    expect(JSON.parse(socket.sent[1])).toMatchObject({
      type: "independent.prompt.submit",
      payload: { conversation_id: "private-1", text: "私密消息" },
    });
    expect(JSON.parse(socket.sent[1]).payload).not.toHaveProperty("persona_id");
    const framed = applyCompanionMode("这是我说的话。", "private", "listen", false, "big-fish");
    client.sendIndependentPrompt("private-1", framed);
    expect(JSON.parse(socket.sent[2]).payload).toEqual({
      conversation_id: "private-1", text: framed, persona_id: "big-fish",
    });
    client.close();
  });

  it("submits an image to the selected independent conversation", async () => {
    const { client, socket } = await connectedClient();
    const framed = applyCompanionMode("看一下", "private", "auto", false, "setsuna-winter");
    const completion = client.sendIndependentVisionPrompt(
      "private-1",
      framed,
      "data:image/jpeg;base64,AA==",
    );
    const submitted = JSON.parse(socket.sent[0]) as {
      request_id: string;
      type: string;
      payload: Record<string, unknown>;
    };
    expect(submitted).toMatchObject({
      type: "independent.vision.submit",
      request_id: expect.any(String),
      payload: {
        conversation_id: "private-1",
        text: framed,
        persona_id: "setsuna",
        image_data_url: "data:image/jpeg;base64,AA==",
        filename: "companion-camera.jpg",
      },
    });

    socket.emit({
      type: "independent.message.complete",
      request_id: submitted.request_id,
      payload: { text: "看到了" },
    });
    await expect(completion).resolves.toBeUndefined();
    client.close();
  });

  it("submits a document to the selected independent conversation", async () => {
    const { client, socket } = await connectedClient();
    const framed = applyCompanionMode("总结附件", "private", "auto", false, "asuka-casual");
    const completion = client.sendIndependentFilePrompt(
      "private-1",
      framed,
      "data:text/plain;base64,5rWL6K+V",
      "notes.txt",
    );
    const submitted = JSON.parse(socket.sent[0]) as {
      request_id: string;
      type: string;
      payload: Record<string, unknown>;
    };
    expect(submitted).toMatchObject({
      type: "independent.file.submit",
      request_id: expect.any(String),
      payload: {
        conversation_id: "private-1",
        text: framed,
        persona_id: "asuka-eva2",
        file_data_url: "data:text/plain;base64,5rWL6K+V",
        filename: "notes.txt",
      },
    });

    socket.emit({
      type: "independent.message.complete",
      request_id: submitted.request_id,
      payload: { text: "完成" },
    });
    await expect(completion).resolves.toBeUndefined();
    client.close();
  });
});

describe("Hermes model inventory", () => {
  it("exposes only authenticated provider models as session-scoped commands", () => {
    const inventory = normalizeModelInventory({
      providers: [
        { slug: "custom:grok", name: "Grok", authenticated: true, models: ["grok-4.5"] },
        { slug: "custom:missing", name: "Missing", authenticated: false, models: ["hidden"] },
      ],
      model: "grok-4.5",
      provider: "custom:grok",
    });
    expect(inventory.options).toEqual([{
      value: "custom:grok:grok-4.5",
      label: "grok-4.5 · Grok",
      model: "grok-4.5",
      provider: "custom:grok",
    }]);
    expect(inventory.activeValue).toBe("custom:grok:grok-4.5");
  });

  it("round-trips model options and switches over the authenticated socket", async () => {
    const { client, socket } = await connectedClient();
    const optionsPromise = client.getModelOptions();
    const request = JSON.parse(socket.sent[0]) as { request_id: string };
    socket.emit({ type: "model.options", request_id: request.request_id, payload: { model: "glm" } });
    await expect(optionsPromise).resolves.toMatchObject({ model: "glm" });

    const switchPromise = client.setModel("custom:grok:grok-4.5");
    const switched = JSON.parse(socket.sent[1]) as { request_id: string };
    socket.emit({ type: "model.changed", request_id: switched.request_id, payload: { value: "grok-4.5" } });
    await expect(switchPromise).resolves.toMatchObject({ value: "grok-4.5" });
    client.close();
  });
});
