import { migrateModelSelection } from "../companionMode";
import { personaIdFromMessage } from "../characterPersona";
import type { HermesConnectionState, HermesFrame } from "./types";

export interface HermesClientOptions {
  gatewayUrl: string;
  onEvent: (frame: HermesFrame) => void;
  onStateChange: (state: HermesConnectionState) => void;
}

export interface HermesModelOption {
  value: string;
  label: string;
  model: string;
  provider: string;
}

export interface HermesModelInventory {
  options: HermesModelOption[];
  activeValue: string;
  activeLabel: string;
}

export interface HermesDevice {
  id: number;
  name: string;
  created_at: number;
  last_seen_at: number;
  is_current: boolean;
}

export interface IndependentConversation {
  id: string;
  title: string;
  model: string;
  system_prompt?: string;
  created_at?: number;
  updated_at?: number;
}

export interface IndependentConversationArchive {
  version: number;
  package: string;
}

function requireIndependentConversationId(conversationId: string): string {
  const normalized = conversationId.trim();
  if (!normalized) throw new Error("必须明确指定私密会话 ID");
  return normalized;
}

function modelSelectionValue(provider: string, model: string): string {
  return provider.startsWith("custom:")
    ? `${provider}:${model}`
    : `${model} --provider ${provider}`;
}

export function normalizeModelInventory(payload: Record<string, unknown>): HermesModelInventory {
  const providers = Array.isArray(payload.providers) ? payload.providers : [];
  const options: HermesModelOption[] = [];
  for (const candidate of providers) {
    if (!candidate || typeof candidate !== "object") continue;
    const provider = candidate as Record<string, unknown>;
    if (provider.authenticated === false) continue;
    const slug = String(provider.slug ?? "").trim();
    const providerName = String(provider.name ?? slug).trim();
    const models = Array.isArray(provider.models) ? provider.models : [];
    for (const item of models) {
      const model = typeof item === "string"
        ? item
        : item && typeof item === "object"
          ? String((item as Record<string, unknown>).id ?? (item as Record<string, unknown>).name ?? "")
          : "";
      if (!model || !slug) continue;
      options.push({
        value: modelSelectionValue(slug, model),
        label: `${model} · ${providerName}`,
        model,
        provider: slug,
      });
    }
  }
  const activeModel = String(payload.model ?? "").trim();
  const activeProvider = String(payload.provider ?? "").trim();
  const active = options.find((option) => (
    option.model === activeModel
    && (!activeProvider || option.provider === activeProvider)
  ));
  const activeValue = active?.value
    ?? (activeModel
      ? (activeProvider ? modelSelectionValue(activeProvider, activeModel) : activeModel)
      : "");
  return {
    options,
    activeValue,
    activeLabel: active?.label ?? (activeModel || "服务器默认模型"),
  };
}

export function resolveHermesBaseUrl(configured: string): string {
  const value = configured.trim().replace(/\/+$/, "");
  if (value) return value;
  const packagedDefault = String(import.meta.env.VITE_HERMES_GATEWAY_URL ?? "")
    .trim()
    .replace(/\/+$/, "");
  if (packagedDefault) return packagedDefault;
  if (window.location.protocol === "http:" || window.location.protocol === "https:") {
    return window.location.origin;
  }
  return "http://127.0.0.1:8788";
}

function websocketUrl(baseUrl: string): string {
  const url = new URL("/api/ws", baseUrl);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  return url.toString();
}

export class PaimonHermesClient {
  private readonly baseUrl: string;
  private readonly onEvent: (frame: HermesFrame) => void;
  private readonly onStateChange: (state: HermesConnectionState) => void;
  private socket: WebSocket | null = null;
  private stopped = false;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private reconnectAttempt = 0;
  private connectPromise: Promise<void> | null = null;
  private connectionReady = false;
  private socketGeneration = 0;
  private currentDeviceId: number | null = null;
  private readonly pendingVisionTurns = new Map<string, {
    resolve: () => void;
    reject: (reason: Error) => void;
    timeout: ReturnType<typeof setTimeout>;
    cleanupAbort?: () => void;
  }>();
  private readonly pendingControls = new Map<string, {
    expectedType: string;
    resolve: (payload: Record<string, unknown>) => void;
    reject: (reason: Error) => void;
    timeout: ReturnType<typeof setTimeout>;
  }>();

