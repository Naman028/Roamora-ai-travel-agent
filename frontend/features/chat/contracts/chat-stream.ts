import { z } from "zod";
import { CHAT_RESPONSE_MAX_BYTES, chatResponseSchema, type ChatResponse } from "./chat-contracts";

/** An answer in parts: one JSON object per line. Every part holds all of the answer that has been checked so far. */
export const STREAM_TYPE = "application/x-ndjson";
export const chatStepSchema = z.enum(["reading", "places", "lookup"]);
export type ChatStep = z.infer<typeof chatStepSchema>;
export type OnProgress = (progress: { step: ChatStep } | { part: ChatResponse }) => void;

const progressSchema = z.discriminatedUnion("type", [
  z.object({ type: z.literal("step"), value: chatStepSchema }).strict(),
  z.object({ type: z.literal("part"), value: chatResponseSchema }).strict(),
]);
const endSchema = z.discriminatedUnion("type", [
  z.object({ type: z.literal("done"), value: z.unknown() }).strict(),
  z.object({ type: z.literal("error"), status: z.number().int().min(400).max(599), value: z.unknown() }).strict(),
]);
const eventSchema = z.union([progressSchema, endSchema]);
/** The value of `done` and `error` differs between the plain and the saved chat, so the reader checks it. */
export type ChatEvent = z.infer<typeof eventSchema>;

export const isStream = (response: Response): boolean => (response.headers.get("Content-Type") ?? "").startsWith(STREAM_TYPE);

/** Reads and checks the parts. Throws on anything unknown, on too much data, and when the last part is missing. */
export async function* readEvents(body: ReadableStream<Uint8Array> | null): AsyncGenerator<ChatEvent, void, undefined> {
  if (!body) throw new Error("empty_stream");
  const reader = body.getReader();
  const decoder = new TextDecoder("utf-8", { fatal: true });
  let waiting = "", bytes = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) throw new Error("stream_ended_early");
      bytes += value.byteLength;
      if (bytes > 2 * CHAT_RESPONSE_MAX_BYTES) throw new Error("stream_too_large");
      const lines = (waiting + decoder.decode(value, { stream: true })).split("\n");
      waiting = lines.pop() ?? "";
      for (const line of lines) {
        const event = eventSchema.parse(JSON.parse(line));
        yield event;
        if (event.type === "done" || event.type === "error") return;
      }
    }
  } finally {
    // Also stops the sender when the reader leaves early.
    void reader.cancel().catch(() => undefined);
  }
}
