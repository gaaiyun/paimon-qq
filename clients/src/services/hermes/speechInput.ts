import { Capacitor } from "@capacitor/core";
import type { SpeechRecognitionPlugin } from "@capgo/capacitor-speech-recognition";
import { resolveHermesBaseUrl } from "./client";

interface BrowserSpeechRecognitionResult {
  readonly 0: { readonly transcript: string };
}

interface BrowserSpeechRecognitionEvent {
  readonly results: {
    readonly length: number;
    readonly [index: number]: BrowserSpeechRecognitionResult;
  };
}

interface BrowserSpeechRecognition {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives: number;
  onresult: ((event: BrowserSpeechRecognitionEvent) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
}

type BrowserSpeechRecognitionConstructor = new () => BrowserSpeechRecognition;

export type SpeechInputEngine = "system" | "local-whisper";

export interface SpeechInputResult {
  text: string;
  engine: SpeechInputEngine;
}

export interface SpeechRecognitionOptions {
  allowServerFallback?: boolean;
  preferServerFallback?: boolean;
  forceServerFallback?: boolean;
}

interface RecordedAudio {
  blob: Blob;
  durationMs: number;
}

let stopActiveRecorder: (() => void) | null = null;

export function stopActiveSpeechCapture(): boolean {
  if (!stopActiveRecorder) return false;
  stopActiveRecorder();
  return true;
}

export function shouldPreferServerSpeechFallback(
  options: SpeechRecognitionOptions = {},
  nativePlatform = Capacitor.isNativePlatform(),
): boolean {
  return options.forceServerFallback === true
    || (options.preferServerFallback === true && nativePlatform);
}

export type NativeSpeechRecognition = Pick<
  SpeechRecognitionPlugin,
  | "available"
  | "isOnDeviceRecognitionAvailable"
  | "start"
  | "stop"
  | "checkPermissions"
  | "requestPermissions"
>;

function nativeErrorText(error: unknown): string {
  if (typeof error === "string") return error.trim();
  if (error instanceof Error) return error.message.trim();
  if (error && typeof error === "object") {
    const value = error as { code?: unknown; message?: unknown };
    const details = [value.code, value.message]
      .filter((item): item is string => typeof item === "string" && item.trim().length > 0)
      .join(" ");
    if (details) return details;
  }
  return String(error).trim();
}

export function mapNativeSpeechError(error: unknown): Error {
  const detail = nativeErrorText(error);
  const normalized = detail.toLowerCase();

  if (/missing permission|insufficient permission|permission.*denied|error code:\s*9\b|unknown_9\b/.test(normalized)) {
    return new Error("麦克风权限未开启，请在系统设置中允许本应用使用麦克风");
  }
  if (/no match|no speech|speech timeout|error code:\s*[67]\b|unknown_[67]\b/.test(normalized)) {
    return new Error("没有识别到语音，请靠近麦克风后重试");
  }
  if (/audio recording error|error code:\s*3\b|unknown_3\b/.test(normalized)) {
    return new Error("麦克风录音失败，请确认没有其他应用占用麦克风");
  }
  if (/recognitionservice busy|already running|error code:\s*8\b|unknown_8\b/.test(normalized)) {
    return new Error("系统语音识别服务正忙，请稍后重试");
  }
  if (/too many requests|error code:\s*10\b|unknown_10\b/.test(normalized)) {
    return new Error("语音识别请求过于频繁，请稍后重试");
  }
  if (/language not supported|error code:\s*12\b|unknown_12\b/.test(normalized)) {
    return new Error("系统语音识别服务不支持中文（中国）");
  }
  if (/language unavailable|error code:\s*13\b|unknown_13\b/.test(normalized)) {
    return new Error("中文语音识别模型暂不可用，请在系统语音服务中下载后重试");
  }
  if (/network timeout|network error|error code:\s*[12]\b|unknown_[12]\b|^[12]$/.test(normalized)) {
    return new Error("语音识别需要网络连接，请检查网络后重试");
  }
  if (/not available|unavailable|not implemented|unimplemented/.test(normalized)) {
    return new Error("这台手机没有可用的系统语音识别服务");
  }
  if (/server disconnected|error from server|error code:\s*(4|11)\b|unknown_(4|11)\b/.test(normalized)) {
    return new Error("系统语音识别服务暂时不可用，请稍后重试");
  }
  if (/client side error|error code:\s*5\b|unknown_5\b/.test(normalized)) {
    return new Error("语音识别被系统中断，请稍后重试");
  }
  if (/recognition stopped|^0$/.test(normalized)) {
    return new Error("语音输入已取消");
  }
  if (/didn.t understand/.test(normalized)) {
    return new Error("没有识别到语音，请靠近麦克风后重试");
  }
  return new Error(detail ? `语音识别失败：${detail}` : "语音识别失败，请稍后重试");
}

async function nativeCall<T>(operation: () => Promise<T>): Promise<T> {
  try {
    return await operation();
  } catch (error) {
    throw mapNativeSpeechError(error);
  }
}

function recognizeInBrowser(): Promise<string> {
  const browserWindow = window as typeof window & {
    SpeechRecognition?: BrowserSpeechRecognitionConstructor;
    webkitSpeechRecognition?: BrowserSpeechRecognitionConstructor;
  };
  const Recognition =
    browserWindow.SpeechRecognition ?? browserWindow.webkitSpeechRecognition;
  if (!Recognition) {
    throw new Error("当前浏览器不支持语音识别，请改用文字输入或 Android App");
  }

  return new Promise((resolve, reject) => {
    const recognition = new Recognition();
    let settled = false;
    recognition.lang = "zh-CN";
    recognition.continuous = false;
    recognition.interimResults = false;
    recognition.maxAlternatives = 1;
    recognition.onresult = (event) => {
      const transcript = event.results[event.results.length - 1]?.[0]?.transcript?.trim();
      if (!settled && transcript) {
        settled = true;
        resolve(transcript);
      }
    };
    recognition.onerror = (event) => {
      if (!settled) {
        settled = true;
        reject(new Error(`语音识别失败：${event.error}`));
      }
    };
    recognition.onend = () => {
      if (!settled) {
        settled = true;
        reject(new Error("没有识别到语音"));
      }
    };
    recognition.start();
  });
}

export function shouldUseServerASRFallback(error: unknown): boolean {
  const message = error instanceof Error ? error.message : String(error);
  return /没有可用的系统语音识别服务|当前浏览器不支持语音识别|系统语音识别服务暂时不可用|麦克风权限未开启|需要网络连接|不支持中文|中文语音识别模型暂不可用/i.test(message);
}

function preferredRecorderMimeType(): string | undefined {
  if (typeof MediaRecorder === "undefined") return undefined;
  return ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"]
    .find((mimeType) => MediaRecorder.isTypeSupported?.(mimeType));
}

async function recordSpeechAudio(
  onStatus?: (message: string) => void,
): Promise<RecordedAudio> {
  if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
    const message = "当前设备不支持静默录音，请改用文字输入";
    onStatus?.(message);
    throw new Error(message);
  }
  let stream: MediaStream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
      video: false,
    });
  } catch (error) {
    const name = error instanceof DOMException ? error.name : "";
    if (name === "NotAllowedError" || name === "SecurityError") {
      const message = "麦克风权限未开启，请在系统设置的应用权限中允许 PaimonPet 使用麦克风";
      onStatus?.(message);
      throw new Error(message);
    }
    const message = "麦克风录音启动失败，请确认没有其他应用占用麦克风";
    onStatus?.(message);
    throw new Error(message);
  }
  const mimeType = preferredRecorderMimeType();
  const recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);

  return new Promise((resolve, reject) => {
    const chunks: Blob[] = [];
    const startedAt = performance.now();
    let timeout: ReturnType<typeof setTimeout> | null = null;
    let animationFrame = 0;
    let audioContext: AudioContext | null = null;
    let heardSpeech = false;
    let silenceStartedAt = 0;
    let vadAvailable = false;

    const cleanup = () => {
      if (timeout) clearTimeout(timeout);
      if (animationFrame) cancelAnimationFrame(animationFrame);
      stream.getTracks().forEach((track) => track.stop());
      if (audioContext) void audioContext.close().catch(() => undefined);
      if (stopActiveRecorder === stopRecorder) stopActiveRecorder = null;
    };
    const stopRecorder = () => {
      if (recorder.state !== "inactive") recorder.stop();
    };
    stopActiveRecorder = stopRecorder;

    recorder.ondataavailable = (event) => {
      if (event.data.size > 0) chunks.push(event.data);
    };
    recorder.onerror = () => {
      cleanup();
      const message = "麦克风录音失败，请确认没有其他应用占用麦克风";
      onStatus?.(message);
      reject(new Error(message));
    };
    recorder.onstop = () => {
      const durationMs = Math.max(1, Math.min(30_000, Math.round(performance.now() - startedAt)));
      const blob = new Blob(chunks, { type: recorder.mimeType || mimeType || "audio/webm" });
      cleanup();
      if (blob.size === 0) {
        const message = "没有录到声音，请靠近麦克风后重试";
        onStatus?.(message);
        reject(new Error(message));
      } else {
        resolve({ blob, durationMs });
      }
    };

    try {
      const browserWindow = window as typeof window & {
        webkitAudioContext?: typeof AudioContext;
      };
      const Context = window.AudioContext ?? browserWindow.webkitAudioContext;
      if (!Context) throw new Error("当前设备不支持音量检测");
      audioContext = new Context();
      const source = audioContext.createMediaStreamSource(stream);
      const analyser = audioContext.createAnalyser();
      analyser.fftSize = 512;
      source.connect(analyser);
      const samples = new Uint8Array(analyser.fftSize);
      void audioContext.resume().then(() => {
        vadAvailable = audioContext?.state === "running";
      }).catch(() => {
        vadAvailable = false;
      });
      const monitorSilence = () => {
        if (recorder.state === "inactive") return;
        analyser.getByteTimeDomainData(samples);
        let energy = 0;
        for (const sample of samples) {
          const centered = (sample - 128) / 128;
          energy += centered * centered;
        }
        const rms = Math.sqrt(energy / samples.length);
        const now = performance.now();
        if (rms >= 0.025) {
          heardSpeech = true;
          silenceStartedAt = 0;
        } else if (heardSpeech && vadAvailable) {
          if (!silenceStartedAt) silenceStartedAt = now;
          if (now - silenceStartedAt >= 1_200 && now - startedAt >= 800) {
            stopRecorder();
            return;
          }
        } else if (vadAvailable && now - startedAt >= 3_500) {
          // Do not hold an automatic turn for 30 seconds when the user did
          // not speak. The caller can retry without opening a system popup.
          stopRecorder();
          return;
        } else if (!vadAvailable && now - startedAt >= 8_000) {
          // Timer-triggered captures can leave AudioContext suspended on Android.
          // Submit a bounded recording instead of waiting for the 30s hard cap.
          stopRecorder();
          return;
        }
        animationFrame = requestAnimationFrame(monitorSilence);
      };
      animationFrame = requestAnimationFrame(monitorSilence);
    } catch {
      // Manual stop and the bounded timeout remain available without VAD.
    }

    onStatus?.("服务器 Whisper 录音中，再次点击可停止");
    try {
      recorder.start(250);
    } catch (error) {
      cleanup();
      const message = `录音启动失败：${error instanceof Error ? error.message : String(error)}`;
      onStatus?.(message);
      reject(new Error(message));
      return;
    }
    timeout = setTimeout(stopRecorder, 10_000);
  });
}

