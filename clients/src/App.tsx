import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import { getCurrentWindow, PhysicalPosition, primaryMonitor } from "@tauri-apps/api/window";
import "./App.css";
import { useSettingsStore } from "./stores/settingsStore";
import { useChatStore } from "./stores/chatStore";
import { usePetStore } from "./stores/petStore";
import { useAudio } from "./hooks/useAudio";
import { useHermes } from "./hooks/useHermes";
import { SettingsPanel } from "./settings/SettingsPanel";
import { isTauriRuntime } from "./platform/runtime";
import { synthesizePaimonVoice } from "./services/hermes/voice";
import { StreamingSpeechChunker } from "./services/hermes/streamingSpeech";
import {
  recognizeChineseSpeech,
  stopActiveSpeechCapture,
} from "./services/hermes/speechInput";
import { MarkdownMessage } from "./components/MarkdownMessage";
import { CameraPanel, type CameraCaptureContext } from "./components/CameraPanel";
import { SessionManager } from "./components/SessionManager";
import { AdventureJournal } from "./components/AdventureJournal";
import type { LocalVisionEvent } from "./services/localVision";
import {
  applyCharacterTheme,
  clearCharacterTheme,
  DEFAULT_CHARACTER_COPY,
  loadCharacterPackCatalog,
  resolveCharacterCopy,
  resolveCharacterPack,
} from "./services/characterPackService";
import type { CharacterVoiceProfile } from "./types/characterPack";
import {
  applyCompanionMode,
  COMPANION_MODEL_PRESETS,
  CONVERSATION_STYLES,
  DEFAULT_COMPANION_MODEL,
  mergeModelOptions,
  migrateModelSelection,
  parseCompanionModeCommand,
  parseModelSwitchCommand,
} from "./services/companionMode";
import type { AiSettings } from "./types/settings";
import {
  normalizeModelInventory,
  type IndependentConversation,
  type IndependentConversationArchive,
  type HermesModelOption,
} from "./services/hermes/client";

const PhaserWrapper = lazy(() => import("./PhaserWrapper"));

type VoiceInputOutcome = "ok" | "retry" | "fatal";
type VoiceInputOptions = {
  allowServerFallback?: boolean;
  autoMode?: boolean;
  cameraGeneration?: number;
};
type VoiceInputHandler = (interruptIfBusy?: boolean, options?: VoiceInputOptions) => Promise<VoiceInputOutcome>;

