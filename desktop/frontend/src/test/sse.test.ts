import { describe, expect, it } from "vitest";
import { parseSSE } from "../services/sse";

function streamOf(chunks: string[]) {
  const enc = new TextEncoder();
  return new ReadableStream<Uint8Array>({
    start(c) {
      chunks.forEach((ch) => c.enqueue(enc.encode(ch)));
      c.close();
    },
  });
}

describe("parseSSE", () => {
  it("handles events split across chunks", async () => {
    const out: unknown[] = [];
    for await (const ev of parseSSE(streamOf(['data: {"a":', '1}\n\ndata: {"b":2}\n', "\n"]))) out.push(ev);
    expect(out).toEqual([{ a: 1 }, { b: 2 }]);
  });
  it("handles multibyte characters split across chunks", async () => {
    const bytes = new TextEncoder().encode('data: {"t":"héllo 👋"}\n\n');
    const s = new ReadableStream<Uint8Array>({
      start(c) { c.enqueue(bytes.slice(0, 12)); c.enqueue(bytes.slice(12)); c.close(); },
    });
    const out: { t: string }[] = [];
    for await (const ev of parseSSE<{ t: string }>(s)) out.push(ev);
    expect(out[0].t).toBe("héllo 👋");
  });
});
