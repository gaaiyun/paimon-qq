import { afterEach, describe, expect, it, vi } from "vitest";
import {
  mapNativeSpeechError,
  recognizeNativeChineseSpeech,
  shouldPreferServerSpeechFallback,
  shouldUseServerASRFallback,
  transcribeRecordedAudio,
  type NativeSpeechRecognition,
} from "../src/services/hermes/speechInput";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function nativeSpeech(overrides: Partial<NativeSpeechRecognition> = {}): NativeSpeechRecognition {
  return {
    available: vi.fn(async () => ({ available: true })),
    checkPermissions: vi.fn(async () => ({ speechRecognition: "granted" })),
    requestPermissions: vi.fn(async () => ({ speechRecognition: "granted" })),
    isOnDeviceRecognitionAvailable: vi.fn(async () => ({ available: true })),
    start: vi.fn(async () => ({ matches: [" 你好，派蒙 "] })),
    stop: vi.fn(async () => undefined),
    ...overrides,
  };
}

describe("Android system speech recognition", () => {
  it("checks system ASR support before asking for microphone permission", async () => {
    const speech = nativeSpeech({
      available: vi.fn(async () => ({ available: false })),
    });

    await expect(recognizeNativeChineseSpeech(speech)).rejects.toThrow(
      "这台手机没有可用的系统语音识别服务",
    );
    expect(speech.checkPermissions).not.toHaveBeenCalled();
    expect(speech.requestPermissions).not.toHaveBeenCalled();
  });

  it("uses an existing microphone grant without prompting again", async () => {
    const speech = nativeSpeech();

    await expect(recognizeNativeChineseSpeech(speech, "千晶")).resolves.toBe("你好，派蒙");
    expect(speech.requestPermissions).not.toHaveBeenCalled();
    expect(speech.start).toHaveBeenCalledWith(expect.objectContaining({
      language: "zh-CN",
      prompt: "和千晶说话",
      popup: false,
      useOnDeviceRecognition: true,
    }));
  });

  it("requests permission when needed and stops when it remains denied", async () => {
    const speech = nativeSpeech({
      checkPermissions: vi.fn(async () => ({ speechRecognition: "prompt" })),
      requestPermissions: vi.fn(async () => ({ speechRecognition: "denied" })),
    });

    await expect(recognizeNativeChineseSpeech(speech)).rejects.toThrow("麦克风权限未开启");
    expect(speech.requestPermissions).toHaveBeenCalledOnce();
    expect(speech.start).not.toHaveBeenCalled();
  });

  it("keeps system recognition silent when on-device probing fails", async () => {
    const speech = nativeSpeech({
      isOnDeviceRecognitionAvailable: vi.fn(async () => {
        throw new Error("OEM support probe failed");
      }),
    });

    await expect(recognizeNativeChineseSpeech(speech)).resolves.toBe("你好，派蒙");
    expect(speech.start).toHaveBeenCalledWith(expect.objectContaining({
      popup: false,
      useOnDeviceRecognition: false,
    }));
  });

  it("does not retry the recognizer UI when inline mode falsely reports missing permission", async () => {
    const start = vi.fn(async () => {
      throw new Error("Error code: 9");
    });
    const speech = nativeSpeech({ start });

    await expect(recognizeNativeChineseSpeech(speech)).rejects.toThrow("麦克风权限未开启");
    expect(speech.checkPermissions).toHaveBeenCalledTimes(1);
    expect(start).toHaveBeenCalledTimes(1);
    expect(start).toHaveBeenCalledWith(expect.objectContaining({
      popup: false,
      useOnDeviceRecognition: true,
    }));
  });

  it("stops the recognizer when the native session times out", async () => {
    vi.useFakeTimers();
    const stop = vi.fn(async () => undefined);
    const start = vi.fn(() => new Promise(() => undefined));
    const speech = nativeSpeech({ start, stop });

    const pending = recognizeNativeChineseSpeech(speech).catch((error) => error);
    await vi.advanceTimersByTimeAsync(20_000);

    const error = await pending;
    expect(error).toBeInstanceOf(Error);
    expect((error as Error).message).toContain("系统语音识别超时");
    expect(stop).toHaveBeenCalledOnce();
  });

  it.each([
    ["Missing permission", "麦克风权限未开启"],
    ["No match", "没有识别到语音"],
    ["Audio recording error", "麦克风录音失败"],
    ["Network timeout", "请检查网络"],
    ["2", "请检查网络"],
    ["RecognitionService busy", "语音识别服务正忙"],
    ["Client side error", "语音识别被系统中断"],
    ["Error code: 12", "不支持中文"],
    ["Didn't understand, please try again. Error code: 13", "中文语音识别模型暂不可用"],
    ["Speech recognition service is not available.", "没有可用的系统语音识别服务"],
    ["0", "语音输入已取消"],
  ])("maps native error %s", (nativeError, expectedMessage) => {
    expect(mapNativeSpeechError(new Error(nativeError)).message).toContain(expectedMessage);
  });
});

describe("local Whisper fallback", () => {
  it("forces video auto-listening through server Whisper on every platform", () => {
    expect(shouldPreferServerSpeechFallback({ forceServerFallback: true }, false)).toBe(true);
    expect(shouldPreferServerSpeechFallback({ preferServerFallback: true }, false)).toBe(false);
    expect(shouldPreferServerSpeechFallback({ preferServerFallback: true }, true)).toBe(true);
  });

  it("falls back when the system recognizer or its permission dialog is unavailable", () => {
    expect(shouldUseServerASRFallback(new Error("这台手机没有可用的系统语音识别服务"))).toBe(true);
    expect(shouldUseServerASRFallback(new Error("麦克风权限未开启"))).toBe(true);
    expect(shouldUseServerASRFallback(mapNativeSpeechError("2"))).toBe(true);
    expect(shouldUseServerASRFallback(new Error("没有识别到语音"))).toBe(false);
  });

  it("posts the recording with its real duration", async () => {
    const fetchMock = vi.fn(async () => new Response(
      JSON.stringify({ text: " 你好，派蒙 " }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    ));
    vi.stubGlobal("fetch", fetchMock);

    await expect(transcribeRecordedAudio(
      "https://gateway.example/",
      { blob: new Blob(["audio"], { type: "audio/webm;codecs=opus" }), durationMs: 1_234 },
    )).resolves.toEqual({ text: "你好，派蒙", engine: "local-whisper" });

    expect(fetchMock).toHaveBeenCalledWith(
      "https://gateway.example/api/asr",
      expect.objectContaining({
        method: "POST",
        credentials: "include",
        headers: expect.objectContaining({
          "Content-Type": "audio/webm",
          "X-Paimon-Audio-Duration-Ms": "1234",
        }),
      }),
    );
  });

  it("shows the gateway reason when the local worker is offline", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ detail: "本机语音识别节点未在线" }),
      { status: 503, headers: { "Content-Type": "application/json" } },
    )));

    await expect(transcribeRecordedAudio(
      "https://gateway.example",
      { blob: new Blob(["audio"], { type: "audio/webm" }), durationMs: 800 },
    )).rejects.toThrow("本机语音识别节点未在线");
  });
});
