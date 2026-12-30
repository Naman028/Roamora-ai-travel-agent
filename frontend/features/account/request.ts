import type { z } from "zod";

export class WorkspaceError extends Error {
  constructor(readonly status: number, readonly code: string | null = null) { super("Workspace request failed"); }
}

async function errorCode(response: Response): Promise<string | null> {
  const payload: unknown = await response.json().catch(() => null);
  const error = payload && typeof payload === "object" && "error" in payload ? payload.error : null;
  return error && typeof error === "object" && "code" in error && typeof error.code === "string" ? error.code : null;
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
