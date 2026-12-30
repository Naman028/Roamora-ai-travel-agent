import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { z } from "zod";

vi.mock("server-only", () => ({}));
vi.mock("@/server/account/auth", () => ({ verifiedAccountToken: async () => "verified-token" }));
import { POST } from "@/app/api/chat/route";
import { ChatPanel } from "@/components/chat/chat-panel";
import { sendChatMessage } from "@/features/chat/api/send-chat-message";
import { STREAM_TYPE, type OnProgress } from "@/features/chat/contracts/chat-stream";
import { useChat } from "@/features/chat/state/use-chat";
import { accountRoute } from "@/server/account/backend";

const answer = (message: string, model = "fine_tuned", payload: object = {}) => ({
  session_id: "s", selected_model: model, adapter_loaded: true, parse_success: true, fallback_used: false, retry_used: false, assistant_message: message,
  dashboard_payload: { schema_version: "travel_dashboard_v1", intent: "itinerary_generation", language: "en", ...payload },
});
const step = { type: "step", value: "places" };
const encoder = new TextEncoder();
const line = (event: unknown) => `${JSON.stringify(event)}\n`;

/** Sends the text in pieces of a few bytes, so that lines and characters are cut in the middle. */
function stream(text: string, size = 7): ReadableStream<Uint8Array> {
  const bytes = encoder.encode(text);
  let at = 0;
  return new ReadableStream({ pull(controller) { if (at >= bytes.length) controller.close(); else { controller.enqueue(bytes.slice(at, at + size)); at += size; } } });
}
const parts = (body: BodyInit, id = "x") => new Response(body, { headers: { "Content-Type": STREAM_TYPE, "X-Request-ID": id } });
const ask = (accept = STREAM_TYPE) => new Request("http://localhost/api/chat", { method: "POST", headers: { "Content-Type": "application/json", Accept: accept }, body: JSON.stringify({ message: "Rome", model_variant: "fine_tuned" }) });
/** The backend repeats the request ID it was given. */
const backend = (events: (id: string) => unknown[]) => vi.spyOn(globalThis, "fetch").mockImplementation(async (_, init) => {
  const id = new Headers(init?.headers).get("X-Request-ID") ?? "";
  return parts(stream(events(id).map(line).join("")), id);
});
const received = async (response: Response) => (await response.text()).trim().split("\n").map((text) => JSON.parse(text));

