import { afterEach, describe, expect, it, vi } from "vitest";
import {
  prepareSpeechText,
  splitSpeechText,
  synthesizePaimonVoice,
} from "../src/services/hermes/voice";
import { StreamingSpeechChunker } from "../src/services/hermes/streamingSpeech";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("prepareSpeechText", () => {
  it("removes markdown, links, and emoji before synthesis", () => {
    expect(
      prepareSpeechText("## 结论\n- **派蒙**已连接 👋 [查看详情](https://example.com)")
    ).toBe("结论 派蒙已连接 查看详情");
  });

  it("limits long responses at a sentence boundary", () => {
    const text = `${"这是派蒙的第一段说明。".repeat(20)}后续内容`;
    const result = prepareSpeechText(text, 80);

    expect(result.length).toBeLessThanOrEqual(80);
    expect(result.endsWith("。")).toBe(true);
  });
});

describe("StreamingSpeechChunker", () => {
  it("releases complete sentences before the whole answer finishes", () => {
    const chunker = new StreamingSpeechChunker();
    expect(chunker.push("旅行者，派蒙已经看到了。后面还")).toEqual([
      "旅行者，派蒙已经看到了。",
    ]);
    expect(chunker.push("有一句话")).toEqual([]);
    expect(chunker.flush()).toEqual(["后面还有一句话"]);
  });

  it("releases long unpunctuated text near a natural comma", () => {
    const chunker = new StreamingSpeechChunker(24);
    const chunks = chunker.push("派蒙会先说这一小段，然后继续准备后面的语音内容，不让旅行者一直等待");
    expect(chunks.length).toBeGreaterThan(0);
    expect(chunks[0]).toContain("派蒙会先说这一小段，");
    expect(chunker.flush().join("")).toContain("不让旅行者一直等待");
  });

  it("strips markdown from streamed speech", () => {
    const chunker = new StreamingSpeechChunker();
    expect(chunker.push("**派蒙**看到了！")).toEqual(["派蒙看到了！"]);
  });
});

describe("splitSpeechText", () => {
  it("splits long replies into natural sentence-sized TTS requests", () => {
    const result = splitSpeechText(
      "旅行者，新的语音会更清楚。Hermes Agent 和 OpenAI 也能正确读出来！这一句继续测试停顿。",
      240,
      40,
    );

    expect(result).toEqual([
      "旅行者，新的语音会更清楚。",
      "Hermes Agent 和 OpenAI 也能正确读出来！",
      "这一句继续测试停顿。",
    ]);
  });

  it("splits a long sentence at commas without losing content", () => {
    const text = "派蒙会慢一点说话，并且在自然位置停顿，让每一个字都不再糊在一起";
    const result = splitSpeechText(text, 240, 24);

    expect(result.join("")).toBe(text);
    expect(result.every((chunk) => chunk.length <= 24)).toBe(true);
  });
});

describe("synthesizePaimonVoice", () => {
  it("synthesizes multi-sentence replies in order", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response(new Uint8Array([1]), { status: 200 }))
      .mockResolvedValueOnce(new Response(new Uint8Array([2]), { status: 200 }));

    const segments = await synthesizePaimonVoice(
      "https://gateway.example",
      "http://127.0.0.1:8021",
      "第一句。第二句。",
      undefined,
      { id: "chiaki", displayName: "千晶", enginePolicy: "noiz-cloud-first-gptsovits-fallback" },
    );

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body)).text).toBe("第一句。");
    expect(JSON.parse(String(fetchMock.mock.calls[1][1]?.body)).text).toBe("第二句。");
    expect(segments).toHaveLength(2);
  });

  it("sends the selected voice profile to the gateway", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(new Uint8Array([1, 2, 3]), { status: 200 }),
    );

    await synthesizePaimonVoice(
      "https://gateway.example",
      "http://127.0.0.1:8021",
      "测试千晶音色。",
      undefined,
      {
        id: "chiaki",
        displayName: "千晶",
        enginePolicy: "noiz-cloud-first-gptsovits-fallback",
      },
    );

    const request = fetchMock.mock.calls[0];
    expect(request[0]).toBe("https://gateway.example/api/tts");
    expect(JSON.parse(String(request[1]?.body))).toEqual({
      text: "测试千晶音色。",
      voice_profile: "chiaki",
      prefer_local: false,
    });
  });

  it("keeps the voice profile when the desktop falls back to local TTS", async () => {
    const tauriWindow = window as unknown as Record<string, unknown>;
    tauriWindow.__TAURI__ = {};
    const fetchMock = vi.spyOn(globalThis, "fetch")
      .mockRejectedValueOnce(new TypeError("gateway offline"))
      .mockRejectedValueOnce(new TypeError("gateway offline"))
      .mockRejectedValueOnce(new TypeError("gateway offline"))
      .mockResolvedValueOnce(
        new Response(new Uint8Array([1, 2, 3]), { status: 200 }),
      );

    try {
      await synthesizePaimonVoice(
        "https://gateway.example",
        "http://127.0.0.1:8021/",
        "测试本地千晶音色。",
        undefined,
        {
          id: "chiaki",
          displayName: "千晶",
          enginePolicy: "noiz-cloud-first-gptsovits-fallback",
        },
      );
    } finally {
      delete tauriWindow.__TAURI__;
    }

    const localRequest = fetchMock.mock.calls[3];
    expect(localRequest[0]).toBe("http://127.0.0.1:8021/tts_to_audio");
    expect(JSON.parse(String(localRequest[1]?.body))).toEqual({
      text: "测试本地千晶音色。",
      length_scale: 1.08,
      voice_profile: "chiaki",
    });
  });

  it("routes a GPT-SoVITS profile through the gateway for mobile voice worker access", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(new Uint8Array([1, 2, 3]), { status: 200 }),
    );

    await synthesizePaimonVoice(
      "https://gateway.example",
      "http://127.0.0.1:8021/",
      "测试雪菜本地音色。",
      undefined,
      { id: "setsuna", displayName: "雪菜", enginePolicy: "gptsovits-local" },
      true,
    );

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe("https://gateway.example/api/tts");
    expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toEqual({
      text: "测试雪菜本地音色。",
      voice_profile: "setsuna",
      prefer_local: true,
    });
  });

  it("reports an unconfigured voice profile without making a request", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch");

    await expect(synthesizePaimonVoice(
      "https://gateway.example",
      "http://127.0.0.1:8021",
      "这段只显示文字。",
      undefined,
      { id: "rin-hsr", displayName: "远坂凛", enginePolicy: "unconfigured" },
    )).rejects.toThrow(/尚未配置语音/);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
