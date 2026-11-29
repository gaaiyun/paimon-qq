import { prepareSpeechText } from "./voice";

/**
 * Turns Hermes token deltas into short, natural TTS units. Complete sentences
 * are released immediately; long unpunctuated text is released at a nearby
 * comma so the first audio request is never held until the whole answer ends.
 */
export class StreamingSpeechChunker {
  private buffer = "";
  private received = false;

  constructor(private readonly maxBufferedCharacters = 64) {}

  reset(): void {
    this.buffer = "";
    this.received = false;
  }

  hasReceivedText(): boolean {
    return this.received;
  }

  push(delta: string): string[] {
    if (!delta) return [];
    this.received = true;
    this.buffer += delta;
    return this.release(false);
  }

  flush(): string[] {
    return this.release(true);
  }

  private release(flushAll: boolean): string[] {
    const chunks: string[] = [];

    while (this.buffer) {
      const sentenceEnd = this.buffer.search(/[。！？!?；;\n]/u);
      let cutAt = sentenceEnd >= 0 ? sentenceEnd + 1 : -1;

      if (cutAt < 0 && this.buffer.length >= this.maxBufferedCharacters) {
        const window = this.buffer.slice(0, this.maxBufferedCharacters + 1);
        const softBreak = Math.max(
          window.lastIndexOf("，"),
          window.lastIndexOf(","),
          window.lastIndexOf("、"),
          window.lastIndexOf(" "),
        );
        cutAt = softBreak >= Math.floor(this.maxBufferedCharacters * 0.45)
          ? softBreak + 1
          : this.maxBufferedCharacters;
      }

      if (cutAt < 0) {
        if (!flushAll) break;
        cutAt = this.buffer.length;
      }

      const raw = this.buffer.slice(0, cutAt);
      this.buffer = this.buffer.slice(cutAt);
      const prepared = prepareSpeechText(raw, this.maxBufferedCharacters + 24);
      if (prepared) chunks.push(prepared);
    }

    return chunks;
  }
}
