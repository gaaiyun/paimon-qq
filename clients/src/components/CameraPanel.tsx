import { useCallback, useEffect, useRef, useState } from "react";
import type { CharacterIdentityCopy } from "../types/characterPack";
import { DEFAULT_CHARACTER_COPY } from "../services/characterPackService";
import { MarkdownMessage } from "./MarkdownMessage";
import {
  createLocalVisionAnalyzer,
  isHermesKeyframeDue,
  LocalVisionTracker,
  type LocalVisionAnalyzer,
  type LocalVisionEvent,
} from "../services/localVision";

interface CameraPanelProps {
  characterCopy?: CharacterIdentityCopy;
  onClose: () => void;
  onCapture: (imageDataUrl: string, context: CameraCaptureContext) => void | Promise<void>;
  onLocalEvent?: (event: LocalVisionEvent) => void;
  onMonitoringChange?: (monitoring: boolean) => void;
  onVoiceInput?: () => void | Promise<void>;
  onTextInput?: (text: string) => void | Promise<void>;
  recording?: boolean;
  speechStatus?: string;
  userTranscript?: string;
  assistantText?: string;
  assistantThinking?: boolean;
  interactionBusy?: boolean;
  keyframeIntervalMs?: 30_000 | 60_000 | 180_000;
  sessionDurationMinutes?: 0 | 15 | 60;
  onKeyframeIntervalChange?: (intervalMs: 30_000 | 60_000 | 180_000) => void;
  onSessionDurationChange?: (durationMinutes: 0 | 15 | 60) => void;
}

export interface CameraCaptureContext {
  mode: "single" | "monitor";
  sequence: number;
  signal?: AbortSignal;
  semanticEvent?: LocalVisionEvent;
}

const LOCAL_SAMPLE_INTERVAL_MS = 200;
const DEFAULT_KEYFRAME_INTERVAL_MS = 60_000;
const FALLBACK_INTERVAL_MS = 30_000;
const KEYFRAME_BUSY_RETRY_MS = 2_000;
const UNLIMITED_IDLE_DOWNSHIFT_MS = 10 * 60_000;
const CHANGE_THRESHOLD = 10;

type MonitorEngine = "idle" | "loading" | "local" | "fallback";