describe("answers in parts", () => {
  beforeEach(() => { vi.restoreAllMocks(); process.env.BACKEND_API_URL = "http://127.0.0.1:8000"; process.env.BACKEND_API_KEY = "test-key"; });

  it("passes every checked part on, in order", async () => {
    backend(() => [step, { type: "part", value: answer("") }, { type: "done", value: answer("वियना ✓") }]);
    const response = await POST(ask());
    expect(response.headers.get("Content-Type"), "exactly one type, or the browser does not see a stream").toBe("application/x-ndjson; charset=utf-8");
    expect((await received(response)).map(({ type, value }) => [type, value.assistant_message ?? value])).toEqual([["step", "places"], ["part", ""], ["done", "वियना ✓"]]);
  });

  it("gives a caller without parts only the finished answer", async () => {
    backend(() => [step, { type: "part", value: answer("half") }, { type: "done", value: answer("whole") }]);
    const response = await POST(ask("application/json"));
    expect((await response.json()).assistant_message).toBe("whole");
  });

  it.each<[string, (id: string) => unknown[], string, number]>([
    ["an unknown field", () => [step, { type: "part", value: { ...answer("x"), secret: 1 } }], "INVALID_UPSTREAM_RESPONSE", 502],
    ["another model", () => [step, { type: "done", value: answer("x", "base") }], "MODEL_SELECTION_MISMATCH", 502],
    ["an early end", () => [step], "INVALID_UPSTREAM_RESPONSE", 502],
    ["an error of the backend", (id) => [step, { type: "error", status: 503, value: { code: "MODEL_UNAVAILABLE", message: "internal text", request_id: id, retryable: true } }], "MODEL_UNAVAILABLE", 503],
  ])("ends with a safe error after %s", async (_, events, code, status) => {
    backend(events);
    const response = await POST(ask());
    const last = (await received(response)).at(-1);
    expect([last.type, last.status]).toEqual(["error", status]);
    expect(last.value.code).toMatch(code === "MODEL_UNAVAILABLE" ? /UNAVAILABLE|UPSTREAM/ : code);
    expect(JSON.stringify(last)).not.toContain("internal text");
  });

  it("stops the backend when the reader leaves", async () => {
    let signal: AbortSignal | null | undefined;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (_, init) => {
      signal = init?.signal;
      return parts(new ReadableStream({ start(controller) { controller.enqueue(encoder.encode(line(step))); } }), new Headers(init?.headers).get("X-Request-ID") ?? "");
    });
    const reader = (await POST(ask())).body?.getReader();
    await reader?.read();
    expect(signal?.aborted).toBe(false);
    await reader?.cancel();
    expect(signal?.aborted).toBe(true);
  });

  it("reports progress and refuses an answer that was cut off", async () => {
    const seen: unknown[] = [];
    const send = (text: string) => {
      vi.spyOn(globalThis, "fetch").mockResolvedValue(parts(stream(text)));
      return sendChatMessage({ message: "Rome", model_variant: "fine_tuned" }, new AbortController().signal, (progress) => seen.push("step" in progress ? progress.step : progress.part.assistant_message));
    };
    expect((await send([step, { type: "part", value: answer("half") }, { type: "done", value: answer("whole") }].map(line).join(""))).data.assistant_message).toBe("whole");
    expect(seen).toEqual(["places", "half"]);
    await expect(send(line({ type: "part", value: answer("half") }))).rejects.toThrow();
  });

  it("closes a saved chat only with the stored result", async () => {
    const id = "10000000-0000-4000-8000-000000000001";
    const route = accountRoute("POST", `/account/conversations/${id}/messages`, z.object({ message: z.string(), model_variant: z.string() }),
      z.object({ assistant_message: z.object({ model_variant: z.string(), response: z.object({ selected_model: z.string() }) }) }).strict());
    const send = () => route(new Request("https://roamora.test/api/account", { method: "POST", body: JSON.stringify({ message: "Rome", model_variant: "base" }),
      headers: { Origin: "https://roamora.test", "Content-Type": "application/json", Accept: STREAM_TYPE } }));
    const stored = { assistant_message: { model_variant: "base", response: { selected_model: "base" } } };
    backend(() => [step, { type: "part", value: answer("half", "base") }, { type: "done", value: stored }]);
    expect((await received(await send())).at(-1)).toEqual({ type: "done", value: stored });
    backend(() => [step, { type: "done", value: answer("not stored", "base") }]);
    expect((await received(await send())).at(-1)).toMatchObject({ type: "error", status: 502 });
    backend((request) => [step, { type: "error", status: 409, value: { code: "VERSION_CONFLICT", message: "x", request_id: request, retryable: false } }]);
    expect((await received(await send())).at(-1)).toEqual({ type: "error", status: 409, value: { code: "STATE_CONFLICT" } });
  });
});

describe("a chat that shows parts", () => {
  const status = { label: "Ready", tone: "ready" } as never;
  function Chat({ send }: { send: (id: string, text: string, model: unknown, signal: AbortSignal, onProgress: OnProgress) => Promise<never> }) {
    const chat = useChat({ send, reload: async () => [], conflictCode: "X" });
    return <><button type="button" onClick={() => chat.show(null)}>Other chat</button>
      <ChatPanel chat={chat} status={status} signedIn={false} tools={{ onNewChat: vi.fn(), onNewPlan: vi.fn(), onOpenSavedTrips: vi.fn() }} onOpenMenu={vi.fn()} /></>;
  }
  function start() {
    let progress: OnProgress = () => undefined;
    let fail: (reason: unknown) => void = () => undefined;
    render(<Chat send={(_, __, ___, ____, onProgress) => { progress = onProgress; return new Promise((_resolve, reject) => { fail = reject; }); }} />);
    const box = screen.getByRole("textbox", { name: "Ask Roamora about your travel idea" });
    fireEvent.change(box, { target: { value: "Rome" } });
    fireEvent.keyDown(box, { key: "Enter" });
    return { part: (text: string) => act(() => progress({ part: answer(text) as never })), step: () => act(() => progress({ step: "places" })), fail: () => act(async () => fail(new Error("cut"))) };
  }

  it("names the step, replaces parts, and drops a part when the rest never comes", async () => {
    const chat = start();
    chat.step();
    expect(screen.getByText("Looking up places and planning…")).toBeVisible();
    chat.part("First part");
    chat.part("Second part");
    expect(screen.queryByText("First part")).toBeNull();
    expect(screen.getByText("Second part")).toBeVisible();
    expect(screen.getByText("More is on its way…")).toBeVisible();
    await chat.fail();
    expect(screen.queryByText("Second part")).toBeNull();
    expect(screen.getByRole("alert")).toBeVisible();
  });

  it("ignores late parts after another chat was opened", () => {
    const chat = start();
    fireEvent.click(screen.getByRole("button", { name: "Other chat" }));
    chat.part("Late part");
    expect(screen.queryByText("Late part")).toBeNull();
  });
});