function App() {
  const settings = useSettingsStore((s) => s.settings);
  const updateGeneral = useSettingsStore((s) => s.updateGeneral);
  const updatePet = useSettingsStore((s) => s.updatePetSettings);
  const updateAi = useSettingsStore((s) => s.updateAiSettings);
  const messages = useChatStore((s) => s.messages);
  const isTyping = useChatStore((s) => s.isTyping);
  const addMessage = useChatStore((s) => s.addMessage);
  const setTyping = useChatStore((s) => s.setTyping);
  const clearMessages = useChatStore((s) => s.clearMessages);
  const removeMessage = useChatStore((s) => s.removeMessage);
  const discardMessage = useChatStore((s) => s.discardMessage);
  const restoreSharedHistory = useChatStore((s) => s.restoreSharedHistory);
  const setPetState = usePetStore((s) => s.setState);
  const { playBase64AudioSequence, stop } = useAudio();

  const [startMessage, setStartMessage] = useState<string | null>(null);
  const [inputText, setInputText] = useState("");
  const [showSettings, setShowSettings] = useState(false);
  const [chatOpen, setChatOpen] = useState(() => !isTauriRuntime());
  const [recording, setRecording] = useState(false);
  const [assistantSpeaking, setAssistantSpeaking] = useState(false);
  const [modelOptions, setModelOptions] = useState<HermesModelOption[]>(
    COMPANION_MODEL_PRESETS,
  );
  const [activeModel, setActiveModel] = useState(DEFAULT_COMPANION_MODEL);
  const [modelSwitching, setModelSwitching] = useState(false);
  const [modelStatus, setModelStatus] = useState("启动后将读取服务端模型…");
  const [speechInputStatus, setSpeechInputStatus] = useState("");
  const [pairingCode, setPairingCode] = useState("");
  const [pairingError, setPairingError] = useState("");
  const [pairing, setPairing] = useState(false);
  const [cameraOpen, setCameraOpen] = useState(false);
  const [cameraMonitoring, setCameraMonitoring] = useState(false);
  const [cameraSessionStartedAt, setCameraSessionStartedAt] = useState(0);
  const [sessionManagerOpen, setSessionManagerOpen] = useState(false);
  const [sessionSwitching, setSessionSwitching] = useState(false);
  const [sessionSwitchStatus, setSessionSwitchStatus] = useState("");
  const [independentConversations, setIndependentConversations] = useState<IndependentConversation[]>([]);
  const [independentConversationsLoading, setIndependentConversationsLoading] = useState(false);
  const [characterCopy, setCharacterCopy] = useState(DEFAULT_CHARACTER_COPY);
  const [characterVoiceProfile, setCharacterVoiceProfile] = useState<CharacterVoiceProfile | null>(null);
  const [appearanceError, setAppearanceError] = useState("");
  const chatEndRef = useRef<HTMLDivElement>(null);
  const attachmentInputRef = useRef<HTMLInputElement>(null);
  const idleTimerRef = useRef<ReturnType<typeof setTimeout>>(undefined);
  const speechChunkerRef = useRef(new StreamingSpeechChunker());
  const speechGenerationRef = useRef(0);
  const speechPlaybackRef = useRef<Promise<void>>(Promise.resolve());
  const speechSynthesisRef = useRef<Promise<void>>(Promise.resolve());
  const speechAbortRef = useRef(new AbortController());
  const localVisionReactionTimerRef = useRef<ReturnType<typeof setTimeout>>(undefined);
  const cameraVoiceAutoTimerRef = useRef<ReturnType<typeof setTimeout>>(undefined);
  const cameraVoiceAutoRunningRef = useRef(false);
  const cameraVoiceGenerationRef = useRef(0);
  const cameraVoiceFailureRef = useRef(0);
  const recordingRef = useRef(recording);
  const isTypingRef = useRef(isTyping);
  const assistantSpeakingRef = useRef(assistantSpeaking);
  const cameraVoiceInputRef = useRef<VoiceInputHandler | null>(null);
  recordingRef.current = recording;
  isTypingRef.current = isTyping;
  assistantSpeakingRef.current = assistantSpeaking;
  const startupModelAppliedRef = useRef(false);
  const companionDirectivePendingRef = useRef(false);
  const sessionSwitchingRef = useRef(false);
  const composerSendingRef = useRef(false);

  useEffect(() => {
    document.getElementById("boot-status")?.remove();
  }, []);

  useLayoutEffect(() => {
    let cancelled = false;
    clearCharacterTheme();
    setCharacterCopy(DEFAULT_CHARACTER_COPY);
    setCharacterVoiceProfile(null);
    setAppearanceError("");
    void loadCharacterPackCatalog()
      .then((catalog) => {
        if (cancelled) return;
        const resolved = resolveCharacterPack(catalog, settings.pet.characterPackId);
        applyCharacterTheme(resolved.theme);
        setCharacterCopy(resolveCharacterCopy(resolved.pack));
        setCharacterVoiceProfile(resolved.voiceProfile);
      })
      .catch((error) => {
        if (cancelled) return;
        clearCharacterTheme();
        setAppearanceError("角色外观暂时无法加载，请在设置中重试。");
        console.warn("[Theme] Unable to apply character theme:", error);
      });
    return () => { cancelled = true; };
  }, [settings.pet.characterPackId]);

  const queueSpeechChunks = useCallback((chunks: string[]) => {
    if (settings.general.muted) return;
    if (!characterVoiceProfile) {
      setStartMessage("角色语音配置正在加载，文字回复仍可正常使用。");
      return;
    }
    if (characterVoiceProfile.enginePolicy === "unconfigured") {
      setStartMessage("当前角色暂未配置语音，文字回复仍可正常使用。");
      return;
    }
    const generation = speechGenerationRef.current;
    if (chunks.length > 0) setAssistantSpeaking(true);
    for (const chunk of chunks) {
      // Start synthesis immediately. Playback stays ordered, while later audio
      // can be prepared in parallel with Hermes generation and current speech.
      const signal = speechAbortRef.current.signal;
      const preparedAudio = speechSynthesisRef.current.then(async () => {
        if (generation !== speechGenerationRef.current || signal.aborted) return [];
        return synthesizePaimonVoice(
          settings.ai.hermesGatewayUrl,
          "http://127.0.0.1:8021",
          chunk,
          signal,
          characterVoiceProfile,
          settings.voice.usePairedComputerVoiceNode,
        );
      }).then(
        (segments) => ({ segments, error: null as unknown }),
        (error) => ({ segments: [] as string[], error }),
      );
      speechSynthesisRef.current = preparedAudio.then(() => undefined);
      speechPlaybackRef.current = speechPlaybackRef.current.catch(() => undefined).then(async () => {
        const result = await preparedAudio;
        if (generation !== speechGenerationRef.current) return;
        if (result.error) {
          console.warn("[Voice] Character streaming speech unavailable:", result.error);
          setStartMessage("当前角色语音暂不可用，文字回复仍可正常使用。");
          return;
        }
        setPetState("speaking");
        try {
          await playBase64AudioSequence(result.segments);
        } catch (error) {
          console.warn("[Voice] Unable to play one streaming speech chunk:", error);
        }
      });
    }
  }, [
    playBase64AudioSequence,
    characterVoiceProfile,
    setPetState,
    settings.ai.hermesGatewayUrl,
    settings.general.muted,
    settings.voice.usePairedComputerVoiceNode,
  ]);

  const hermesCallbacks = useMemo(() => ({
    onAssistantStart: () => {
      setStartMessage(null);
      speechAbortRef.current.abort();
      speechAbortRef.current = new AbortController();
      speechGenerationRef.current += 1;
      speechChunkerRef.current.reset();
      speechPlaybackRef.current = Promise.resolve();
      speechSynthesisRef.current = Promise.resolve();
      setAssistantSpeaking(false);
      stop();
    },
    onAssistantDelta: (delta: string) => {
      queueSpeechChunks(speechChunkerRef.current.push(delta));
    },
    onAssistantComplete: async (completedText: string) => {
      const chunker = speechChunkerRef.current;
      const tail = chunker.flush();
      if (tail.length > 0) {
        queueSpeechChunks(tail);
      } else if (!chunker.hasReceivedText()) {
        queueSpeechChunks([completedText]);
      }
      const generation = speechGenerationRef.current;
      await speechPlaybackRef.current;
      if (generation === speechGenerationRef.current) {
        setAssistantSpeaking(false);
        setPetState("review");
        window.setTimeout(() => {
          if (generation === speechGenerationRef.current) setPetState("idle");
        }, 700);
      }
    },
  }), [queueSpeechChunks, setPetState, stop]);

  const hermes = useHermes(
    true,
    settings.ai.hermesGatewayUrl,
    hermesCallbacks,
    characterCopy.characterName,
  );

  const handleInterrupt = async (): Promise<void> => {
    stop();
    speechAbortRef.current.abort();
    speechAbortRef.current = new AbortController();
    speechGenerationRef.current += 1;
    speechChunkerRef.current.reset();
    speechPlaybackRef.current = Promise.resolve();
    speechSynthesisRef.current = Promise.resolve();
    setAssistantSpeaking(false);
    try {
      await hermes.interrupt();
    } catch {
      // The status indicator already shows a disconnected Hermes gateway.
    }
    setPetState("idle");
  };

  const runSessionAction = async (
    label: string,
    action: () => Promise<void>,
  ): Promise<boolean> => {
    if (sessionSwitchingRef.current) return false;
    sessionSwitchingRef.current = true;
    setSessionSwitching(true);
    setSessionSwitchStatus(`正在${label}…`);
    await handleInterrupt();
    try {
      await action();
      setSessionSwitchStatus(`已${label}`);
      return true;
    } catch (error) {
      setSessionSwitchStatus(`${label}失败：${String(error)}`);
      return false;
    } finally {
      sessionSwitchingRef.current = false;
      setSessionSwitching(false);
    }
  };

  const switchSessionModel = async (value: string, announce = true): Promise<boolean> => {
    if (isTyping || assistantSpeaking) handleInterrupt();
    setModelSwitching(true);
    setModelStatus("正在切换同一 Hermes 会话的模型…");
    try {
      let result = await hermes.setModel(value);
      if (result.confirm_required === true) {
        const confirmed = window.confirm(
          `${String(result.confirm_message ?? "该模型可能产生较高费用。")}\n\n确认切换吗？`,
        );
        if (!confirmed) {
          setModelStatus("已取消模型切换");
          return false;
        }
        result = await hermes.setModel(value, true);
      }
      const selected = String(result.value ?? result.model ?? migrateModelSelection(value));
      setActiveModel(migrateModelSelection(value));
      setModelStatus(`当前：${selected}`);
      if (announce) {
        addMessage(
          "assistant",
          `已切换 Hermes 会话模型为 ${selected}。后续文字、图片和工具回合使用同一模型。`,
        );
      }
      return true;
    } catch (error) {
      setModelStatus(`切换失败，已保留原模型：${String(error)}`);
      if (announce) addMessage("assistant", `（模型切换失败，仍使用原模型：${String(error)}）`);
      return false;
    } finally {
      setModelSwitching(false);
    }
  };

  useEffect(() => {
    if (hermes.connectionState !== "connected" || startupModelAppliedRef.current) return;
    startupModelAppliedRef.current = true;
    void (async () => {
      try {
        const inventory = normalizeModelInventory(await hermes.getModelOptions());
        setModelOptions(mergeModelOptions(inventory.options));
        setActiveModel(inventory.activeValue);
        setModelStatus(`当前：${inventory.activeLabel}`);
      } catch (error) {
        console.warn("[Models] Unable to verify the startup model:", error);
      }
    })();
  }, [hermes.connectionState]);

  const refreshActiveModel = async (): Promise<void> => {
    const inventory = normalizeModelInventory(await hermes.getModelOptions());
    setModelOptions(mergeModelOptions(inventory.options));
    setActiveModel(inventory.activeValue);
    setModelStatus(`当前：${inventory.activeLabel}`);
  };

  const applyIndependentModel = (
    conversation: IndependentConversation,
    ready: Record<string, unknown>,
  ): string => {
    const model = String(ready.model ?? conversation.model ?? "").trim() || "服务器默认模型";
    setActiveModel(model);
    setModelStatus(`当前：${model}`);
    setIndependentConversations((current) => current.map((item) => (
      item.id === conversation.id ? { ...item, model } : item
    )));
    return model;
  };

  const openIndependentConversation = async (
    conversation: IndependentConversation,
    fresh: boolean,
  ): Promise<string> => {
    const ready = await hermes.openIndependentSession(conversation.id);
    updateAi({
      companionMode: "private",
      privateSessionPolicy: "isolated",
      privateConversationId: conversation.id,
    });
    companionDirectivePendingRef.current = fresh;
    return applyIndependentModel(conversation, ready);
  };

  const loadIndependentConversations = async (): Promise<IndependentConversation[]> => {
    setIndependentConversationsLoading(true);
    try {
      const conversations = await hermes.listIndependentConversations();
      const sorted = [...conversations].sort((left, right) => (
        (right.updated_at ?? 0) - (left.updated_at ?? 0)
      ));
      setIndependentConversations(sorted);
      return sorted;
    } catch (error) {
      setSessionSwitchStatus(`读取独立对话失败：${String(error)}`);
      return [];
    } finally {
      setIndependentConversationsLoading(false);
    }
  };

  const runSessionMutation = async (
    label: string,
    action: () => Promise<void>,
  ): Promise<boolean> => {
    if (sessionSwitchingRef.current) return false;
    sessionSwitchingRef.current = true;
    setSessionSwitching(true);
    setSessionSwitchStatus(`正在${label}…`);
    try {
      await action();
      setSessionSwitchStatus(`已${label}`);
      return true;
    } catch (error) {
      setSessionSwitchStatus(`${label}失败：${String(error)}`);
      return false;
    } finally {
      sessionSwitchingRef.current = false;
      setSessionSwitching(false);
    }
  };

  const openSessionManager = () => {
    setSessionManagerOpen(true);
    void loadIndependentConversations();
  };

  const selectSessionForMode = async (
    mode: AiSettings["companionMode"],
  ): Promise<boolean> => {
    const isPrivate = mode === "private" || mode === "finance-private";
    try {
      if (isPrivate && settings.ai.privateSessionPolicy === "isolated") {
        if (hermes.sessionScope !== "private") {
          let selectedModel = "";
          const switched = await runSessionAction("打开设备私密会话", async () => {
            let conversationId = settings.ai.privateConversationId;
            let conversations = independentConversations;
            if (conversations.length === 0) {
              conversations = await loadIndependentConversations();
            }
            let conversation = conversations.find((item) => item.id === conversationId);
            if (conversationId) {
              try {
                if (!conversation) {
                  conversation = { id: conversationId, title: "设备私密会话", model: "" };
                }
                selectedModel = await openIndependentConversation(conversation, false);
              } catch {
                conversationId = "";
                conversation = undefined;
              }
            }
            if (!conversationId) {
              conversation = await hermes.createIndependentConversation("新私密会话");
              conversationId = conversation.id;
              setIndependentConversations((current) => [conversation!, ...current]);
              selectedModel = await openIndependentConversation(conversation, true);
            }
          });
          if (!switched) return false;
          setSessionSwitchStatus(`当前：${selectedModel}`);
        }
      } else if (hermes.sessionScope === "private") {
        const switched = await runSessionAction("回到共享主对话", async () => {
          await hermes.openCanonicalSession();
          await refreshActiveModel();
        });
        if (!switched) return false;
      }
      return true;
    } catch (error) {
      setModelStatus(`会话切换失败：${String(error)}`);
      return false;
    }
  };

  const ensureCompanionModel = async (alignConfiguredMode = true): Promise<boolean> => {
    if (modelSwitching) {
      setModelStatus("正在等待 Hermes 确认模型切换，请稍后发送…");
      return false;
    }
    // Voice input must stay in the currently visible scope. Explicit mode
    // commands and normal text sends are the only paths that align settings.
    return !alignConfiguredMode || selectSessionForMode(settings.ai.companionMode);
  };

  const activateCompanionMode = async (
    mode: AiSettings["companionMode"],
  ): Promise<boolean> => {
    if (!(await selectSessionForMode(mode))) return false;
    updateAi({ companionMode: mode });
    companionDirectivePendingRef.current = true;
    return true;
  };

  const modeNotice = (mode: AiSettings["companionMode"]): string => {
    if (mode === "private" || mode === "finance-private") {
      return settings.ai.privateSessionPolicy === "isolated"
        ? "已进入设备隔离的私密会话，使用该会话保存的模型。"
        : "已进入私密陪伴模式，当前沿用共享主对话。";
    }
    const names = { general: "综合陪伴", study: "学习陪伴", work: "工作陪伴", life: "生活陪伴" };
    return `已切换到${names[mode]}，当前使用共享主对话。`;
  };

  const companionPrompt = (text: string): string => {
    const needsDirective = companionDirectivePendingRef.current || hermes.sessionFresh;
    companionDirectivePendingRef.current = false;
    const { ai, pet } = useSettingsStore.getState().settings;
    const characterId = ai.chatPersona === "big-fish" ? "big-fish" : pet.characterPackId;
    return applyCompanionMode(text, ai.companionMode, ai.conversationStyle, needsDirective, characterId);
  };

  useEffect(() => {
    if (!settings.general.muted) return;
    speechAbortRef.current.abort();
    speechAbortRef.current = new AbortController();
    speechGenerationRef.current += 1;
    speechChunkerRef.current.reset();
    speechPlaybackRef.current = Promise.resolve();
    speechSynthesisRef.current = Promise.resolve();
    setAssistantSpeaking(false);
    stop();
    setPetState("idle");
  }, [settings.general.muted, setPetState, stop]);

  useEffect(() => {
    const reportDiagnostics = async () => {
      if (!isTauriRuntime()) return;
      await new Promise((resolve) => window.setTimeout(resolve, 1000));
      const appWindow = getCurrentWindow();
      const title = await appWindow.title();
      if (!title.startsWith("PAIMON_DIAG")) return;

      await new Promise((resolve) => window.setTimeout(resolve, 2000));
      const images = Array.from(document.images).map((image) => {
        const rect = image.getBoundingClientRect();
        return {
          src: image.getAttribute("src"),
          complete: image.complete,
          naturalWidth: image.naturalWidth,
          naturalHeight: image.naturalHeight,
          rect: [rect.x, rect.y, rect.width, rect.height],
        };
      });
      await appWindow.setTitle(
        `PAIMON_DIAG ${JSON.stringify({
          href: location.href,
          viewport: [innerWidth, innerHeight],
          rootChildren: document.getElementById("root")?.childElementCount ?? -1,
          images,
        })}`,
      );
    };

    reportDiagnostics().catch((error) => {
      console.warn("[Diagnostics] Unable to report runtime state:", error);
    });
  }, []);

  // Put the native pet near the bottom-right corner on launch.
  useEffect(() => {
    if (!isTauriRuntime()) return;

    const positionPet = async () => {
      await new Promise((resolve) => window.setTimeout(resolve, 500));
      const monitor = await primaryMonitor();
      if (!monitor) return;

      const appWindow = getCurrentWindow();
      const windowSize = await appWindow.outerSize();
      const x = monitor.position.x + monitor.size.width - windowSize.width - 32;
      const y = monitor.position.y + monitor.size.height - windowSize.height - 80;
      await appWindow.setPosition(new PhysicalPosition(x, y));
    };

    positionPet().catch((error) => {
      console.warn("[Window] Unable to set initial pet position:", error);
    });
  }, []);

  // Wire always-on-top setting
  useEffect(() => {
    if (!isTauriRuntime()) return;
    getCurrentWindow().setAlwaysOnTop(settings.pet.alwaysOnTop).catch(() => {});
  }, [settings.pet.alwaysOnTop]);

  // Click-through mode — only activate when user explicitly enables it AND no panels open
  useEffect(() => {
    if (!isTauriRuntime()) return;
    if (settings.pet.clickThrough && !chatOpen && !showSettings && !cameraOpen) {
      // PhaserWrapper handles hover-based toggle via polling
    } else {
      getCurrentWindow().setIgnoreCursorEvents(false).catch(() => {});
    }
  }, [settings.pet.clickThrough, chatOpen, showSettings, cameraOpen]);

  // Large shared histories must be visible immediately; a smooth scroll over
  // tens of thousands of pixels can leave the message pane apparently blank.
  useLayoutEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "auto", block: "end" });
  }, [messages]);

  // Scroll to bottom when reopening chat panel
  useEffect(() => {
    if (chatOpen) {
      requestAnimationFrame(() => {
        chatEndRef.current?.scrollIntoView({ behavior: "instant" });
      });
    }
  }, [chatOpen]);

  // Auto-hide chat after idle
  const resetIdleTimer = useCallback(() => {
    if (idleTimerRef.current) clearTimeout(idleTimerRef.current);
    idleTimerRef.current = setTimeout(() => {
      if (showSettings || cameraOpen || recording || isTyping || assistantSpeaking) return;
      setChatOpen(false);
    }, 5 * 60 * 1000);
  }, [assistantSpeaking, cameraOpen, isTyping, recording, showSettings]);

  useEffect(() => {
    if (!isTauriRuntime()) return;
    let unlisteners: (() => void)[] = [];

    void (async () => {
      unlisteners.push(
        await listen("show-chat-controls", () => {
          setChatOpen(true);
          resetIdleTimer();
        })
      );
      unlisteners.push(
        await listen("toggle-mute", () => {
          updateGeneral({ muted: !settings.general.muted });
        })
      );
      unlisteners.push(
        await listen("toggle-clickthrough", () => {
          updatePet({ clickThrough: !settings.pet.clickThrough });
        })
      );
    })();

    return () => {
      unlisteners.forEach((fn) => fn());
    };
  }, [settings.general.muted, settings.pet.clickThrough, updateGeneral, updatePet, resetIdleTimer]);

  const handleSendText = async () => {
    const text = inputText.trim();
    if (!text || isTyping || composerSendingRef.current) return;
    composerSendingRef.current = true;
    let localUserMessageId: string | undefined;
    try {
      const modelCommand = parseModelSwitchCommand(text);
      if (modelCommand) {
        addMessage("user", text);
        setInputText("");
        await switchSessionModel(modelCommand);
        return;
      }
      const modeCommand = parseCompanionModeCommand(text);
      if (modeCommand) {
        setInputText("");
        const activated = await activateCompanionMode(modeCommand);
        addMessage("user", text);
        addMessage("assistant", activated ? modeNotice(modeCommand) : "（私密会话或模型尚未就绪，请检查会话状态。）");
        setPetState(activated ? "idle" : "failed");
        return;
      }
      if (!(await ensureCompanionModel())) {
        addMessage("assistant", "（私密会话或模型尚未就绪，本轮未发送。）");
        setPetState("idle");
        return;
      }
      // The target session hydrates its transcript while it opens.
      localUserMessageId = addMessage("user", text);
      hermes.sendText(companionPrompt(text), localUserMessageId);
      setInputText((current) => current.trim() === text ? "" : current);
      setPetState("thinking");
      resetIdleTimer();
    } catch (err) {
      if (localUserMessageId) discardMessage(localUserMessageId);
      addMessage("assistant", "（Hermes 连接失败：" + String(err) + "）");
      setTyping(false);
      setPetState("failed");
    } finally {
      composerSendingRef.current = false;
    }
  };

  const handleHermesVoiceInput = async (
    interruptIfBusy = false,
    options: VoiceInputOptions = {},
  ): Promise<VoiceInputOutcome> => {
    if (recording) {
      if (stopActiveSpeechCapture()) setSpeechInputStatus("正在识别录音");
      return "retry";
    }
    if (isTyping || assistantSpeaking) {
      if (!interruptIfBusy) return "fatal";
      handleInterrupt();
    }
    setRecording(true);
    setPetState("listening");
    setStartMessage(null);
    resetIdleTimer();
    let retainSpeechStatus = false;
    try {
      const result = await recognizeChineseSpeech(
        settings.ai.hermesGatewayUrl,
        characterCopy.characterName,
        setSpeechInputStatus,
        {
          allowServerFallback: options.allowServerFallback ?? true,
          preferServerFallback: options.autoMode === true,
          forceServerFallback: options.autoMode === true,
        },
      );
      if (
        options.autoMode
        && options.cameraGeneration !== undefined
        && options.cameraGeneration !== cameraVoiceGenerationRef.current
      ) {
        return "retry";
      }
      const localUserMessageId = addMessage("user", result.text);
      const modelCommand = parseModelSwitchCommand(result.text);
      if (modelCommand) {
        await switchSessionModel(modelCommand);
        return "ok";
      }
      const modeCommand = parseCompanionModeCommand(result.text);
      if (modeCommand) {
        const activated = await activateCompanionMode(modeCommand);
        addMessage(
          "assistant",
          activated ? modeNotice(modeCommand) : "（私密会话或模型尚未就绪。）",
        );
        setPetState(activated ? "idle" : "failed");
        return "ok";
      }
      if (!(await ensureCompanionModel(false))) {
        addMessage("assistant", "（私密会话或模型尚未就绪，本轮未发送。）");
        setPetState("idle");
        return "fatal";
      }
      setPetState("thinking");
      hermes.sendText(companionPrompt(result.text), localUserMessageId);
      if (result.engine === "local-whisper") {
        setStartMessage("已通过本机 Whisper 完成语音识别");
      }
      return "ok";
    } catch (error) {
      if (
        options.autoMode
        && options.cameraGeneration !== undefined
        && options.cameraGeneration !== cameraVoiceGenerationRef.current
      ) {
        return "retry";
      }
      const message = error instanceof Error ? error.message : String(error);
      if (options.autoMode && /没有识别到语音|语音输入已取消|语音识别超时|没有录到声音/.test(message)) {
        setSpeechInputStatus(message);
        retainSpeechStatus = true;
        return "retry";
      }
      if (options.autoMode) {
        setSpeechInputStatus(message);
        retainSpeechStatus = true;
      }
      if (options.autoMode && !/权限|拒绝|不支持|MediaRecorder|getUserMedia|录音启动失败|录音失败/.test(message)) {
        return "retry";
      }
      setStartMessage(error instanceof Error ? error.message : String(error));
      setPetState("idle");
      return "fatal";
    } finally {
      setRecording(false);
      if (!retainSpeechStatus) setSpeechInputStatus("");
    }
  };
  cameraVoiceInputRef.current = handleHermesVoiceInput;

  const stopCameraVoiceAutoLoop = useCallback(() => {
    cameraVoiceAutoRunningRef.current = false;
    cameraVoiceGenerationRef.current += 1;
    cameraVoiceFailureRef.current = 0;
    stopActiveSpeechCapture();
    if (cameraVoiceAutoTimerRef.current) clearTimeout(cameraVoiceAutoTimerRef.current);
    cameraVoiceAutoTimerRef.current = undefined;
  }, []);

  const runCameraVoiceAutoLoop = useCallback(() => {
    if (!cameraOpen || !cameraMonitoring || cameraVoiceAutoRunningRef.current) return;
    cameraVoiceAutoRunningRef.current = true;
    const generation = ++cameraVoiceGenerationRef.current;
    cameraVoiceFailureRef.current = 0;

    const scheduleNext = (delay: number) => {
      if (
        !cameraVoiceAutoRunningRef.current
        || generation !== cameraVoiceGenerationRef.current
        || !cameraOpen
        || !cameraMonitoring
      ) {
        cameraVoiceAutoRunningRef.current = false;
        return;
      }
      if (cameraVoiceAutoTimerRef.current) clearTimeout(cameraVoiceAutoTimerRef.current);
      cameraVoiceAutoTimerRef.current = window.setTimeout(() => {
        void tick();
      }, delay);
    };

    const tick = async () => {
      if (
        !cameraVoiceAutoRunningRef.current
        || generation !== cameraVoiceGenerationRef.current
        || !cameraOpen
        || !cameraMonitoring
      ) {
        cameraVoiceAutoRunningRef.current = false;
        return;
      }
      if (recordingRef.current || isTypingRef.current || assistantSpeakingRef.current) {
        scheduleNext(500);
        return;
      }
      const outcome = await cameraVoiceInputRef.current?.(true, {
        allowServerFallback: true,
        autoMode: true,
        cameraGeneration: generation,
      }) ?? "fatal";
      if (!cameraVoiceAutoRunningRef.current || !cameraOpen || !cameraMonitoring) {
        cameraVoiceAutoRunningRef.current = false;
        return;
      }
      if (outcome === "fatal") {
        cameraVoiceAutoRunningRef.current = false;
        return;
      }
      if (outcome === "retry") {
        cameraVoiceFailureRef.current += 1;
        if (cameraVoiceFailureRef.current >= 4) {
          cameraVoiceAutoRunningRef.current = false;
          setSpeechInputStatus("自动语音已暂停，请点击麦克风重试");
          return;
        }
        scheduleNext(Math.min(5_000, 1_200 * (2 ** (cameraVoiceFailureRef.current - 1))));
        return;
      }
      cameraVoiceFailureRef.current = 0;
      scheduleNext(1_000);
    };

    void tick();
  }, [cameraMonitoring, cameraOpen]);

  useEffect(() => {
    if (cameraOpen && cameraMonitoring) {
      runCameraVoiceAutoLoop();
      return () => stopCameraVoiceAutoLoop();
    }
    stopCameraVoiceAutoLoop();
    return () => stopCameraVoiceAutoLoop();
  }, [cameraMonitoring, cameraOpen, runCameraVoiceAutoLoop, stopCameraVoiceAutoLoop]);

  const handleCameraTextInput = async (text: string) => {
    const next = text.trim();
    if (!next) return;
    if (isTyping || assistantSpeaking) handleInterrupt();
    const localUserMessageId = addMessage("user", next);
    setPetState("thinking");
    resetIdleTimer();
    try {
      const modelCommand = parseModelSwitchCommand(next);
      if (modelCommand) {
        await switchSessionModel(modelCommand);
        return;
      }
      const modeCommand = parseCompanionModeCommand(next);
      if (modeCommand) {
        const activated = await activateCompanionMode(modeCommand);
        addMessage(
          "assistant",
          activated ? modeNotice(modeCommand) : "（私密会话或模型尚未就绪。）",
        );
        setPetState(activated ? "idle" : "failed");
        return;
      }
      if (!(await ensureCompanionModel())) {
        addMessage("assistant", "（私密会话或模型尚未就绪，本轮未发送。）");
        setPetState("idle");
        return;
      }
      hermes.sendText(companionPrompt(next), localUserMessageId);
    } catch (error) {
      addMessage("assistant", `（Hermes 连接失败：${String(error)}）`);
      setPetState("failed");
    }
  };

  const handleCameraCapture = async (imageDataUrl: string, context: CameraCaptureContext) => {
    const semanticContext = context.semanticEvent
      ? `设备端视觉在 ${new Date(context.semanticEvent.observedAt).toLocaleTimeString()} 检测到事件：${context.semanticEvent.label}。`
      : "";
    const prompt = context.mode === "monitor"
      ? `${DEFAULT_CHARACTER_COPY.cameraPrompt}\n${semanticContext}这是用户明确开启的视频互动所提交的第 ${context.sequence} 个节流关键帧。请结合设备端事件判断是否值得自然回应；没有需要说明的变化时简短回答即可。`
      : DEFAULT_CHARACTER_COPY.cameraPrompt;
    const localUserMessageId = addMessage(
      "user",
      context.mode === "monitor"
        ? `📷 视频互动 #${context.sequence}${context.semanticEvent ? ` · ${context.semanticEvent.label}` : ""}`
        : `📷 ${characterCopy.cameraAction}当前画面`,
    );
    if (context.mode === "single") setPetState("thinking");
    resetIdleTimer();
    try {
      if (!(await ensureCompanionModel())) {
        throw new Error("私密会话或模型尚未就绪，本帧未发送");
      }
      const completion = hermes.sendVision(
        companionPrompt(prompt),
        imageDataUrl,
        context.signal,
        localUserMessageId,
      );
      await completion;
    } catch (error) {
      addMessage("assistant", `（视觉观察失败：${String(error)}）`);
      setPetState("failed");
      throw error;
    }
  };

  const handleAttachment = async (file: File) => {
    if (file.size > 6 * 1024 * 1024) {
      setStartMessage("文件过大，请选择不超过 6 MB 的文件。");
      return;
    }
    if (isTyping || assistantSpeaking) handleInterrupt();
    const dataUrl = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result ?? ""));
      reader.onerror = () => reject(reader.error ?? new Error("读取文件失败"));
      reader.readAsDataURL(file);
    });
    const instruction = inputText.trim() || (file.type.startsWith("image/")
      ? "请观察并说明这张图片中的重要内容。"
      : "请阅读并总结这个文件，指出重要信息和可执行事项。");
    setInputText("");
    const localUserMessageId = addMessage(
      "user",
      `📎 ${file.name}${inputText.trim() ? ` · ${inputText.trim()}` : ""}`,
    );
    setPetState("thinking");
    setStartMessage(`正在上传 ${file.name}…`);
    try {
      if (!(await ensureCompanionModel())) {
        throw new Error("私密会话或模型尚未就绪，本文件未发送");
      }
      const prompt = companionPrompt(instruction);
      if (file.type.startsWith("image/")) {
        await hermes.sendVision(prompt, dataUrl, undefined, localUserMessageId);
      } else {
        await hermes.sendFile(prompt, dataUrl, file.name, localUserMessageId);
      }
      setStartMessage(null);
    } catch (error) {
      setStartMessage(`附件发送失败：${String(error)}`);
      setPetState("failed");
    }
  };

  const handleLocalVisionEvent = useCallback((event: LocalVisionEvent) => {
    if (isTyping || recording) return;
    if (localVisionReactionTimerRef.current) clearTimeout(localVisionReactionTimerRef.current);
    const nextState = event.type === "speaking"
      ? "listening"
      : event.type === "smile"
        ? "speaking"
        : event.type === "face-left"
          ? "idle"
          : "review";
    setPetState(nextState);
    if (nextState === "idle") return;
    localVisionReactionTimerRef.current = setTimeout(() => {
      if (!useChatStore.getState().isTyping) setPetState("idle");
    }, 1_200);
  }, [isTyping, recording, setPetState]);

  useEffect(() => () => {
    if (localVisionReactionTimerRef.current) clearTimeout(localVisionReactionTimerRef.current);
  }, []);

  const handlePair = async () => {
    const code = pairingCode.trim();
    if (!code || pairing) return;
    setPairing(true);
    setPairingError("");
    try {
      await hermes.pair(code);
      setPairingCode("");
    } catch (error) {
      setPairingError(String(error));
    } finally {
      setPairing(false);
    }
  };

  const handleReturnToCanonical = async () => {
    const switched = await runSessionAction("回到共享主对话", async () => {
      await hermes.openCanonicalSession();
      updateAi({ companionMode: "general" });
      companionDirectivePendingRef.current = false;
      await refreshActiveModel();
    });
    if (switched) {
      addMessage("assistant", "已回到共享主对话；私密对话仍保留，可稍后继续或单独删除。");
    }
  };

  const handleSelectPrivateConversation = async (conversationId: string) => {
    const conversation = independentConversations.find((item) => item.id === conversationId);
    if (!conversation) {
      setSessionSwitchStatus("打开独立对话失败：所选会话不在当前设备列表中");
      return;
    }
    let selectedModel = conversation.model;
    const switched = await runSessionAction(`继续“${conversation.title}”`, async () => {
      selectedModel = await openIndependentConversation(conversation, false);
    });
    if (switched) {
      setSessionSwitchStatus(`当前：${selectedModel}`);
      addMessage("assistant", "已继续设备私密会话。它按设备隔离，不接入 Hermes 记忆或工具。");
    }
  };

  const handleDeleteMessage = async (message: (typeof messages)[number]) => {
    if (hermes.sessionScope !== "private") {
      removeMessage(message.id);
      return;
    }
    if (!message.serverPersisted) {
      discardMessage(message.id);
      return;
    }
    if (!hermes.activeSessionId) {
      setStartMessage("私密会话尚未就绪，消息没有删除。");
      return;
    }
    try {
      await hermes.deleteIndependentMessage(hermes.activeSessionId, message.id);
      discardMessage(message.id);
      setStartMessage("私密消息已从服务器永久删除。");
    } catch (error) {
      setStartMessage(`删除私密消息失败，原消息仍保留：${String(error)}`);
    }
  };

  const handleNewPrivateConversation = async () => {
    let created: IndependentConversation | undefined;
    let selectedModel = "";
    const switched = await runSessionAction("新建私密对话", async () => {
      created = await hermes.createIndependentConversation("新私密会话");
      setIndependentConversations((current) => [created!, ...current]);
      selectedModel = await openIndependentConversation(created, true);
    });
    if (switched) {
      setSessionSwitchStatus(`当前：${selectedModel}`);
      addMessage("assistant", "新的设备私密会话已建立。它按设备隔离，不接入 Hermes 记忆或工具。");
    }
  };

  const handleRenamePrivateConversation = async (conversationId: string) => {
    const conversation = independentConversations.find((item) => item.id === conversationId);
    if (!conversation) return;
    const title = window.prompt("输入新的会话标题", conversation.title)?.trim();
    if (!title || title === conversation.title) return;
    await runSessionMutation(`重命名“${conversation.title}”`, async () => {
      const renamed = await hermes.renameIndependentConversation(conversationId, title);
      setIndependentConversations((current) => current.map((item) => (
        item.id === conversationId ? renamed : item
      )));
    });
  };

  const handleDeletePrivateConversation = async (conversationId: string) => {
    const conversation = independentConversations.find((item) => item.id === conversationId);
    if (!conversation) return;
    const deletingActive = hermes.sessionScope === "private"
      && hermes.activeSessionId === conversationId;
    const deleted = await runSessionMutation(`删除“${conversation.title}”`, async () => {
      if (deletingActive) await handleInterrupt();
      await hermes.deleteIndependentConversation(conversationId);
      setIndependentConversations((current) => current.filter((item) => item.id !== conversationId));
      if (settings.ai.privateConversationId === conversationId) {
        updateAi({ privateConversationId: "" });
      }
      if (deletingActive) {
        await hermes.openCanonicalSession();
        updateAi({ companionMode: "general" });
        companionDirectivePendingRef.current = false;
        await refreshActiveModel();
      }
    });
    if (deleted) {
      addMessage(
        "assistant",
        deletingActive
          ? "设备私密会话已从服务器删除，现已回到共享主对话。"
          : "设备私密会话已从服务器删除。",
      );
    }
  };

  const handleExportPrivateConversation = async (conversationId: string) => {
    const conversation = independentConversations.find((item) => item.id === conversationId);
    if (!conversation) return;
    await runSessionMutation(`导出“${conversation.title}”`, async () => {
      const archive = await hermes.exportIndependentConversation(conversationId);
      if (!Number.isInteger(archive.version) || typeof archive.package !== "string") {
        throw new Error("服务器未返回有效的加密私密会话包");
      }
      const encryptedArchive: IndependentConversationArchive = {
        version: archive.version,
        package: archive.package,
      };
      const blob = new Blob([JSON.stringify(encryptedArchive)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `${conversation.title}.paimon-private.json`;
      link.click();
      URL.revokeObjectURL(url);
    });
  };

  const handleImportPrivateConversation = async (file: File) => {
    await runSessionMutation("导入加密私密会话", async () => {
      const text = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result ?? ""));
        reader.onerror = () => reject(reader.error ?? new Error("读取导入文件失败"));
        reader.readAsText(file);
      });
      const candidate = JSON.parse(text) as Partial<IndependentConversationArchive>;
      if (!Number.isInteger(candidate.version) || typeof candidate.package !== "string") {
        throw new Error("导入文件不是有效的加密私密会话包");
      }
      const imported = await hermes.importIndependentConversation({
        version: candidate.version!,
        package: candidate.package,
      });
      setIndependentConversations((current) => [imported, ...current]);
      updateAi({ privateConversationId: imported.id });
    });
  };

  const openChat = () => {
    setChatOpen(true);
    resetIdleTimer();
  };

  const latestAssistantMessages = messages.filter((m) => m.role === "assistant").slice(-2);
  const cameraMessages = messages.filter((message) => message.timestamp >= cameraSessionStartedAt);
  const latestCameraUserText = [...cameraMessages]
    .reverse()
    .find((message) => message.role === "user" && !message.text.startsWith("📷"))?.text ?? "";
  const latestCameraAssistantText = [...cameraMessages]
    .reverse()
    .find((message) => message.role === "assistant")?.text ?? "";
  const activeConnectionState = hermes.connectionState === "pairing_required"
    ? "disconnected"
    : hermes.connectionState;
  const connectionLabel = activeConnectionState === "connected"
    ? "Hermes 已连接"
    : activeConnectionState === "connecting"
      ? "正在连接"
      : "等待连接";
  const activeModelLabel = modelOptions.find((option) => option.value === activeModel)?.label
    ?? activeModel
    ?? "服务器默认模型";

  const handleResizePointerDown = (e: React.PointerEvent) => {
    e.stopPropagation();
    e.preventDefault();
    if (!isTauriRuntime()) return;
    getCurrentWindow().startResizeDragging("SouthEast").catch(() => {});
  };

  return (
    <div className="app-container">
      <Suspense fallback={null}>
        <PhaserWrapper
          onClick={openChat}
          clickThrough={settings.pet.clickThrough && !chatOpen && !showSettings && !cameraOpen}
          appearanceError={appearanceError}
        />
      </Suspense>

      {/* Speech bubbles - always visible above pet */}
      {latestAssistantMessages.length > 0 && !chatOpen && (
        <div className="speech-bubbles">
          {latestAssistantMessages.map((message) => (
            <div key={message.id} className="speech-bubble">
              <MarkdownMessage text={message.text} compact />
            </div>
          ))}
        </div>
      )}

      {/* Full chat panel - only when chat is open */}
      {chatOpen && (
        <div className="chat-panel">
          <div className="chat-header">
            <div className="paimon-brand">
              <span className="paimon-brand-star" aria-hidden="true">✦</span>
              <span className="paimon-brand-copy">
                <span className="chat-title">{characterCopy.title}</span>
                <span className="chat-subtitle">{characterCopy.subtitle}</span>
              </span>
            </div>
            <span className={`connection-pill ${activeConnectionState}`}>
              <span className="connection-dot" />
              {connectionLabel}
            </span>
            <span className={`session-scope-pill ${hermes.sessionScope}`}>
              {hermes.sessionScope === "private" ? "私密对话" : "共享主对话"}
            </span>
            <div className="chat-header-buttons">
              <button
                type="button"
                className={`icon-btn session-manager-trigger ${hermes.sessionScope}`}
                onClick={openSessionManager}
                disabled={sessionSwitching}
                title="打开会话管理"
                aria-label="管理会话"
              >
                <span aria-hidden="true">◉</span>
                会话
              </button>
              <button
                className="icon-btn icon-btn-round"
                onClick={() => {
                  restoreSharedHistory();
                  hermes.reloadSession();
                }}
                title="重新载入 Hermes 共享历史"
                aria-label="重新载入 Hermes 共享历史"
              >
                ↻
              </button>
              <button
                className="icon-btn icon-btn-round"
                onClick={() => {
                  if (window.confirm("只清空这台设备上的聊天显示？Hermes 共享记忆和其他设备记录不会被删除。")) {
                    clearMessages();
                  }
                }}
                title="清空本机聊天显示"
                aria-label="清空本机聊天显示"
              >
                ⌫
              </button>
              <button className="icon-btn icon-btn-round" onClick={() => setShowSettings(true)} title="设置" aria-label="设置">
                ⚙
              </button>
              <button
                className="icon-btn icon-btn-round"
                onClick={() => {
                  setSessionManagerOpen(false);
                  setChatOpen(false);
                }}
                title="收起"
                aria-label="收起"
              >
                ⌄
              </button>
            </div>
          </div>

          <SessionManager
            open={sessionManagerOpen}
            currentScope={hermes.sessionScope}
            activeSessionId={hermes.activeSessionId}
            selectedConversationId={settings.ai.privateConversationId}
            canonicalModelLabel={activeModelLabel}
            conversations={independentConversations}
            loading={independentConversationsLoading}
            switching={sessionSwitching}
            status={sessionSwitchStatus}
            onClose={() => setSessionManagerOpen(false)}
            onReturnCanonical={() => { void handleReturnToCanonical(); }}
            onCreate={() => { void handleNewPrivateConversation(); }}
            onSelect={(conversationId) => { void handleSelectPrivateConversation(conversationId); }}
            onRename={(conversationId) => { void handleRenamePrivateConversation(conversationId); }}
            onDelete={(conversationId) => { void handleDeletePrivateConversation(conversationId); }}
            onExport={(conversationId) => { void handleExportPrivateConversation(conversationId); }}
            onImport={(file) => { void handleImportPrivateConversation(file); }}
          />

          <div className="chat-messages">
            {messages.map((message) => (
              <div key={message.id} className={"message-row message-row-" + message.role}>
                {message.role === "assistant" && (
                  <span className="message-avatar" aria-hidden="true">✦</span>
                )}
                <div className={"chat-message chat-message-" + message.role}>
                  {message.role === "assistant"
                    ? <MarkdownMessage text={message.text} />
                    : <span className="plain-message">{message.text}</span>}
                </div>
                <button
                  type="button"
                  className="message-delete"
                  onClick={() => { void handleDeleteMessage(message); }}
                  title={hermes.sessionScope === "private" && message.serverPersisted
                    ? "从服务器永久删除"
                    : "从本机显示中删除"}
                  aria-label={hermes.sessionScope === "private" && message.serverPersisted
                    ? "从服务器永久删除这条消息"
                    : "从本机显示中删除这条消息"}
                >
                  ×
                </button>
              </div>
            ))}
            {isTyping && (
              <div className="message-row message-row-assistant">
                <span className="message-avatar" aria-hidden="true">✦</span>
                <div className="chat-message chat-message-assistant typing">
                  <span>{settings.ai.chatPersona === "big-fish" ? "大肥鱼正在想" : characterCopy.thinkingLabel}</span><span className="typing-dots">•••</span>
                </div>
              </div>
            )}
            <div ref={chatEndRef} />
          </div>

          {hermes.connectionState === "pairing_required" && (
            <div className="pairing-panel">
              <div>首次使用，请输入设备配对码</div>
              <div className="pairing-row">
                <input
                  value={pairingCode}
                  onChange={(event) => setPairingCode(event.currentTarget.value)}
                  onKeyDown={(event) => { if (event.key === "Enter") void handlePair(); }}
                  placeholder="配对码"
                  autoComplete="one-time-code"
                />
                <button onClick={() => void handlePair()} disabled={pairing}>
                  {pairing ? "连接中" : "连接"}
                </button>
              </div>
              {pairingError && <div className="pairing-error">{pairingError}</div>}
            </div>
          )}
          {hermes.statusText && (
            <div className="chat-info">{hermes.statusText}</div>
          )}
          {modelStatus && (
            <div className="chat-info" role="status">模型：{modelStatus}</div>
          )}
          {sessionSwitchStatus && (
            <div className="chat-info" role="status">会话：{sessionSwitchStatus}</div>
          )}
          {startMessage && (
            <div className="chat-info">{startMessage}</div>
          )}
          {speechInputStatus && (
            <div className="chat-info" role="status">{speechInputStatus}</div>
          )}

          <div className="chat-input-bar">
            <div className="conversation-style">
              <label>
                陪聊方式
                <select
                  value={settings.ai.conversationStyle}
                  onChange={(event) => {
                    companionDirectivePendingRef.current = true;
                    updateAi({ conversationStyle: event.currentTarget.value as AiSettings["conversationStyle"] });
                  }}
                >
                  {Object.entries(CONVERSATION_STYLES).map(([value, label]) => (
                    <option key={value} value={value}>{label}</option>
                  ))}
                </select>
              </label>
              <label>
                聊天人格
                <select
                  value={settings.ai.chatPersona}
                  onChange={(event) => updateAi({ chatPersona: event.currentTarget.value === "big-fish" ? "big-fish" : "follow-character" })}
                >
                  <option value="follow-character">跟随当前角色 · {characterCopy.characterName}</option>
                  <option value="big-fish">大肥鱼</option>
                </select>
              </label>
              <AdventureJournal
                speaker={settings.ai.chatPersona === "big-fish" ? "大肥鱼" : characterCopy.characterName}
                onDraft={(text) => setInputText((current) => current.trim() ? `${current}\n${text}` : text)}
              />
              {settings.ai.chatPersona === "big-fish" && <small>外观、动作和音色沿用当前角色。</small>}
            </div>
            <input
              ref={attachmentInputRef}
              type="file"
              className="attachment-input"
              accept="image/*,.pdf,.txt,.md,.csv,.json,.doc,.docx,.xls,.xlsx,.ppt,.pptx"
              onChange={(event) => {
                const file = event.currentTarget.files?.[0];
                event.currentTarget.value = "";
                if (file) void handleAttachment(file);
              }}
            />
            <textarea
              value={inputText}
              onChange={(e) => { setInputText(e.currentTarget.value); resetIdleTimer(); }}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void handleSendText();
                }
              }}
              placeholder={
                hermes.connectionState !== "connected"
                  ? "请先连接 Hermes..."
                  : sessionSwitching
                    ? "正在切换会话，请稍候..."
                    : modelSwitching
                      ? "正在切换模型，请稍候..."
                   : characterCopy.inputPlaceholder
              }
              disabled={hermes.connectionState !== "connected" || modelSwitching || sessionSwitching}
              rows={1}
              autoFocus
            />
            <button
              className="send-btn"
              onClick={handleSendText}
              disabled={!inputText.trim() || hermes.connectionState !== "connected" || modelSwitching || sessionSwitching}
              title="发送"
            >
              发送 ✦
            </button>
            <button
              type="button"
              className="attachment-btn"
              onClick={() => attachmentInputRef.current?.click()}
              disabled={hermes.connectionState !== "connected" || isTyping || modelSwitching || sessionSwitching}
              title="发送图片或文档"
              aria-label="发送图片或文档"
            >
              📎
            </button>
            <button
              onClick={() => void handleHermesVoiceInput(false, { allowServerFallback: true })}
              className={`voice-btn ${recording ? "recording" : ""}`}
              disabled={hermes.connectionState !== "connected" || modelSwitching || sessionSwitching}
              title={recording ? "停止录音" : "语音输入"}
            >
              {recording ? (speechInputStatus.includes("录音") ? "停止录音" : "识别中…") : "语音"}
            </button>
            <button
              className="camera-btn"
              onClick={() => {
                setCameraSessionStartedAt(Date.now());
                setCameraOpen(true);
              }}
              disabled={hermes.connectionState !== "connected" || modelSwitching || sessionSwitching}
              title={`${characterCopy.cameraAction}摄像头`}
            >
              看一眼
            </button>
            <button className="interrupt-btn" onClick={handleInterrupt} title="打断">停止</button>
          </div>
        </div>
      )}

      {/* Resize handle - bottom-right corner, only when chat is open */}
      {chatOpen && (
        <div className="resize-handle" onPointerDown={handleResizePointerDown} />
      )}

      {/* Settings overlay */}
      {showSettings && (
        <div className="settings-overlay" onClick={(e) => { if (e.target === e.currentTarget) setShowSettings(false); }}>
          <SettingsPanel
            characterCopy={characterCopy}
            onClose={() => setShowSettings(false)}
            modelOptions={modelOptions}
            activeModel={activeModel}
            modelStatus={modelStatus}
            onModelChange={(value) => { void switchSessionModel(value); }}
            onCompanionModeChange={(value) => { void activateCompanionMode(value); }}
            gatewayContextKey={hermes.gatewayContextKey}
            listDevices={hermes.listDevices}
            revokeDevice={hermes.revokeDevice}
            rotatePairingCode={hermes.rotatePairingCode}
          />
        </div>
      )}

      {cameraOpen && (
        <CameraPanel
          characterCopy={characterCopy}
          onClose={() => {
            stopActiveSpeechCapture();
            setCameraMonitoring(false);
            setCameraOpen(false);
          }}
          onCapture={handleCameraCapture}
          onLocalEvent={handleLocalVisionEvent}
          onMonitoringChange={(monitoring) => {
            setCameraMonitoring(monitoring);
            if (!monitoring) stopCameraVoiceAutoLoop();
          }}
          onVoiceInput={() => {
            void handleHermesVoiceInput(true, {
              allowServerFallback: true,
              autoMode: true,
              cameraGeneration: cameraVoiceGenerationRef.current,
            });
          }}
          onTextInput={handleCameraTextInput}
          recording={recording}
          speechStatus={speechInputStatus}
          userTranscript={latestCameraUserText}
          assistantText={latestCameraAssistantText}
          assistantThinking={isTyping}
          interactionBusy={isTyping || recording || assistantSpeaking}
          keyframeIntervalMs={settings.ai.cameraKeyframeIntervalMs}
          sessionDurationMinutes={settings.ai.cameraSessionDurationMinutes}
          onKeyframeIntervalChange={(cameraKeyframeIntervalMs) => updateAi({ cameraKeyframeIntervalMs })}
          onSessionDurationChange={(cameraSessionDurationMinutes) => updateAi({ cameraSessionDurationMinutes })}
        />
      )}
    </div>
  );
}

export default App;
