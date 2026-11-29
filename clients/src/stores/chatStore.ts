import { create } from "zustand";
import type { ChatMessage } from "../types/pet";
import { sha256Hex } from "../utils/sha256";

/** Maximum number of messages retained in memory. */
const MAX_MESSAGES = 200;

/** Trim oldest messages when the list exceeds the cap. */
function trim(messages: ChatMessage[]): ChatMessage[] {
  return messages.length > MAX_MESSAGES ? messages.slice(-MAX_MESSAGES) : messages;
}

interface ChatStore {
  messages: ChatMessage[];
  isTyping: boolean;
  historySessionId: string;

  addMessage: (role: ChatMessage["role"], text: string) => string;
  appendToLastAssistant: (text: string) => void;
  startAssistantMessage: () => void;
  replaceLastAssistant: (text: string, serverId?: string) => void;
  markMessagePersisted: (localId: string, serverId: string) => void;
  hydrateMessages: (
    messages: Array<Pick<ChatMessage, "role" | "text"> & Partial<Pick<ChatMessage, "id">>>,
    sessionId?: string,
  ) => void;
  setTyping: (isTyping: boolean) => void;
  clearMessages: () => void;
  removeMessage: (id: string) => void;
  discardMessage: (id: string) => void;
  restoreSharedHistory: () => void;
}

// v3 is a one-time visibility reset for 1.4.1. Android keeps WebView storage
// across APK upgrades, so a previous "clear local display" could otherwise
// continue hiding the entire canonical transcript after reinstalling the app.
const HIDDEN_MESSAGES_KEY = "paimon-pet-hidden-message-ids-v4";
const LEGACY_HIDDEN_MESSAGES_KEY = "paimon-pet-hidden-message-signatures-v3";

function hiddenMessagesKey(sessionId: string): string {
  return sessionId ? `${HIDDEN_MESSAGES_KEY}:${sessionId}` : HIDDEN_MESSAGES_KEY;
}

function purgeLegacyHiddenSignatures(): void {
  const prefixes = [
    "paimon-pet-hidden-message-signatures-v2",
    LEGACY_HIDDEN_MESSAGES_KEY,
  ];
  const stale: string[] = [];
  for (let index = 0; index < localStorage.length; index += 1) {
    const key = localStorage.key(index);
    if (key && prefixes.some((prefix) => key === prefix || key.startsWith(`${prefix}:`))) {
      stale.push(key);
    }
  }
  stale.forEach((key) => localStorage.removeItem(key));
}

function hiddenMessageIds(sessionId: string): Set<string> {
  try {
    purgeLegacyHiddenSignatures();
    const key = hiddenMessagesKey(sessionId);
    const stored = JSON.parse(localStorage.getItem(key) ?? "[]") as string[];
    const digests = stored.map((item) => (
      /^[0-9a-f]{64}$/.test(item) ? item : sha256Hex(item)
    ));
    if (stored.some((item, index) => item !== digests[index])) {
      localStorage.setItem(key, JSON.stringify(digests));
    }
    return new Set(digests);
  } catch {
    return new Set();
  }
}

function rememberHidden(
  messages: Array<Pick<ChatMessage, "id">>,
  sessionId: string,
): void {
  const hidden = hiddenMessageIds(sessionId);
  messages.forEach((message) => hidden.add(sha256Hex(message.id)));
  localStorage.setItem(
    hiddenMessagesKey(sessionId),
    JSON.stringify([...hidden].slice(-500)),
  );
}

export const useChatStore = create<ChatStore>((set) => ({
  messages: [],
  isTyping: false,
  historySessionId: "",

  addMessage: (role, text) => {
    const id = crypto.randomUUID();
    set((prev) => ({
      messages: trim([
        ...prev.messages,
        {
          id,
          role,
          text,
          timestamp: Date.now(),
          serverPersisted: false,
        },
      ]),
    }));
    return id;
  },

  appendToLastAssistant: (text) =>
    set((prev) => {
      const msgs = [...prev.messages];
      const lastIdx = msgs.length - 1;
      if (lastIdx >= 0 && msgs[lastIdx].role === "assistant") {
        msgs[lastIdx] = { ...msgs[lastIdx], text: msgs[lastIdx].text + text };
      } else {
        msgs.push({
          id: crypto.randomUUID(),
          role: "assistant",
          text,
          timestamp: Date.now(),
        });
      }
      return { messages: trim(msgs) };
    }),

  startAssistantMessage: () =>
    set((prev) => {
      const last = prev.messages[prev.messages.length - 1];
      if (last?.role === "assistant" && last.text === "") return prev;
      return {
        messages: trim([
          ...prev.messages,
          {
            id: crypto.randomUUID(),
            role: "assistant",
            text: "",
            timestamp: Date.now(),
          },
        ]),
      };
    }),

  replaceLastAssistant: (text, serverId) =>
    set((prev) => {
      const msgs = [...prev.messages];
      const lastIdx = msgs.length - 1;
      if (lastIdx >= 0 && msgs[lastIdx].role === "assistant") {
        msgs[lastIdx] = {
          ...msgs[lastIdx],
          id: serverId || msgs[lastIdx].id,
          text,
          serverPersisted: serverId ? true : msgs[lastIdx].serverPersisted,
        };
      } else {
        msgs.push({
          id: serverId || crypto.randomUUID(),
          role: "assistant",
          text,
          timestamp: Date.now(),
          serverPersisted: Boolean(serverId),
        });
      }
      return { messages: trim(msgs) };
    }),

  markMessagePersisted: (localId, serverId) => set((state) => ({
    messages: state.messages.map((message) => (
      message.id === localId
        ? { ...message, id: serverId, serverPersisted: true }
        : message
    )),
  })),

  hydrateMessages: (messages, sessionId = "") =>
    set(() => {
      const hidden = hiddenMessageIds(sessionId);
      const hydrated = messages.map((message, index) => ({
        id: message.id ?? `legacy:${sessionId}:${index}:${message.role}`,
        role: message.role,
        text: message.text,
        timestamp: Date.now(),
        serverPersisted: Boolean(message.id),
      }));
      return {
        historySessionId: sessionId,
        messages: trim(
          hydrated.filter((message) => !hidden.has(sha256Hex(message.id))),
        ),
      };
    }),

  setTyping: (isTyping) => set({ isTyping }),

  clearMessages: () => set((state) => {
    rememberHidden(state.messages, state.historySessionId);
    return { messages: [] };
  }),
  removeMessage: (id) => set((state) => {
    const target = state.messages.find((message) => message.id === id);
    if (target) rememberHidden([target], state.historySessionId);
    return { messages: state.messages.filter((message) => message.id !== id) };
  }),
  discardMessage: (id) => set((state) => ({
    messages: state.messages.filter((message) => message.id !== id),
  })),
  restoreSharedHistory: () => set((state) => {
    localStorage.removeItem(hiddenMessagesKey(state.historySessionId));
    return { messages: [] };
  }),
}));
