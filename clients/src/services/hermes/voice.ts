import { isTauriRuntime } from "../../platform/runtime";
import { resolveHermesBaseUrl } from "./client";
import type { CharacterVoiceProfile } from "../../types/characterPack";

function bytesToBase64(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  const chunkSize = 0x8000;
  let binary = "";
  for (let offset = 0; offset < bytes.length; offset += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + chunkSize));
  }
  return btoa(binary);
}

async function fetchAudio(
  url: string,
  body: Record<string, unknown>,
  credentials: RequestCredentials,
  signal?: AbortSignal,
) {
  const response = await fetch(url, {
    method: "POST",
    credentials,
    headers: {
      "Content-Type": "application/json",
      "X-Paimon-Client": "pet",
    },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok) {
    const error = new Error(`角色语音请求失败：HTTP ${response.status}`) as Error & { status?: number };
    error.status = response.status;
    throw error;
  }
  return bytesToBase64(await response.arrayBuffer());
}

function isRetryableVoiceError(error: unknown): boolean {
  if (error instanceof TypeError) return true;
  if (!error || typeof error !== "object") return false;
  const status = (error as { status?: unknown }).status;
  return typeof status === "number" && (status === 408 || status === 425 || status === 429 || status >= 500);
}

async function fetchAudioWithRetry(
  url: string,
  body: Record<string, unknown>,
  credentials: RequestCredentials,
  signal: AbortSignal | undefined,
): Promise<string> {
  let attempt = 0;
  while (true) {
    try {
      return await fetchAudio(url, body, credentials, signal);
    } catch (error) {
      if (signal?.aborted || attempt >= 2 || !isRetryableVoiceError(error)) throw error;
      await new Promise<void>((resolve, reject) => {
        const timer = window.setTimeout(resolve, 300 * (attempt + 1));
        signal?.addEventListener("abort", () => {
          window.clearTimeout(timer);
          reject(signal.reason ?? new DOMException("语音请求已取消", "AbortError"));
        }, { once: true });
      });
      attempt += 1;
    }
  }
}

export function prepareSpeechText(text: string, maxCharacters = 240): string {
  const normalized = text
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/!\[([^\]]*)\]\([^)]+\)/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/https?:\/\/\S+/gi, " ")
    .replace(/^\s{0,3}#{1,6}\s*/gm, "")
    .replace(/^\s*[-*+]\s+/gm, "")
    .replace(/^\s*\d+[.)]\s+/gm, "")
    .replace(/[*_~>|]/g, "")
    .replace(/\p{Extended_Pictographic}/gu, "")
    .replace(/\s+/g, " ")
    .trim();

  if (normalized.length <= maxCharacters) return normalized;
  const clipped = normalized.slice(0, maxCharacters);
  const sentenceEnd = Math.max(
    clipped.lastIndexOf("。"),
    clipped.lastIndexOf("！"),
    clipped.lastIndexOf("？"),
    clipped.lastIndexOf("；"),
  );
  return (sentenceEnd >= Math.floor(maxCharacters * 0.55)
    ? clipped.slice(0, sentenceEnd + 1)
    : `${clipped.trimEnd()}……`
  ).trim();
}

function splitLongSegment(segment: string, maxChunkCharacters: number): string[] {
  const chunks: string[] = [];
  let remaining = segment.trim();

  while (remaining.length > maxChunkCharacters) {
    const window = remaining.slice(0, maxChunkCharacters + 1);
    const preferredBreak = Math.max(
      window.lastIndexOf("，"),
      window.lastIndexOf(","),
      window.lastIndexOf("、"),
      window.lastIndexOf(" "),
    );
    const cutAt = preferredBreak >= Math.floor(maxChunkCharacters * 0.5)
      ? preferredBreak + 1
      : maxChunkCharacters;
    chunks.push(remaining.slice(0, cutAt).trim());
    remaining = remaining.slice(cutAt).trim();
  }

  if (remaining) chunks.push(remaining);
  return chunks;
}

export function splitSpeechText(
  text: string,
  maxCharacters = 240,
  maxChunkCharacters = 72,
): string[] {
  const prepared = prepareSpeechText(text, maxCharacters);
  if (!prepared) return [];

  const sentences = prepared
    .split(/(?<=[。！？!?；;])\s*/u)
    .map((sentence) => sentence.trim())
    .filter(Boolean);

  return sentences.flatMap((sentence) =>
    splitLongSegment(sentence, maxChunkCharacters)
  );
}

export async function synthesizePaimonVoice(
  gatewayUrl: string,
  localVitsUrl: string,
  text: string,
  signal: AbortSignal | undefined,
  voiceProfile: CharacterVoiceProfile,
  preferLocal = false,
): Promise<string[]> {
  const speechChunks = splitSpeechText(text);
  if (speechChunks.length === 0) throw new Error("没有可朗读的内容");
  if (voiceProfile.enginePolicy === "unconfigured") {
    throw new Error(`当前角色尚未配置语音：${voiceProfile.displayName}`);
  }

  const localBaseUrl = localVitsUrl.trim().replace(/\/+$/, "");
  const synthesizeLocally = async () => {
    const segments: string[] = [];
    for (const chunk of speechChunks) {
      segments.push(await fetchAudioWithRetry(
        `${localBaseUrl}/tts_to_audio`,
        { text: chunk, length_scale: 1.08, voice_profile: voiceProfile.id },
        "omit",
        signal,
      ));
    }
    return segments;
  };
  try {
    const gateway = resolveHermesBaseUrl(gatewayUrl);
    const segments: string[] = [];
    for (const chunk of speechChunks) {
      segments.push(await fetchAudioWithRetry(
        `${gateway}/api/tts`,
        {
          text: chunk,
          voice_profile: voiceProfile.id,
          prefer_local: preferLocal,
        },
        "include",
        signal,
      ));
    }
    return segments;
  } catch (gatewayError) {
    if (signal?.aborted) throw gatewayError;
    if (!isTauriRuntime()) throw gatewayError;
    return synthesizeLocally();
  }
}
