/**
 * @jest-environment node
 *
 * Contract test: the REAL stream parser in lib/api.ts against a stream recorded from
 * the REAL backend endpoint (backend/tests/mock/test_sse_contract.py keeps the
 * fixture in sync with what POST /search/chat emits).
 *
 * Every other test mocks `sendChatMessage` entirely, so without this the parser —
 * and its agreement with the server — was never exercised.
 */
import { readFileSync } from "fs";
import { join } from "path";

import { ApiError, sendChatMessage } from "@/lib/api";
import type { ChatResponse } from "@/lib/api";

const FIXTURE = readFileSync(join(__dirname, "../fixtures/chat_stream.sse"), "utf-8");

type Event = { type: string; message?: string; data?: ChatResponse };

const events: Event[] = FIXTURE.split("\n")
  .filter((l) => l.startsWith("data: "))
  .map((l) => JSON.parse(l.slice(6)));
const statusMessages = events.filter((e) => e.type === "status").map((e) => e.message);
const finalResult = events[events.length - 1].data as ChatResponse;

/** Serve `text` as a streamed HTTP body, cut into chunks of `chunkBytes` bytes. */
function mockStream(text: string, chunkBytes: number, init: ResponseInit = { status: 200 }) {
  const bytes = new TextEncoder().encode(text);
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (let i = 0; i < bytes.length; i += chunkBytes) {
        controller.enqueue(bytes.slice(i, i + chunkBytes));
      }
      controller.close();
    },
  });
  global.fetch = jest.fn().mockResolvedValue(new Response(stream, init));
}

const MESSAGES = [{ role: "user" as const, content: "frigider sub 2500 lei cu congelator" }];

describe("sendChatMessage ↔ real backend stream", () => {
  it("fixture really is a recorded backend stream", () => {
    expect(statusMessages.length).toBeGreaterThan(0);
    expect(events[events.length - 1].type).toBe("result");
  });

  it("returns the final result and reports every status in order (single chunk)", async () => {
    mockStream(FIXTURE, FIXTURE.length * 4);
    const seen: string[] = [];

    const result = await sendChatMessage(MESSAGES, "token", undefined, (m) => seen.push(m));

    expect(seen).toEqual(statusMessages);
    expect(result).toEqual(finalResult);
    expect(result.intent).toBe("SEARCH");
    expect(result.from_cache).toBe(true);
    expect(result.reply).toMatch(/^Iată/);
    expect(result.products).toHaveLength(1);
    expect(result.products![0].scores.cost_efficiency).toBe(90);
  });

  it.each([1, 3, 7, 50])("parses the same stream arriving in %i-byte chunks", async (size) => {
    mockStream(FIXTURE, size);
    const seen: string[] = [];

    const result = await sendChatMessage(MESSAGES, "token", undefined, (m) => seen.push(m));

    expect(seen).toEqual(statusMessages);
    expect(result).toEqual(finalResult);
  });

  it("survives a multi-byte character split across network chunks", async () => {
    // The backend escapes non-ASCII (\u0103); other servers send raw UTF-8. Re-encode
    // the recorded stream as raw UTF-8 and cut it into 1-byte chunks, which splits "ă"/"ț".
    const raw = events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join("");
    expect(raw).toContain("ă");
    mockStream(raw, 1);
    const seen: string[] = [];

    const result = await sendChatMessage(MESSAGES, "token", undefined, (m) => seen.push(m));

    expect(seen).toEqual(statusMessages);
    expect(result.reply).toBe(finalResult.reply);
    expect(result.products![0].reasoning).toBe(finalResult.products![0].reasoning);
  });

  it("sends the token, history and rejected URLs the backend expects", async () => {
    mockStream(FIXTURE, 64);

    await sendChatMessage(MESSAGES, "my-jwt", ["https://shop.ro/rejected-123456"]);

    const [url, init] = (global.fetch as jest.Mock).mock.calls[0];
    expect(url).toMatch(/\/search\/chat$/);
    expect(init.method).toBe("POST");
    expect(init.headers.Authorization).toBe("Bearer my-jwt");
    expect(JSON.parse(init.body)).toEqual({
      messages: MESSAGES,
      excluded_urls: ["https://shop.ro/rejected-123456"],
    });
  });

  it("throws ApiError when the pipeline reports an error event", async () => {
    mockStream('data: {"type": "error", "message": "Pipeline blew up"}\n\n', 16);
    await expect(sendChatMessage(MESSAGES, "t")).rejects.toMatchObject({
      name: "ApiError",
      message: "Pipeline blew up",
      status: 500,
    });
  });

  it("throws when the stream ends without a result", async () => {
    mockStream('data: {"type": "status", "message": "Searching..."}\n\n', 16);
    await expect(sendChatMessage(MESSAGES, "t")).rejects.toThrow("Stream ended without a result");
  });

  it("surfaces the backend's 401 detail", async () => {
    mockStream('{"detail": "Invalid or expired token"}', 64, { status: 401 });
    const err = await sendChatMessage(MESSAGES, "bad").catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(401);
    expect(err.message).toBe("Invalid or expired token");
  });

  it("falls back to a generic message when the backend crashes with a plain-text 500", async () => {
    mockStream("Internal Server Error", 64, { status: 500 });
    const err = await sendChatMessage(MESSAGES, "t").catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(500);
    expect(err.message).toBe("Request failed: 500");
  });
});
