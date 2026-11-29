import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useChatStore } from "../stores/chatStore";
import { usePetStore } from "../stores/petStore";
import { userMessageText } from "../services/companionMode";
import { PaimonHermesClient } from "../services/hermes/client";
import type { IndependentConversationArchive } from "../services/hermes/client";
import type {
  HermesConnectionState,
  HermesFrame,
  HermesHistoryMessage,
} from "../services/hermes/types";

function historyText(message: HermesHistoryMessage): string {
  const text = historyContent(message);
  return message.role === "user" ? userMessageText(text) : text;
}

function historyContent(message: HermesHistoryMessage): string {
  if (typeof message.text === "string") return message.text;
  if (typeof message.content === "string") return message.content;
  if (Array.isArray(message.content)) {
    return message.content
      .map((part) => (
        typeof part === "string"
          ? part
          : typeof part === "object" && part && "text" in part
            ? String(part.text)
            : ""
      ))
      .join("");
  }
  return "";
}

type SessionScope = "canonical" | "private";

interface RequestOwner {
  scope: SessionScope;
  sessionId: string;
  localUserMessageId?: string;
}

export function useHermes(
  enabled: boolean,
  gatewayUrl: string,
  callbacks: {
    onAssistantStart?: () => void;
    onAssistantDelta?: (delta: string) => void;
    onAssistantComplete?: (text: string) => void | Promise<void>;
  } = {},
  characterName = "角色伴侣",
) {
  const [connectionState, setConnectionState] =
    useState<HermesConnectionState>("disconnected");
  const [statusText, setStatusText] = useState("");
  const [sessionScope, setSessionScope] = useState<SessionScope>("canonical");
  const [sessionFresh, setSessionFresh] = useState(false);
  const [activeSessionId, setActiveSessionId] = useState("");
  const clientRef = useRef<PaimonHermesClient | null>(null);
  const clientGatewayContextKeyRef = useRef<string | null>(null);
  const gatewayIdentityRef = useRef({
    identity: `${enabled}:${gatewayUrl}`,
    generation: 0,
    key: "hermes-gateway-0",
  });
  const gatewayIdentity = `${enabled}:${gatewayUrl}`;
  if (gatewayIdentityRef.current.identity !== gatewayIdentity) {
    const generation = gatewayIdentityRef.current.generation + 1;
    gatewayIdentityRef.current = {
      identity: gatewayIdentity,
      generation,
      key: `hermes-gateway-${generation}`,
    };
  }
  const gatewayContextKey = gatewayIdentityRef.current.key;
  const activeSessionRef = useRef<RequestOwner>({ scope: "canonical", sessionId: "" });
  const pendingRequestOwnersRef = useRef(new Map<string, RequestOwner>());
  const callbacksRef = useRef(callbacks);
  const characterNameRef = useRef(characterName);
  callbacksRef.current = callbacks;
  characterNameRef.current = characterName;

  const handleEvent = useCallback((frame: HermesFrame) => {
    const chat = useChatStore.getState();
    const pet = usePetStore.getState();
    const payload = frame.payload ?? {};
    const matchesPendingRequest = (expectedScope: SessionScope): boolean => {
      if (!frame.request_id) return false;
      const owner = pendingRequestOwnersRef.current.get(frame.request_id);
      const activeSession = activeSessionRef.current;
      if (!owner || owner.scope !== expectedScope) return false;
      if (owner.scope !== activeSession.scope || owner.sessionId !== activeSession.sessionId) {
        return false;
      }
      const frameSessionId = String(frame.session_id ?? payload.conversation_id ?? "");
      return !frameSessionId
        || !activeSession.sessionId
        || frameSessionId === activeSession.sessionId;
    };
    const matchesActiveSession = (expectedScope: SessionScope): boolean => {
      const activeSession = activeSessionRef.current;
      if (activeSession.scope !== expectedScope) return false;
      const frameSessionId = String(frame.session_id ?? payload.conversation_id ?? "");
      return !frameSessionId
        || !activeSession.sessionId
        || frameSessionId === activeSession.sessionId;
    };

    switch (frame.type) {
      case "session.ready": {
        const history = payload.history as { messages?: HermesHistoryMessage[] } | undefined;
        let visibleHistoryCount = 0;
        if (Array.isArray(history?.messages)) {
          const visibleHistory = history.messages
              .filter((message) => message.role === "user" || message.role === "assistant")
              .map((message) => ({
                id: typeof message.id === "string" ? message.id : undefined,
                role: message.role as "user" | "assistant",
                text: historyText(message),
              }))
              .filter((message) => message.text);
          visibleHistoryCount = visibleHistory.length;
          chat.hydrateMessages(visibleHistory, frame.session_id);
        }
        chat.setTyping(false);
        pet.setState("idle");
        const nextScope = payload.session_scope === "private" ? "private" : "canonical";
        const nextSessionId = String(frame.session_id ?? payload.hermes_session_id ?? "");
        activeSessionRef.current = { scope: nextScope, sessionId: nextSessionId };
        pendingRequestOwnersRef.current.clear();
        setSessionScope(nextScope);
        setSessionFresh(payload.fresh === true);
        setActiveSessionId(nextSessionId);
        setStatusText(
          `${nextScope === "private" ? "私密对话" : "共享主对话"}已就绪，载入 ${visibleHistoryCount} 条记录`,
        );
        break;
      }
      case "independent.session.ready": {
        const history = payload.history as { messages?: HermesHistoryMessage[] } | undefined;
        const visibleHistory = Array.isArray(history?.messages)
          ? history.messages
              .filter((message) => message.role === "user" || message.role === "assistant")
              .map((message) => ({
                id: typeof message.id === "string" ? message.id : undefined,
                role: message.role as "user" | "assistant",
                text: historyText(message),
              }))
              .filter((message) => message.text)
          : [];
        const conversationId = String(
          frame.session_id ?? payload.conversation_id ?? "",
        );
        activeSessionRef.current = { scope: "private", sessionId: conversationId };
        pendingRequestOwnersRef.current.clear();
        chat.hydrateMessages(visibleHistory, conversationId);
        chat.setTyping(false);
        pet.setState("idle");
        setSessionScope("private");
        setSessionFresh(visibleHistory.length === 0);
        setActiveSessionId(conversationId);
        setStatusText(`设备私密会话已就绪，载入 ${visibleHistory.length} 条记录`);
        break;
      }
      case "prompt.queued":
        if (!matchesActiveSession("canonical")) break;
        chat.setTyping(true);
        pet.setState("waiting");
        setStatusText("消息已进入队列");
        break;
      case "prompt.accepted":
      case "message.start":
      case "independent.message.start":
        if (!matchesActiveSession(
          frame.type === "independent.message.start" ? "private" : "canonical",
        )) break;
        chat.setTyping(true);
        if (frame.type === "independent.message.start" && frame.request_id) {
          const owner = pendingRequestOwnersRef.current.get(frame.request_id);
          const userServerId = String(payload.user_id ?? "");
          if (owner?.scope === "private" && owner.localUserMessageId && userServerId) {
            chat.markMessagePersisted(owner.localUserMessageId, userServerId);
          }
        }
        chat.startAssistantMessage();
        pet.setState("thinking");
        setStatusText(`${characterNameRef.current}正在思考`);
        if (frame.type === "message.start") callbacksRef.current.onAssistantStart?.();
        break;
      case "message.delta":
        {
          if (!matchesActiveSession("canonical")) break;
          const delta = String(payload.text ?? "");
          chat.appendToLastAssistant(delta);
          callbacksRef.current.onAssistantDelta?.(delta);
        }
        break;
      case "message.complete":
      case "independent.message.complete":
        {
          const expectedScope = frame.type === "message.complete" ? "canonical" : "private";
          const owner = frame.request_id
            ? pendingRequestOwnersRef.current.get(frame.request_id)
            : undefined;
          const locallyOwned = Boolean(owner);
          if (locallyOwned) {
            if (!matchesPendingRequest(expectedScope)) break;
            pendingRequestOwnersRef.current.delete(frame.request_id!);
          } else if (expectedScope !== "canonical" || !matchesActiveSession("canonical")) {
            break;
          }
          const completedText = String(payload.text ?? "").trim() || "……";
          if (expectedScope === "private" && owner) {
            const userServerId = String(payload.user_id ?? "");
            const assistantServerId = String(payload.id ?? "");
            if (owner.localUserMessageId && userServerId) {
              chat.markMessagePersisted(owner.localUserMessageId, userServerId);
            }
            chat.replaceLastAssistant(completedText, assistantServerId || undefined);
          } else {
            chat.replaceLastAssistant(completedText);
          }
          if (callbacksRef.current.onAssistantComplete) {
            void callbacksRef.current.onAssistantComplete(completedText);
          } else {
            pet.setState("review");
            window.setTimeout(() => pet.setState("idle"), 700);
          }
        }
        chat.setTyping(false);
        setStatusText("已同步");
        break;
      case "session.interrupted":
        if (!matchesActiveSession("canonical")) break;
        chat.setTyping(false);
        pet.setState("idle");
        setStatusText("已停止本轮生成");
        break;
      case "independent.turn.aborted":
        if (!matchesActiveSession("private")) break;
        if (Array.isArray(payload.target_request_ids)) {
          payload.target_request_ids.map(String).forEach((requestId) => {
            const owner = pendingRequestOwnersRef.current.get(requestId);
            const userServerId = String(
              (payload.user_message_ids as Record<string, unknown> | undefined)?.[requestId] ?? "",
            );
            if (owner?.scope === "private" && owner.localUserMessageId && userServerId) {
              chat.markMessagePersisted(owner.localUserMessageId, userServerId);
            }
            pendingRequestOwnersRef.current.delete(requestId);
          });
        }
        chat.setTyping(false);
        pet.setState("idle");
        setStatusText("私密会话本轮已中断");
        break;
      case "tool.start":
      case "tool.progress":
        if (!matchesActiveSession("canonical")) break;
        pet.setState("working");
        setStatusText(`正在使用工具：${String(payload.name ?? "")}`);
        break;
      case "tool.complete":
        if (!matchesActiveSession("canonical")) break;
        pet.setState("thinking");
        setStatusText("工具执行完成");
        break;
      case "clarify.request":
        if (!matchesActiveSession("canonical")) break;
        pet.setState("waiting");
        chat.addMessage("assistant", String(payload.question ?? `${characterNameRef.current}需要你补充一些信息。`));
        chat.setTyping(false);
        break;
      case "approval.request":
        if (!matchesActiveSession("canonical")) break;
        pet.setState("waiting");
        chat.addMessage("assistant", "需要你的确认才能继续执行这一步。");
        chat.setTyping(false);
        break;
      case "security.blocked":
        if (!matchesActiveSession("canonical")) break;
        chat.addMessage("assistant", "这一步涉及密码或管理员权限，请到服务器管理端处理。");
        break;
      case "error":
        if (frame.request_id) {
          const owner = pendingRequestOwnersRef.current.get(frame.request_id);
          if (!owner || !matchesPendingRequest(owner.scope)) break;
          const userServerId = String(payload.user_id ?? "");
          if (owner.scope === "private" && owner.localUserMessageId && userServerId) {
            chat.markMessagePersisted(owner.localUserMessageId, userServerId);
          }
          pendingRequestOwnersRef.current.delete(frame.request_id);
        } else if (
          frame.session_id
          && activeSessionRef.current.sessionId
          && frame.session_id !== activeSessionRef.current.sessionId
        ) {
          break;
        }
        chat.setTyping(false);
        pet.setState("failed");
        setStatusText(String(payload.message ?? "连接出现错误"));
        break;
    }
  }, []);

  const gatewayClient = useMemo(() => {
    if (!enabled) return null;
    const clientContextKey = gatewayContextKey;
    return new PaimonHermesClient({
      gatewayUrl,
      onEvent: handleEvent,
      onStateChange: (state) => {
        if (gatewayIdentityRef.current.key === clientContextKey) {
          setConnectionState(state);
        }
      },
    });
  }, [enabled, gatewayContextKey, gatewayUrl, handleEvent]);
  clientRef.current = gatewayClient;
  clientGatewayContextKeyRef.current = gatewayClient ? gatewayContextKey : null;

  const requireDeviceClient = useCallback((expectedGatewayContextKey?: string) => {
    if (!clientRef.current) throw new Error("Hermes 客户端尚未启动");
    if (
      expectedGatewayContextKey !== undefined
      && clientGatewayContextKeyRef.current !== expectedGatewayContextKey
    ) {
      throw new Error("Hermes Gateway 已切换，请重新读取设备列表");
    }
    return clientRef.current;
  }, []);

  const listDevices = useCallback((expectedGatewayContextKey?: string) => (
    requireDeviceClient(expectedGatewayContextKey).listDevices()
  ), [requireDeviceClient]);

  const revokeDevice = useCallback((
    deviceId: number,
    deletePrivateData = false,
    expectedGatewayContextKey?: string,
  ) => (
    requireDeviceClient(expectedGatewayContextKey).revokeDevice(deviceId, deletePrivateData)
  ), [requireDeviceClient]);

  const rotatePairingCode = useCallback((expectedGatewayContextKey?: string) => (
    requireDeviceClient(expectedGatewayContextKey).rotatePairingCode()
  ), [requireDeviceClient]);

  useEffect(() => {
    if (!gatewayClient) {
      setConnectionState("disconnected");
      return;
    }
    const client = gatewayClient;
    void client.connect().catch((error) => {
      if (clientRef.current !== client) return;
      setConnectionState("disconnected");
      setStatusText(String(error));
    });
    return () => {
      client.close();
      if (clientRef.current === client) {
        clientRef.current = null;
        clientGatewayContextKeyRef.current = null;
      }
    };
  }, [gatewayClient]);

  return {
    connectionState,
    statusText,
    sessionScope,
    sessionFresh,
    activeSessionId,
    gatewayContextKey,
    sendText: (text: string, localUserMessageId?: string) => {
      if (!clientRef.current) throw new Error("Hermes 客户端尚未启动");
      const owner = { ...activeSessionRef.current, localUserMessageId };
      if (owner.scope === "private" && !owner.sessionId) {
        throw new Error("私密会话尚未就绪，无法发送消息。");
      }
      const requestId = crypto.randomUUID();
      setSessionFresh(false);
      pendingRequestOwnersRef.current.set(requestId, owner);
      try {
        if (owner.scope === "private" && owner.sessionId) {
          clientRef.current.sendIndependentPrompt(owner.sessionId, text, requestId);
        } else {
          clientRef.current.sendPrompt(text, requestId);
        }
      } catch (error) {
        pendingRequestOwnersRef.current.delete(requestId);
        throw error;
      }
    },
    sendVision: (
      text: string,
      imageDataUrl: string,
      signal?: AbortSignal,
      localUserMessageId?: string,
    ) => {
      if (!clientRef.current) throw new Error("Hermes 客户端尚未启动");
      const owner = { ...activeSessionRef.current, localUserMessageId };
      if (owner.scope === "private" && !owner.sessionId) {
        return Promise.reject(new Error("私密会话尚未就绪，无法发送附件。"));
      }
      const requestId = crypto.randomUUID();
      setSessionFresh(false);
      pendingRequestOwnersRef.current.set(requestId, owner);
      const completion = owner.scope === "private"
        ? clientRef.current.sendIndependentVisionPrompt(
          owner.sessionId,
          text,
          imageDataUrl,
          signal,
          requestId,
        )
        : clientRef.current.sendVisionPrompt(text, imageDataUrl, signal, requestId);
      void completion.then(
        () => pendingRequestOwnersRef.current.delete(requestId),
        () => pendingRequestOwnersRef.current.delete(requestId),
      );
      return completion;
    },
    sendFile: (
      text: string,
      fileDataUrl: string,
      filename: string,
      localUserMessageId?: string,
    ) => {
      if (!clientRef.current) throw new Error("Hermes 客户端尚未启动");
      const owner = { ...activeSessionRef.current, localUserMessageId };
      if (owner.scope === "private" && !owner.sessionId) {
        return Promise.reject(new Error("私密会话尚未就绪，无法发送附件。"));
      }
      const requestId = crypto.randomUUID();
      setSessionFresh(false);
      pendingRequestOwnersRef.current.set(requestId, owner);
      const completion = owner.scope === "private"
        ? clientRef.current.sendIndependentFilePrompt(
          owner.sessionId,
          text,
          fileDataUrl,
          filename,
          requestId,
        )
        : clientRef.current.sendFilePrompt(text, fileDataUrl, filename, requestId);
      void completion.then(
        () => pendingRequestOwnersRef.current.delete(requestId),
        () => pendingRequestOwnersRef.current.delete(requestId),
      );
      return completion;
    },
    interrupt: async () => {
      if (!clientRef.current) throw new Error("Hermes 客户端尚未启动");
      const owner = activeSessionRef.current;
      if (owner.scope === "private") {
        await clientRef.current.interruptIndependent(owner.sessionId);
      } else {
        await clientRef.current.interrupt();
      }
    },
    reloadSession: () => {
      if (!clientRef.current) throw new Error("Hermes 客户端尚未启动");
      clientRef.current.reloadSession();
    },
    openPrivateSession: (fresh = true) => {
      if (!clientRef.current) throw new Error("Hermes 客户端尚未启动");
      return clientRef.current.openPrivateSession(fresh);
    },
    createIndependentConversation: (title = "新私密会话") => {
      if (!clientRef.current) throw new Error("Hermes 客户端尚未启动");
      return clientRef.current.createIndependentConversation(title);
    },
    listIndependentConversations: () => {
      if (!clientRef.current) throw new Error("Hermes 客户端尚未启动");
      return clientRef.current.listIndependentConversations();
    },
    openIndependentSession: (conversationId: string) => {
      if (!clientRef.current) throw new Error("Hermes 客户端尚未启动");
      if (!conversationId) throw new Error("必须明确指定私密会话 ID");
      return clientRef.current.openIndependentSession(conversationId);
    },
    renameIndependentConversation: (conversationId: string, title: string) => {
      if (!clientRef.current) throw new Error("Hermes 客户端尚未启动");
      return clientRef.current.renameIndependentConversation(conversationId, title);
    },
    deleteIndependentConversation: (conversationId: string) => {
      if (!clientRef.current) throw new Error("Hermes 客户端尚未启动");
      return clientRef.current.deleteIndependentConversation(conversationId);
    },
    exportIndependentConversation: (conversationId: string) => {
      if (!clientRef.current) throw new Error("Hermes 客户端尚未启动");
      return clientRef.current.exportIndependentConversation(conversationId);
    },
    importIndependentConversation: (archive: IndependentConversationArchive) => {
      if (!clientRef.current) throw new Error("Hermes 客户端尚未启动");
      return clientRef.current.importIndependentConversation(archive);
    },
    deleteIndependentMessage: (conversationId: string, messageId: string) => {
      if (!clientRef.current) throw new Error("Hermes 客户端尚未启动");
      return clientRef.current.deleteIndependentMessage(conversationId, messageId);
    },
    openCanonicalSession: () => {
      if (!clientRef.current) throw new Error("Hermes 客户端尚未启动");
      return clientRef.current.openCanonicalSession();
    },
    deletePrivateSession: () => {
      if (!clientRef.current) throw new Error("Hermes 客户端尚未启动");
      return clientRef.current.deletePrivateSession();
    },
    listDevices,
    revokeDevice,
    rotatePairingCode,
    getModelOptions: () => {
      if (!clientRef.current) throw new Error("Hermes 客户端尚未启动");
      const owner = activeSessionRef.current;
      if (owner.scope === "private") {
        if (!owner.sessionId) {
          return Promise.reject(new Error("私密会话尚未就绪，无法读取模型。"));
        }
        return clientRef.current.getIndependentModelOptions(owner.sessionId).then((payload) => ({
          providers: Array.isArray(payload.providers) && payload.providers.length > 0
            ? payload.providers
            : [{
                // Older gateways only return a flat model list. Keep that path working.
                slug: "private",
                name: "设备私密模型",
                authenticated: true,
                models: Array.isArray(payload.models)
                  ? payload.models
                      .filter((item) => (
                        item && typeof item === "object"
                        && (item as Record<string, unknown>).availability !== "unavailable"
                      ))
                      .map((item) => String((item as Record<string, unknown>).id ?? ""))
                  : [],
              }],
          model: String(payload.model ?? payload.active_model ?? ""),
          provider: String(payload.provider ?? ""),
          source: payload.source,
        }));
      }
      return clientRef.current.getModelOptions();
    },
    setModel: (value: string, confirmExpensive = false) => {
      if (!clientRef.current) throw new Error("Hermes 客户端尚未启动");
      const owner = activeSessionRef.current;
      if (owner.scope === "private") {
        if (!owner.sessionId) {
          return Promise.reject(new Error("私密会话尚未就绪，无法切换模型。"));
        }
        return clientRef.current.setIndependentModel(owner.sessionId, value);
      }
      return clientRef.current.setModel(value, confirmExpensive);
    },
    pair: async (code: string) => {
      if (!clientRef.current) throw new Error("Hermes 客户端尚未启动");
      await clientRef.current.pair(
        code,
        /Android|iPhone|iPad/i.test(navigator.userAgent)
          ? `${characterNameRef.current}手机`
          : `${characterNameRef.current}桌面`,
      );
    },
  };
}