export function CameraPanel({
  characterCopy = DEFAULT_CHARACTER_COPY,
  onClose,
  onCapture,
  onLocalEvent,
  onMonitoringChange,
  onVoiceInput,
  onTextInput,
  recording = false,
  speechStatus = "",
  userTranscript = "",
  assistantText = "",
  assistantThinking = false,
  interactionBusy = false,
  keyframeIntervalMs = DEFAULT_KEYFRAME_INTERVAL_MS,
  sessionDurationMinutes = 60,
  onKeyframeIntervalChange,
  onSessionDurationChange,
}: CameraPanelProps) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const monitorTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const periodicKeyframeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const keyframeIntervalRef = useRef(keyframeIntervalMs);
  const sessionDurationRef = useRef(sessionDurationMinutes);
  const interactionBusyRef = useRef(interactionBusy);
  const monitorDeadlineRef = useRef(0);
  const monitorSequenceRef = useRef(0);
  const localEventCountRef = useRef(0);
  const previousSignatureRef = useRef<Uint8ClampedArray | null>(null);
  const monitoringRef = useRef(false);
  const monitorAbortRef = useRef<AbortController | null>(null);
  const analyzerRef = useRef<LocalVisionAnalyzer | null>(null);
  const trackerRef = useRef(new LocalVisionTracker());
  const hermesCaptureInFlightRef = useRef(false);
  const lastHermesCaptureAtRef = useRef(-Infinity);
  const lastLocalEventAtRef = useRef(Date.now());
  const [facingMode, setFacingMode] = useState<"user" | "environment">("user");
  const [error, setError] = useState("");
  const [capturing, setCapturing] = useState(false);
  const [monitoring, setMonitoring] = useState(false);
  const [monitorEngine, setMonitorEngine] = useState<MonitorEngine>("idle");
  const [monitorSequence, setMonitorSequence] = useState(0);
  const [localEventCount, setLocalEventCount] = useState(0);
  const [localReaction, setLocalReaction] = useState("");
  const [modelWarning, setModelWarning] = useState("");
  const [textDraft, setTextDraft] = useState("");
  const [keyframeWaitStatus, setKeyframeWaitStatus] = useState("");
  const [unlimitedDownshifted, setUnlimitedDownshifted] = useState(false);
  const [selectedKeyframeIntervalMs, setSelectedKeyframeIntervalMs] = useState(keyframeIntervalMs);
  const [selectedSessionDurationMinutes, setSelectedSessionDurationMinutes] = useState(sessionDurationMinutes);

  useEffect(() => {
    keyframeIntervalRef.current = keyframeIntervalMs;
    setSelectedKeyframeIntervalMs(keyframeIntervalMs);
  }, [keyframeIntervalMs]);

  useEffect(() => {
    sessionDurationRef.current = sessionDurationMinutes;
    setSelectedSessionDurationMinutes(sessionDurationMinutes);
  }, [sessionDurationMinutes]);

  useEffect(() => {
    interactionBusyRef.current = interactionBusy;
    if (!interactionBusy) setKeyframeWaitStatus("");
  }, [interactionBusy]);

  const stopMonitoring = useCallback(() => {
    monitoringRef.current = false;
    onMonitoringChange?.(false);
    monitorAbortRef.current?.abort();
    monitorAbortRef.current = null;
    analyzerRef.current?.close();
    analyzerRef.current = null;
    hermesCaptureInFlightRef.current = false;
    setMonitoring(false);
    setMonitorEngine("idle");
    if (monitorTimerRef.current) clearTimeout(monitorTimerRef.current);
    monitorTimerRef.current = null;
    if (periodicKeyframeTimerRef.current) clearTimeout(periodicKeyframeTimerRef.current);
    periodicKeyframeTimerRef.current = null;
    setKeyframeWaitStatus("");
    setUnlimitedDownshifted(false);
  }, [onMonitoringChange]);

  const stopCamera = useCallback(() => {
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
  }, []);

  useEffect(() => {
    let cancelled = false;
    stopCamera();
    setError("");
    if (!navigator.mediaDevices?.getUserMedia) {
      setError("当前设备或浏览器不支持摄像头访问，请使用文字或语音输入。");
      return () => { cancelled = true; };
    }
    navigator.mediaDevices.getUserMedia({
      video: {
        facingMode: { ideal: facingMode },
        width: { ideal: 1280 },
        height: { ideal: 720 },
      },
      audio: false,
    }).then(async (stream) => {
      if (cancelled) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      streamRef.current = stream;
      if (videoRef.current) {
        videoRef.current.srcObject = stream;
        await videoRef.current.play();
      }
    }).catch((reason) => {
      stopCamera();
      setError(`无法打开摄像头：${String(reason)}`);
    });
    return () => {
      cancelled = true;
      stopMonitoring();
      stopCamera();
    };
  }, [facingMode, stopCamera, stopMonitoring]);

  const waitForVideoFrameReady = async (video: HTMLVideoElement): Promise<boolean> => {
    if (video.videoWidth > 0 && video.videoHeight > 0 && video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) {
      return true;
    }
    return new Promise((resolve) => {
      let settled = false;
      const finish = (ready: boolean) => {
        if (settled) return;
        settled = true;
        window.clearTimeout(timeout);
        video.removeEventListener("loadedmetadata", check);
        video.removeEventListener("canplay", check);
        video.removeEventListener("playing", check);
        resolve(ready);
      };
      const check = () => {
        if (video.videoWidth > 0 && video.videoHeight > 0 && video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) {
          finish(true);
        }
      };
      const timeout = window.setTimeout(() => finish(false), 5_000);
      video.addEventListener("loadedmetadata", check);
      video.addEventListener("canplay", check);
      video.addEventListener("playing", check);
      check();
    });
  };

  const readFrame = async () => {
    const video = videoRef.current;
    if (!video || !(await waitForVideoFrameReady(video))) {
      throw new Error("摄像头画面尚未就绪，请稍后再试");
    }
    const scale = Math.min(1, 768 / video.videoWidth);
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
    canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
    const context = canvas.getContext("2d");
    if (!context) throw new Error("无法创建图像画布");
    context.drawImage(video, 0, 0, canvas.width, canvas.height);

    const sample = document.createElement("canvas");
    sample.width = 24;
    sample.height = 18;
    const sampleContext = sample.getContext("2d", { willReadFrequently: true });
    if (!sampleContext) throw new Error("无法分析摄像头画面");
    sampleContext.drawImage(video, 0, 0, sample.width, sample.height);
    const rgba = sampleContext.getImageData(0, 0, sample.width, sample.height).data;
    const signature = new Uint8ClampedArray(sample.width * sample.height);
    for (let source = 0, target = 0; source < rgba.length; source += 4, target += 1) {
      signature[target] = Math.round(rgba[source] * 0.299 + rgba[source + 1] * 0.587 + rgba[source + 2] * 0.114);
    }
    return { imageDataUrl: canvas.toDataURL("image/jpeg", 0.72), signature };
  };

  const frameChanged = (next: Uint8ClampedArray) => {
    const previous = previousSignatureRef.current;
    previousSignatureRef.current = next;
    if (!previous || previous.length !== next.length) return true;
    let difference = 0;
    for (let index = 0; index < next.length; index += 1) {
      difference += Math.abs(next[index] - previous[index]);
    }
    return difference / next.length >= CHANGE_THRESHOLD;
  };

  const captureOnce = async () => {
    if (capturing) return;
    setCapturing(true);
    try {
      const frame = await readFrame();
      await onCapture(frame.imageDataUrl, { mode: "single", sequence: 1 });
      stopCamera();
      onClose();
    } catch (reason) {
      setError(String(reason));
    } finally {
      setCapturing(false);
    }
  };

  const submitHermesKeyframe = useCallback(async (semanticEvent?: LocalVisionEvent) => {
    if (!monitoringRef.current) return false;
    if (hermesCaptureInFlightRef.current || interactionBusyRef.current) {
      setKeyframeWaitStatus(
        interactionBusyRef.current
          ? "等待当前对话与语音播放完成，不会打断"
          : "上一张画面仍在处理，下一张会自动补发",
      );
      return false;
    }
    let frame: Awaited<ReturnType<typeof readFrame>>;
    try {
      frame = await readFrame();
    } catch (reason) {
      setModelWarning(String(reason));
      return false;
    }
    hermesCaptureInFlightRef.current = true;
    setKeyframeWaitStatus("");
    lastHermesCaptureAtRef.current = Date.now();
    monitorSequenceRef.current += 1;
    setMonitorSequence(monitorSequenceRef.current);
    setCapturing(true);
    try {
      await onCapture(frame.imageDataUrl, {
        mode: "monitor",
        sequence: monitorSequenceRef.current,
        signal: monitorAbortRef.current?.signal,
        semanticEvent,
      });
    } catch (reason) {
      if (!(reason instanceof DOMException && reason.name === "AbortError")) {
        setModelWarning(`Hermes 关键帧暂未处理：${String(reason)}`);
      }
    } finally {
      hermesCaptureInFlightRef.current = false;
      setCapturing(false);
    }
    return true;
  }, [onCapture]);

  const effectiveKeyframeInterval = useCallback(() => {
    const shouldDownshift = sessionDurationRef.current === 0
      && Date.now() - lastLocalEventAtRef.current >= UNLIMITED_IDLE_DOWNSHIFT_MS;
    setUnlimitedDownshifted(shouldDownshift);
    return shouldDownshift
      ? Math.max(keyframeIntervalRef.current, 180_000)
      : keyframeIntervalRef.current;
  }, []);

  const armPeriodicKeyframes = useCallback((delayMs?: number) => {
    if (periodicKeyframeTimerRef.current) clearTimeout(periodicKeyframeTimerRef.current);
    if (!monitoringRef.current) return;
    periodicKeyframeTimerRef.current = setTimeout(async () => {
      const submitted = await submitHermesKeyframe();
      armPeriodicKeyframes(submitted ? effectiveKeyframeInterval() : KEYFRAME_BUSY_RETRY_MS);
    }, delayMs ?? effectiveKeyframeInterval());
  }, [effectiveKeyframeInterval, submitHermesKeyframe]);

  const startHermesKeyframes = useCallback(() => {
    void (async () => {
      const submitted = await submitHermesKeyframe();
      armPeriodicKeyframes(submitted ? effectiveKeyframeInterval() : KEYFRAME_BUSY_RETRY_MS);
    })();
  }, [armPeriodicKeyframes, effectiveKeyframeInterval, submitHermesKeyframe]);

  const changeKeyframeInterval = (intervalMs: 30_000 | 60_000 | 180_000) => {
    keyframeIntervalRef.current = intervalMs;
    setSelectedKeyframeIntervalMs(intervalMs);
    onKeyframeIntervalChange?.(intervalMs);
    if (monitoringRef.current) armPeriodicKeyframes(intervalMs);
  };

  const changeSessionDuration = (durationMinutes: 0 | 15 | 60) => {
    sessionDurationRef.current = durationMinutes;
    setSelectedSessionDurationMinutes(durationMinutes);
    onSessionDurationChange?.(durationMinutes);
    if (monitoringRef.current) {
      monitorDeadlineRef.current = durationMinutes === 0
        ? Infinity
        : Date.now() + durationMinutes * 60_000;
    }
  };

  const monitorExpired = () => Date.now() >= monitorDeadlineRef.current;

  const scheduleTick = useCallback((callback: () => void, delay: number) => {
    if (monitoringRef.current) monitorTimerRef.current = setTimeout(callback, delay);
  }, []);

  const runFallbackTick = useCallback(async () => {
    if (!monitoringRef.current) return;
    if (monitorExpired()) {
      stopMonitoring();
      return;
    }
    try {
      const frame = await readFrame();
      if (
        frame
        && frameChanged(frame.signature)
        && isHermesKeyframeDue(lastHermesCaptureAtRef.current, Date.now(), keyframeIntervalRef.current)
      ) {
        void (async () => {
          const submitted = await submitHermesKeyframe();
          if (submitted) armPeriodicKeyframes();
        })();
      }
    } catch (reason) {
      setModelWarning(String(reason));
    }
    scheduleTick(runFallbackTick, FALLBACK_INTERVAL_MS);
  }, [armPeriodicKeyframes, scheduleTick, stopMonitoring, submitHermesKeyframe]);

  const runLocalTick = useCallback(() => {
    if (!monitoringRef.current) return;
    if (monitorExpired()) {
      stopMonitoring();
      return;
    }
    try {
      const video = videoRef.current;
      const analyzer = analyzerRef.current;
      if (
        video
        && analyzer
        && video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA
        && video.videoWidth > 0
        && video.videoHeight > 0
      ) {
        const observation = analyzer.analyze(video, performance.now());
        const event = trackerRef.current.update(observation);
        if (event) {
          lastLocalEventAtRef.current = event.observedAt;
          localEventCountRef.current += 1;
          setLocalEventCount(localEventCountRef.current);
          setLocalReaction(event.label);
          onLocalEvent?.(event);
          if (
            event.hermesRelevant
            && isHermesKeyframeDue(
              lastHermesCaptureAtRef.current,
              event.observedAt,
              keyframeIntervalRef.current,
            )
          ) {
            void (async () => {
              const submitted = await submitHermesKeyframe(event);
              if (submitted) armPeriodicKeyframes();
            })();
          }
        }
      }
    } catch (reason) {
      analyzerRef.current?.close();
      analyzerRef.current = null;
      setMonitorEngine("fallback");
      setModelWarning(`本地表情识别已降级为画面变化检测：${String(reason)}`);
      scheduleTick(runFallbackTick, 0);
      return;
    }
    scheduleTick(runLocalTick, LOCAL_SAMPLE_INTERVAL_MS);
  }, [armPeriodicKeyframes, onLocalEvent, runFallbackTick, scheduleTick, stopMonitoring, submitHermesKeyframe]);

  const startMonitoring = async () => {
    if (monitoringRef.current) return;
    setError("");
    setModelWarning("");
    setLocalReaction("正在准备本地视觉…");
    previousSignatureRef.current = null;
    monitorSequenceRef.current = 0;
    localEventCountRef.current = 0;
    lastHermesCaptureAtRef.current = -Infinity;
    trackerRef.current = new LocalVisionTracker();
    setMonitorSequence(0);
    setLocalEventCount(0);
    monitorDeadlineRef.current = sessionDurationRef.current === 0
      ? Infinity
      : Date.now() + sessionDurationRef.current * 60_000;
    lastLocalEventAtRef.current = Date.now();
    monitorAbortRef.current = new AbortController();
    monitoringRef.current = true;
    setMonitoring(true);
    onMonitoringChange?.(true);
    setMonitorEngine("loading");
    setKeyframeWaitStatus("");
    setUnlimitedDownshifted(false);
    try {
      const analyzer = await createLocalVisionAnalyzer();
      if (!monitoringRef.current) {
        analyzer.close();
        return;
      }
      analyzerRef.current = analyzer;
      setMonitorEngine("local");
      setLocalReaction("本地感知已就绪");
      startHermesKeyframes();
      runLocalTick();
    } catch (reason) {
      if (!monitoringRef.current) return;
      setMonitorEngine("fallback");
      setLocalReaction("画面变化检测已就绪");
      setModelWarning(`本地表情模型不可用，已自动降级：${String(reason)}`);
      startHermesKeyframes();
      runFallbackTick();
    }
  };

  const submitText = async () => {
    const text = textDraft.trim();
    if (!text || !onTextInput) return;
    setTextDraft("");
    await onTextInput(text);
  };

  const monitorDescription = monitorEngine === "local"
    ? `本地事件 ${localEventCount} · Hermes 关键帧 ${monitorSequence}`
    : monitorEngine === "loading"
      ? "正在加载设备端视觉模型"
      : `画面变化模式 · Hermes 关键帧 ${monitorSequence}`;

  return (
    <div className="camera-overlay" role="dialog" aria-modal="true" aria-label={`${characterCopy.characterName}视觉观察`}>
      <div className="camera-card">
        <div className="camera-header">
          <div>
            <strong>{characterCopy.cameraAction}</strong>
            <span>实时反应在设备本地完成；仅将节流后的语义关键帧交给 Hermes</span>
          </div>
          <button onClick={() => { stopMonitoring(); onClose(); }} aria-label="关闭摄像头">×</button>
        </div>
        <div className="camera-preview">
          <video ref={videoRef} playsInline muted />
          <span className="camera-focus" aria-hidden="true" />
          {monitoring && <span className="camera-live-indicator">本地感知</span>}
          {monitoring && localReaction && <span className="camera-local-reaction">{localReaction}</span>}
        </div>
        {error && <div className="camera-error">{error}</div>}
        {modelWarning && <div className="camera-model-warning">{modelWarning}</div>}
        {monitoring && (
          <div className="camera-monitor-status" role="status">
            {monitorDescription} · 启动即发送，之后每 {selectedKeyframeIntervalMs / 1_000} 秒更新
            {selectedSessionDurationMinutes === 0 ? " · 不限时" : ` · 最长 ${selectedSessionDurationMinutes} 分钟`}
            {unlimitedDownshifted && " · 长时间无事件，已降频至 3 分钟"}
            {keyframeWaitStatus && <small>{keyframeWaitStatus}</small>}
          </div>
        )}
        <div className="camera-keyframe-setting" aria-label="关键帧发送频率">
          <span>画面更新</span>
          {[
            [30_000, "短时 30 秒"],
            [60_000, "均衡 60 秒"],
            [180_000, "长期 3 分钟"],
          ].map(([interval, label]) => (
            <button
              key={interval}
              type="button"
              className={selectedKeyframeIntervalMs === interval ? "active" : ""}
              onClick={() => changeKeyframeInterval(interval as 30_000 | 60_000 | 180_000)}
            >
              {label}
            </button>
          ))}
        </div>
        <div className="camera-session-setting" aria-label="视频互动时长">
          <span>互动时长</span>
          {[
            [15, "15 分钟"],
            [60, "60 分钟"],
            [0, "不限"],
          ].map(([duration, label]) => (
            <button
              key={duration}
              type="button"
              className={selectedSessionDurationMinutes === duration ? "active" : ""}
              onClick={() => changeSessionDuration(duration as 0 | 15 | 60)}
            >
              {label}
            </button>
          ))}
        </div>
        <section className="camera-conversation" aria-label="视频互动文字记录">
            <div className="camera-turn camera-turn-user">
              <span>你</span>
              <p>{userTranscript || "点击麦克风说话，或在下方输入文字。"}</p>
            </div>
            <div className="camera-turn camera-turn-assistant">
              <span>{characterCopy.characterName}</span>
              {assistantText
                ? <MarkdownMessage text={assistantText} compact />
                : <p>{assistantThinking ? characterCopy.thinkingLabel : "正在观察画面，等你开口。"}</p>}
              {assistantThinking && <small>{characterCopy.thinkingLabel}…</small>}
            </div>
            {speechStatus && <div className="camera-speech-status" role="status">{speechStatus}</div>}
            <div className="camera-talk-controls">
              <button
                type="button"
                className={`camera-voice ${recording ? "recording" : ""}`}
                onClick={() => void onVoiceInput?.()}
                disabled={!onVoiceInput}
                title={interactionBusy && !recording
                  ? "点击会打断当前回复并开始录音"
                  : recording
                    ? "停止录音并开始识别"
                    : "语音输入"}
              >
                {recording ? (speechStatus.includes("录音") ? "停止录音" : "识别中") : "语音输入"}
              </button>
              <input
                value={textDraft}
                onChange={(event) => setTextDraft(event.currentTarget.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    void submitText();
                  }
                }}
                placeholder={`输入文字告诉${characterCopy.characterName}`}
                aria-label="视频互动文字输入"
              />
              <button
                type="button"
                className="camera-send"
                onClick={() => void submitText()}
                disabled={!textDraft.trim() || !onTextInput}
              >
                发送
              </button>
            </div>
        </section>
        <div className="camera-actions">
          <button
            className="camera-switch"
            onClick={() => setFacingMode((mode) => mode === "user" ? "environment" : "user")}
            disabled={monitoring}
          >
            切换镜头
          </button>
          <button className="camera-capture" onClick={() => void captureOnce()} disabled={capturing || monitoring || !!error}>
            {capturing ? `正在交给${characterCopy.characterName}…` : `拍照并询问${characterCopy.characterName}`}
          </button>
          <button
            className={`camera-monitor ${monitoring ? "active" : ""}`}
            onClick={monitoring ? stopMonitoring : () => void startMonitoring()}
            disabled={!!error}
          >
            {monitoring ? "停止视频互动" : "开始视频互动"}
          </button>
        </div>
      </div>
    </div>
  );
}
