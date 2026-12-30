import type { z } from "zod";
import { isStream, readEvents, STREAM_TYPE, type OnProgress } from "@/features/chat/contracts/chat-stream";

export class WorkspaceError extends Error {
  constructor(readonly status: number, readonly code: string | null = null) { super("Workspace request failed"); }
}

async function errorCode(response: Response): Promise<string | null> {
  const payload: unknown = await response.json().catch(() => null);
  const error = payload && typeof payload === "object" && "error" in payload ? payload.error : null;
  return error && typeof error === "object" && "code" in error && typeof error.code === "string" ? error.code : null;
}

/** Like `request`, for an answer that arrives in parts. A failure in the middle looks the same as one at the start. */
export async function requestParts<T>(path: string, schema: z.ZodType<T>, body: unknown, signal: AbortSignal, onProgress?: OnProgress): Promise<T> {
  const response = await fetch(path, {
    method: "POST", cache: "no-store", signal: AbortSignal.any([signal, AbortSignal.timeout(140000)]),
    headers: { "Content-Type": "application/json", Accept: `${STREAM_TYPE}, application/json` }, body: JSON.stringify(body),
  });
  if (!response.ok) throw new WorkspaceError(response.status, await errorCode(response));
  if (!isStream(response)) return schema.parse(await response.json());
  for await (const event of readEvents(response.body)) {
    if (event.type === "step") onProgress?.({ step: event.value });
    else if (event.type === "part") onProgress?.({ part: event.value });
    else if (event.type === "done") return schema.parse(event.value);
    else throw new WorkspaceError(event.status);
  }
  throw new Error("stream_ended_early");
}

export async function request<T>(path: string, schema: z.ZodType<T>, method = "GET", body?: unknown, signal?: AbortSignal): Promise<T> {
  // Always a little longer than the server route waits, so that its answer arrives first.
  const timeout = /\/(messages|assistant)$/.test(path) ? 140000 : path.startsWith("/api/account/plans") || path.startsWith("/api/places") ? 70000 : 30000;
  const limit = AbortSignal.timeout(timeout);
  const response = await fetch(path, {
    method, cache: "no-store", signal: signal ? AbortSignal.any([signal, limit]) : limit,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) throw new WorkspaceError(response.status, await errorCode(response));
  const value: unknown = response.status === 204 ? null : await response.json();
  return schema.parse(value);
}
