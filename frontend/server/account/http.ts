import "server-only";
import { z } from "zod";
import { BodyLimitError, readLimitedBody } from "@/server/backend/read-limited-body";

export class AccountHttpError extends Error {
  constructor(readonly status: number, readonly code: string) { super(code); }
}

export const privateHeaders = { "Cache-Control": "private, no-store", "Vary": "Cookie", "X-Content-Type-Options": "nosniff" };

/** Behind a proxy that ends TLS, request.url holds the internal address. Another site cannot make a browser send these headers. */
function publicOrigin(request: Request): string {
  const url = new URL(request.url);
  const first = (name: string) => request.headers.get(name)?.split(",")[0].trim();
  return `${first("x-forwarded-proto") || url.protocol.slice(0, -1)}://${first("x-forwarded-host") || request.headers.get("host") || url.host}`;
}

export function assertSameOrigin(request: Request): void {
  if (request.headers.get("origin") !== publicOrigin(request) || request.headers.get("sec-fetch-site") === "cross-site") {
    throw new AccountHttpError(403, "ORIGIN_REJECTED");
  }
}

const ATTEMPTS = 10, ATTEMPT_WINDOW_MS = 10 * 60 * 1000;
const attempts = new Map<string, number[]>();

/** Supabase sees all users behind this server's one address, so its own limits cannot protect a single account.
 * shortcut: counted in this process, move to a shared store once there is more than one web server. */
export function limitAttempts(email: string, limit = ATTEMPTS): void {
  const key = email.toLowerCase(), now = Date.now();
  const recent = (attempts.get(key) ?? []).filter((time) => now - time < ATTEMPT_WINDOW_MS);
  if (recent.length >= limit) throw new AccountHttpError(429, "TOO_MANY_ATTEMPTS");
  attempts.delete(key);
  attempts.set(key, [...recent, now]);
  const oldest = attempts.keys().next().value;
  if (attempts.size > 5000 && oldest !== undefined) attempts.delete(oldest);
}

export async function accountBody<T>(request: Request, schema: z.ZodType<T>): Promise<T> {
  if (!/^application\/json(?:\s*;\s*charset=utf-8)?$/i.test(request.headers.get("content-type") ?? "")) throw new AccountHttpError(415, "UNSUPPORTED_MEDIA_TYPE");
  try {
    const raw: unknown = JSON.parse(await readLimitedBody(request.body, 16 * 1024, request.headers.get("content-length")));
    const result = schema.safeParse(raw);
    if (!result.success) throw new AccountHttpError(422, "INVALID_REQUEST");
    return result.data;
  } catch (error) {
    if (error instanceof AccountHttpError) throw error;
    if (error instanceof BodyLimitError) throw new AccountHttpError(413, "REQUEST_TOO_LARGE");
    throw new AccountHttpError(422, "INVALID_REQUEST");
  }
}

export async function accountBoundary(action: () => Promise<Response>): Promise<Response> {
  try { return await action(); }
  catch (error) {
    if (!(error instanceof AccountHttpError)) console.error("account_request_failed", error instanceof Error ? error.name : "unknown");
    const status = error instanceof AccountHttpError ? error.status : 503;
    const code = error instanceof AccountHttpError ? error.code : "ACCOUNT_UNAVAILABLE";
    return Response.json({ error: { code, message: status === 401 ? "Sign in to access your workspace." : "This operation could not be completed. Refresh to check saved state before retrying." } }, { status, headers: privateHeaders });
  }
}
