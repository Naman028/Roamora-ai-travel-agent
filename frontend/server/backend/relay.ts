import "server-only";
import { STREAM_TYPE, type ChatEvent } from "@/features/chat/contracts/chat-stream";

/** Passes checked parts on to the browser. When the browser leaves, `stop` ends the request to the backend as well. */
export function relay(events: AsyncGenerator<ChatEvent, void, undefined>, headers: HeadersInit, failure: (error: unknown) => ChatEvent, stop: () => void): Response {
  const encoder = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    async pull(controller) {
      let event: ChatEvent;
      try {
        const next = await events.next();
        if (next.done) { controller.close(); return; }
        event = next.value;
      } catch (error) { event = failure(error); }
      controller.enqueue(encoder.encode(`${JSON.stringify(event)}\n`));
      if (event.type === "done" || event.type === "error") { controller.close(); void events.return(undefined); }
    },
    cancel() { stop(); void events.return(undefined).catch(() => undefined); },
  });
  const sent = new Headers(headers);
  sent.set("Content-Type", `${STREAM_TYPE}; charset=utf-8`);
  sent.set("X-Accel-Buffering", "no");
  return new Response(body, { headers: sent });
}