  constructor(options: HermesClientOptions) {
    this.baseUrl = resolveHermesBaseUrl(options.gatewayUrl);
    this.onEvent = options.onEvent;
    this.onStateChange = options.onStateChange;
  }

  connect(): Promise<void> {
    if (this.socket?.readyState === WebSocket.OPEN && this.connectionReady) {
      if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
      return Promise.resolve();
    }
    if (this.connectPromise) return this.connectPromise;
    if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
    this.reconnectTimer = null;
    const pending = this.connectOnce();
    const guarded = pending.finally(() => {
      if (this.connectPromise === guarded) this.connectPromise = null;
    });
    this.connectPromise = guarded;
    return guarded;
  }

  private async connectOnce(): Promise<void> {
    this.stopped = false;
    this.onStateChange("connecting");
    const response = await fetch(`${this.baseUrl}/api/ws-ticket`, {
      method: "POST",
      credentials: "include",
      headers: { "X-Paimon-Client": "pet" },
    });
    if (response.status === 401) {
      this.onStateChange("pairing_required");
      return;
    }
    if (!response.ok) {
      this.onStateChange("disconnected");
      throw new Error(`网关连接失败：HTTP ${response.status}`);
    }
    const body = await response.json() as { ticket?: string };
    if (!body.ticket) throw new Error("网关没有返回连接票据");
    if (this.stopped) return;
    await this.openSocket(body.ticket);
  }