export async function transcribeRecordedAudio(
  gatewayUrl: string,
  recorded: RecordedAudio,
): Promise<SpeechInputResult> {
  if (recorded.blob.size > 5_000_000) {
    throw new Error("录音超过 5 MB，请缩短后重试");
  }
  const gateway = resolveHermesBaseUrl(gatewayUrl);
  const response = await fetch(`${gateway}/api/asr`, {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": recorded.blob.type.split(";", 1)[0] || "audio/webm",
      "X-Paimon-Client": "pet",
      "X-Paimon-Audio-Duration-Ms": String(recorded.durationMs),
    },
    body: recorded.blob,
  });
  const body = await response.json().catch(() => ({})) as { detail?: string; text?: string };
  if (!response.ok) {
    throw new Error(body.detail || `本机语音识别失败：HTTP ${response.status}`);
  }
  const text = body.text?.trim();
  if (!text) throw new Error("没有识别到语音，请靠近麦克风后重试");
  return { text, engine: "local-whisper" };
}

export async function recognizeNativeChineseSpeech(
  SpeechRecognition: NativeSpeechRecognition,
  characterName = "角色",
): Promise<string> {
  const support = await nativeCall(() => SpeechRecognition.available());
  if (!support.available) {
    throw new Error("这台手机没有可用的系统语音识别服务");
  }

  let permission = await nativeCall(() => SpeechRecognition.checkPermissions());
  if (permission.speechRecognition !== "granted") {
    permission = await nativeCall(() => SpeechRecognition.requestPermissions());
  }
  if (permission.speechRecognition !== "granted") {
    throw new Error("麦克风权限未开启，请允许后重试；若系统不再弹窗，请在设置中为本应用开启麦克风权限");
  }

  let useOnDeviceRecognition = false;
  try {
    const onDevice = await SpeechRecognition.isOnDeviceRecognitionAvailable({
      language: "zh-CN",
    });
    useOnDeviceRecognition = onDevice.available;
  } catch {
    // On-device probing is optional; the system recognizer remains the fallback.
  }

  const startRecognition = (onDevice: boolean) => nativeCall(
    () => SpeechRecognition.start({
      language: "zh-CN",
      maxResults: 1,
      prompt: `和${characterName}说话`,
      popup: false,
      partialResults: false,
      useOnDeviceRecognition: onDevice,
    }),
  );

  let timeoutId: ReturnType<typeof setTimeout> | null = null;
  try {
    const result = await Promise.race([
      startRecognition(useOnDeviceRecognition),
      new Promise<never>((_, reject) => {
        timeoutId = window.setTimeout(
          () => reject(new Error("系统语音识别超时，请重试")),
          20_000,
        );
      }),
    ]);
    const transcript = result.matches?.[0]?.trim();
    if (!transcript) throw new Error("没有识别到语音");
    return transcript;
  } catch (error) {
    if (error instanceof Error && error.message.includes("系统语音识别超时")) {
      await nativeCall(() => SpeechRecognition.stop()).catch(() => undefined);
    }
    throw error;
  } finally {
    if (timeoutId) clearTimeout(timeoutId);
  }
}

export async function recognizeChineseSpeech(
  gatewayUrl: string,
  characterName = "角色",
  onStatus?: (message: string) => void,
  options: SpeechRecognitionOptions = {},
): Promise<SpeechInputResult> {
  if (shouldPreferServerSpeechFallback(options)) {
    const recorded = await recordSpeechAudio(onStatus);
    onStatus?.("正在通过服务器 Whisper 识别");
    return transcribeRecordedAudio(gatewayUrl, recorded);
  }
  try {
    onStatus?.("正在使用系统语音识别");
    if (!Capacitor.isNativePlatform()) {
      return { text: await recognizeInBrowser(), engine: "system" };
    }
    const { SpeechRecognition } = await import(
      "@capgo/capacitor-speech-recognition"
    );
    return {
      text: await recognizeNativeChineseSpeech(SpeechRecognition, characterName),
      engine: "system",
    };
  } catch (error) {
    if (!options.allowServerFallback || !shouldUseServerASRFallback(error)) throw error;
  }

  const recorded = await recordSpeechAudio(onStatus);
  onStatus?.("正在通过本机 Whisper 识别");
  return transcribeRecordedAudio(gatewayUrl, recorded);
}