  async pair(code: string, deviceName: string): Promise<void> {
    const response = await fetch(`${this.baseUrl}/api/pair`, {
      method: "POST",
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
        "X-Paimon-Client": "pet",
      },
      body: JSON.stringify({ code, device_name: deviceName }),
    });
    if (!response.ok) {
      throw new Error(response.status === 401 ? "配对码不正确" : `配对失败：HTTP ${response.status}`);
    }
    await this.connect();
  }

  async listDevices(): Promise<HermesDevice[]> {
    const response = await fetch(`${this.baseUrl}/api/devices`, {
      credentials: "include",
      headers: { "X-Paimon-Client": "pet" },
    });
    if (response.status === 401) {
      this.close();
      this.onStateChange("pairing_required");
      throw new Error("设备配对已失效，请重新配对");
    }
    if (!response.ok) {
      throw new Error(`读取设备列表失败：HTTP ${response.status}`);
    }
    const devices = await response.json() as HermesDevice[];
    if (!Array.isArray(devices)) throw new Error("网关返回的设备列表格式不正确");
    this.currentDeviceId = devices.find((device) => device.is_current)?.id ?? null;
    return devices;
  }

  async rotatePairingCode(): Promise<string> {
    const response = await fetch(`${this.baseUrl}/api/pairing-code/rotate`, {
      method: "POST",
      credentials: "include",
      headers: { "X-Paimon-Client": "pet" },
    });
    if (!response.ok) {
      if (response.status === 401) {
        this.close();
        this.onStateChange("pairing_required");
      }
      throw new Error(
        response.status === 401
          ? "设备配对已失效，请重新配对"
          : `轮换配对码失败：HTTP ${response.status}`,
      );
    }
    const payload = await response.json() as { pairing_code?: unknown };
    const pairingCode = typeof payload.pairing_code === "string"
      ? payload.pairing_code.trim()
      : "";
    if (pairingCode.length < 24) throw new Error("网关没有返回有效的新配对码");
    return pairingCode;
  }

  async revokeDevice(deviceId: number, deletePrivateData = false): Promise<void> {
    const suffix = deletePrivateData ? "?delete_private_data=true" : "";
    const response = await fetch(
      `${this.baseUrl}/api/devices/${encodeURIComponent(String(deviceId))}${suffix}`,
      {
        method: "DELETE",
        credentials: "include",
        headers: { "X-Paimon-Client": "pet" },
      },
    );
    if (response.status !== 204) {
      throw new Error(`注销设备失败：HTTP ${response.status}`);
    }
    if (deviceId === this.currentDeviceId) {
      this.currentDeviceId = null;
      this.close();
      this.onStateChange("pairing_required");
    }
  }

  sendPrompt(text: string, requestId = crypto.randomUUID()): string {
    this.send({
      type: "prompt.submit",
      request_id: requestId,
      payload: { text },
    });
    return requestId;
  }

  sendIndependentPrompt(
    conversationId: string,
    text: string,
    requestId = crypto.randomUUID(),
  ): string {
    const id = requireIndependentConversationId(conversationId);
    this.send({
      type: "independent.prompt.submit",
      request_id: requestId,
      payload: { conversation_id: id, text, persona_id: personaIdFromMessage(text) },
    });
    return requestId;
  }

  sendVisionPrompt(
    text: string,
    imageDataUrl: string,
    signal?: AbortSignal,
    requestId = crypto.randomUUID(),
  ): Promise<void> {
    if (imageDataUrl.length > 3_500_000) {
      return Promise.reject(new Error("照片过大，请降低分辨率后重试。"));
    }
    return new Promise<void>((resolve, reject) => {
      const finish = (error?: Error) => {
        const pending = this.pendingVisionTurns.get(requestId);
        if (!pending) return;
        clearTimeout(pending.timeout);
        pending.cleanupAbort?.();
        this.pendingVisionTurns.delete(requestId);
        if (error) reject(error); else resolve();
      };
      const timeout = setTimeout(
        () => finish(new Error("视觉请求超时，请重试或改用文字描述。")),
        130_000,
      );
      let cleanupAbort: (() => void) | undefined;
      if (signal) {
        const abort = () => finish(new DOMException("视觉监控已停止", "AbortError"));
        if (signal.aborted) {
          clearTimeout(timeout);
          reject(new DOMException("视觉监控已停止", "AbortError"));
          return;
        }
        signal.addEventListener("abort", abort, { once: true });
        cleanupAbort = () => signal.removeEventListener("abort", abort);
      }
      this.pendingVisionTurns.set(requestId, { resolve, reject, timeout, cleanupAbort });
      try {
        this.send({
          type: "vision.submit",
          request_id: requestId,
          payload: {
            text,
            image_data_url: imageDataUrl,
            filename: "companion-camera.jpg",
          },
        });
      } catch (reason) {
        finish(reason instanceof Error ? reason : new Error(String(reason)));
      }
    });
  }

  sendIndependentVisionPrompt(
    conversationId: string,
    text: string,
    imageDataUrl: string,
    signal?: AbortSignal,
    requestId = crypto.randomUUID(),
  ): Promise<void> {
    let id: string;
    try {
      id = requireIndependentConversationId(conversationId);
    } catch (error) {
      return Promise.reject(error);
    }
    if (imageDataUrl.length > 3_500_000) {
      return Promise.reject(new Error("照片过大，请降低分辨率后重试。"));
    }
    return new Promise<void>((resolve, reject) => {
      const finish = (error?: Error) => {
        const pending = this.pendingVisionTurns.get(requestId);
        if (!pending) return;
        clearTimeout(pending.timeout);
        pending.cleanupAbort?.();
        this.pendingVisionTurns.delete(requestId);
        if (error) reject(error); else resolve();
      };
      const timeout = setTimeout(
        () => finish(new Error("视觉请求超时，请重试或改用文字描述。")),
        130_000,
      );
      let cleanupAbort: (() => void) | undefined;
      if (signal) {
        const abort = () => finish(new DOMException("视觉监控已停止", "AbortError"));
        if (signal.aborted) {
          clearTimeout(timeout);
          reject(new DOMException("视觉监控已停止", "AbortError"));
          return;
        }
        signal.addEventListener("abort", abort, { once: true });
        cleanupAbort = () => signal.removeEventListener("abort", abort);
      }
      this.pendingVisionTurns.set(requestId, { resolve, reject, timeout, cleanupAbort });
      try {
        this.send({
          type: "independent.vision.submit",
          request_id: requestId,
          payload: {
            conversation_id: id,
            text,
            persona_id: personaIdFromMessage(text),
            image_data_url: imageDataUrl,
            filename: "companion-camera.jpg",
          },
        });
      } catch (reason) {
        finish(reason instanceof Error ? reason : new Error(String(reason)));
      }
    });
  }

  sendFilePrompt(
    text: string,
    fileDataUrl: string,
    filename: string,
    requestId = crypto.randomUUID(),
  ): Promise<void> {
    if (fileDataUrl.length > 8_000_000) {
      return Promise.reject(new Error("文件过大，请选择不超过 6 MB 的文件。"));
    }
    return new Promise<void>((resolve, reject) => {
      const finish = (error?: Error) => {
        const pending = this.pendingVisionTurns.get(requestId);
        if (!pending) return;
        clearTimeout(pending.timeout);
        this.pendingVisionTurns.delete(requestId);
        if (error) reject(error); else resolve();
      };
      const timeout = setTimeout(
        () => finish(new Error("文件处理超时，请缩小文件后重试。")),
        180_000,
      );
      this.pendingVisionTurns.set(requestId, { resolve, reject, timeout });
      try {
        this.send({
          type: "file.submit",
          request_id: requestId,
          payload: { text, file_data_url: fileDataUrl, filename },
        });
      } catch (reason) {
        finish(reason instanceof Error ? reason : new Error(String(reason)));
      }
    });
  }

  sendIndependentFilePrompt(
    conversationId: string,
    text: string,
    fileDataUrl: string,
    filename: string,
    requestId = crypto.randomUUID(),
  ): Promise<void> {
    let id: string;
    try {
      id = requireIndependentConversationId(conversationId);
    } catch (error) {
      return Promise.reject(error);
    }
    if (fileDataUrl.length > 8_000_000) {
      return Promise.reject(new Error("文件过大，请选择不超过 6 MB 的文件。"));
    }
    return new Promise<void>((resolve, reject) => {
      const finish = (error?: Error) => {
        const pending = this.pendingVisionTurns.get(requestId);
        if (!pending) return;
        clearTimeout(pending.timeout);
        this.pendingVisionTurns.delete(requestId);
        if (error) reject(error); else resolve();
      };
      const timeout = setTimeout(
        () => finish(new Error("文件处理超时，请缩小文件后重试。")),
        180_000,
      );
      this.pendingVisionTurns.set(requestId, { resolve, reject, timeout });
      try {
        this.send({
          type: "independent.file.submit",
          request_id: requestId,
          payload: {
            conversation_id: id,
            text,
            persona_id: personaIdFromMessage(text),
            file_data_url: fileDataUrl,
            filename,
          },
        });
      } catch (reason) {
        finish(reason instanceof Error ? reason : new Error(String(reason)));
      }
    });
  }

  interrupt(): Promise<Record<string, unknown>> {
    return this.requestControl("session.interrupt", {}, "session.interrupted", 15_000);
  }

  interruptIndependent(conversationId: string): Promise<Record<string, unknown>> {
    const id = conversationId.trim();
    if (!id) return Promise.reject(new Error("私密会话尚未就绪，无法中断本轮。"));
    return this.requestControl(
      "independent.turn.interrupt",
      { conversation_id: id },
      "independent.turn.aborted",
      15_000,
    );
  }

  reloadSession(): void {
    this.send({
      type: "session.open",
      request_id: crypto.randomUUID(),
      payload: {},
    });
  }

  async openPrivateSession(fresh = true): Promise<Record<string, unknown>> {
    return this.requestControl(
      "session.private.open",
      { fresh },
      "session.ready",
      60_000,
    );
  }

  async openIndependentSession(conversationId: string): Promise<Record<string, unknown>> {
    const id = requireIndependentConversationId(conversationId);
    return this.requestControl(
      "independent.session.open",
      { conversation_id: id },
      "independent.session.ready",
      60_000,
    );
  }

  async createIndependentConversation(title: string): Promise<IndependentConversation> {
    const response = await fetch(`${this.baseUrl}/api/private-conversations`, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json", "X-Paimon-Client": "pet" },
      body: JSON.stringify({ title }),
    });
    if (!response.ok) throw new Error(`新建私密会话失败：HTTP ${response.status}`);
    return await response.json() as IndependentConversation;
  }

  async listIndependentConversations(): Promise<IndependentConversation[]> {
    const response = await fetch(`${this.baseUrl}/api/private-conversations`, {
      credentials: "include",
      headers: { "X-Paimon-Client": "pet" },
    });
    if (!response.ok) throw new Error(`读取私密会话失败：HTTP ${response.status}`);
    return await response.json() as IndependentConversation[];
  }

  async deleteIndependentConversation(conversationId: string): Promise<void> {
    const response = await fetch(
      `${this.baseUrl}/api/private-conversations/${encodeURIComponent(conversationId)}`,
      {
        method: "DELETE",
        credentials: "include",
        headers: { "X-Paimon-Client": "pet" },
      },
    );
    if (response.status !== 204) {
      throw new Error(`删除私密会话失败：HTTP ${response.status}`);
    }
  }

  async renameIndependentConversation(
    conversationId: string,
    title: string,
  ): Promise<IndependentConversation> {
    const response = await fetch(
      `${this.baseUrl}/api/private-conversations/${encodeURIComponent(conversationId)}`,
      {
        method: "PATCH",
        credentials: "include",
        headers: { "Content-Type": "application/json", "X-Paimon-Client": "pet" },
        body: JSON.stringify({ title }),
      },
    );
    if (!response.ok) throw new Error(`重命名私密会话失败：HTTP ${response.status}`);
    return await response.json() as IndependentConversation;
  }

  async exportIndependentConversation(
    conversationId: string,
  ): Promise<IndependentConversationArchive> {
    const response = await fetch(
      `${this.baseUrl}/api/private-conversations/${encodeURIComponent(conversationId)}/export`,
      {
        method: "POST",
        credentials: "include",
        headers: { "X-Paimon-Client": "pet" },
      },
    );
    if (!response.ok) throw new Error(`导出私密会话失败：HTTP ${response.status}`);
    return await response.json() as IndependentConversationArchive;
  }

  async importIndependentConversation(
    archive: IndependentConversationArchive,
  ): Promise<IndependentConversation> {
    const response = await fetch(`${this.baseUrl}/api/private-conversations/import`, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json", "X-Paimon-Client": "pet" },
      body: JSON.stringify(archive),
    });
    if (!response.ok) throw new Error(`导入私密会话失败：HTTP ${response.status}`);
    return await response.json() as IndependentConversation;
  }

  async deleteIndependentMessage(
    conversationId: string,
    messageId: string,
  ): Promise<void> {
    const response = await fetch(
      `${this.baseUrl}/api/private-conversations/${encodeURIComponent(conversationId)}/messages/${encodeURIComponent(messageId)}`,
      {
        method: "DELETE",
        credentials: "include",
        headers: { "X-Paimon-Client": "pet" },
      },
    );
    if (response.status !== 204) {
      throw new Error(`删除私密消息失败：HTTP ${response.status}`);
    }
  }

  async getIndependentModelOptions(
    conversationId: string,
  ): Promise<Record<string, unknown>> {
    const id = requireIndependentConversationId(conversationId);
    return this.requestControl(
      "independent.model.options",
      { conversation_id: id },
      "independent.model.options",
    );
  }

  async setIndependentModel(
    conversationId: string,
    model: string,
  ): Promise<Record<string, unknown>> {
    const id = requireIndependentConversationId(conversationId);
    return this.requestControl(
      "independent.model.set",
      { conversation_id: id, model: migrateModelSelection(model) },
      "independent.model.changed",
      150_000,
    );
  }

  async openCanonicalSession(): Promise<Record<string, unknown>> {
    return this.requestControl(
      "session.canonical.open",
      {},
      "session.ready",
      60_000,
    );
  }

  async deletePrivateSession(): Promise<Record<string, unknown>> {
    return this.requestControl(
      "session.private.delete",
      {},
      "session.ready",
      60_000,
    );
  }

  async getModelOptions(): Promise<Record<string, unknown>> {
    return this.requestControl("model.options", {}, "model.options");
  }

  async setModel(value: string, confirmExpensive = false): Promise<Record<string, unknown>> {
    return this.requestControl(
      "model.set",
      { value: migrateModelSelection(value), confirm_expensive: confirmExpensive },
      "model.changed",
      150_000,
    );
  }

  respondClarify(requestId: string, answer: string): void {
    this.send({
      type: "clarify.respond",
      request_id: crypto.randomUUID(),
      payload: { request_id: requestId, answer },
    });
  }

  respondApproval(requestId: string, choice: "once" | "session" | "always" | "deny"): void {
    this.send({
      type: "approval.respond",
      request_id: crypto.randomUUID(),
      payload: { request_id: requestId, choice },
    });
  }

  close(): void {
    this.stopped = true;
    this.connectionReady = false;
    this.socketGeneration += 1;
    if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
    this.reconnectTimer = null;
    this.socket?.close();
    this.socket = null;
    this.rejectPendingVision(new Error("Hermes 连接已关闭"));
    this.rejectPendingControls(new Error("Hermes 连接已关闭"));
    this.onStateChange("disconnected");
  }

  private async openSocket(ticket: string): Promise<void> {
    await new Promise<void>((resolve, reject) => {
      const generation = ++this.socketGeneration;
      const socket = new WebSocket(websocketUrl(this.baseUrl));
      this.socket = socket;
      this.connectionReady = false;
      let settled = false;
      const resolveOnce = () => {
        if (settled) return;
        settled = true;
        resolve();
      };
      const rejectOnce = (error: Error) => {
        if (settled) return;
        settled = true;
        reject(error);
      };
      const timeout = window.setTimeout(() => {
        socket.close();
        rejectOnce(new Error("连接 Hermes 超时"));
      }, 15_000);
      socket.onopen = () => {
        if (generation !== this.socketGeneration || this.socket !== socket) return;
        socket.send(JSON.stringify({ type: "auth.ticket", payload: { ticket } }));
      };
      socket.onmessage = (event) => {
        if (generation !== this.socketGeneration || this.socket !== socket) return;
        try {
          const frame = JSON.parse(String(event.data)) as HermesFrame;
          this.settleVisionTurn(frame);
          this.settleControl(frame);
          this.onEvent(frame);
          if (frame.type === "session.ready") {
            window.clearTimeout(timeout);
            this.connectionReady = true;
            this.reconnectAttempt = 0;
            if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
            this.reconnectTimer = null;
            this.onStateChange("connected");
            resolveOnce();
          }
        } catch (error) {
          console.error("[Hermes] 无法处理服务器消息：", error);
        }
      };
      socket.onerror = () => {
        if (generation !== this.socketGeneration || this.socket !== socket) return;
        window.clearTimeout(timeout);
        rejectOnce(new Error("Hermes WebSocket 连接失败"));
      };
      socket.onclose = () => {
        window.clearTimeout(timeout);
        if (generation !== this.socketGeneration || this.socket !== socket) return;
        this.socket = null;
        this.connectionReady = false;
        rejectOnce(new Error("Hermes WebSocket 连接中断"));
        this.rejectPendingVision(new Error("Hermes 连接中断"));
        this.rejectPendingControls(new Error("Hermes 连接中断"));
        if (!this.stopped) this.scheduleReconnect();
      };
    });
  }

  private send(frame: HermesFrame): void {
    if (!this.socket || this.socket.readyState !== WebSocket.OPEN) {
      throw new Error("Hermes 尚未连接");
    }
    this.socket.send(JSON.stringify(frame));
  }

  private settleVisionTurn(frame: HermesFrame): void {
    if (frame.type === "independent.turn.aborted") {
      const targetRequestIds = Array.isArray(frame.payload?.target_request_ids)
        ? frame.payload.target_request_ids.map(String)
        : [];
      for (const requestId of targetRequestIds) {
        const pending = this.pendingVisionTurns.get(requestId);
        if (!pending) continue;
        clearTimeout(pending.timeout);
        pending.cleanupAbort?.();
        this.pendingVisionTurns.delete(requestId);
        pending.reject(new Error("本回合已中断"));
      }
      return;
    }
    if (!frame.request_id) return;
    const pending = this.pendingVisionTurns.get(frame.request_id);
    if (!pending) return;
    if (frame.type === "message.complete" || frame.type === "independent.message.complete") {
      clearTimeout(pending.timeout);
      pending.cleanupAbort?.();
      this.pendingVisionTurns.delete(frame.request_id);
      pending.resolve();
    } else if (frame.type === "error") {
      clearTimeout(pending.timeout);
      pending.cleanupAbort?.();
      this.pendingVisionTurns.delete(frame.request_id);
      pending.reject(new Error(String(frame.payload?.message ?? "视觉请求失败")));
    }
  }

  private rejectPendingVision(error: Error): void {
    for (const pending of this.pendingVisionTurns.values()) {
      clearTimeout(pending.timeout);
      pending.cleanupAbort?.();
      pending.reject(error);
    }
    this.pendingVisionTurns.clear();
  }

  private requestControl(
    type: string,
    payload: Record<string, unknown>,
    expectedType: string,
    timeoutMs = 30_000,
  ): Promise<Record<string, unknown>> {
    const requestId = crypto.randomUUID();
    return new Promise((resolve, reject) => {
      const timeout = setTimeout(() => {
        this.pendingControls.delete(requestId);
        reject(new Error("Hermes 设置请求超时"));
      }, timeoutMs);
      this.pendingControls.set(requestId, { expectedType, resolve, reject, timeout });
      try {
        this.send({ type, request_id: requestId, payload });
      } catch (error) {
        clearTimeout(timeout);
        this.pendingControls.delete(requestId);
        reject(error);
      }
    });
  }

  private settleControl(frame: HermesFrame): void {
    if (!frame.request_id) return;
    const pending = this.pendingControls.get(frame.request_id);
    if (!pending) return;
    if (frame.type !== pending.expectedType && frame.type !== "error") return;
    clearTimeout(pending.timeout);
    this.pendingControls.delete(frame.request_id);
    if (frame.type === "error") {
      pending.reject(new Error(String(frame.payload?.message ?? "Hermes 设置失败")));
    } else {
      pending.resolve(frame.payload);
    }
  }

  private rejectPendingControls(error: Error): void {
    for (const pending of this.pendingControls.values()) {
      clearTimeout(pending.timeout);
      pending.reject(error);
    }
    this.pendingControls.clear();
  }

  private scheduleReconnect(): void {
    if (this.stopped || this.reconnectTimer) return;
    this.onStateChange("connecting");
    const delay = Math.min(1000 * 2 ** this.reconnectAttempt, 15_000);
    this.reconnectAttempt += 1;
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      void this.connect().catch(() => {
        if (!this.stopped) this.scheduleReconnect();
      });
    }, delay);
  }
}
