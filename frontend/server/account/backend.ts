import "server-only";
import { z } from "zod";
import { randomUUID } from "node:crypto";
import { verifiedAccountToken } from "@/server/account/auth";
import { accountBody, accountBoundary, AccountHttpError, assertSameOrigin, privateHeaders } from "@/server/account/http";
import { readBackendEnv } from "@/server/env/backend-env";
import { readLimitedBody } from "@/server/backend/read-limited-body";
import { backendErrorResponseSchema } from "@/features/chat/contracts/chat-contracts";
import { isStream, readEvents, STREAM_TYPE, type ChatEvent } from "@/features/chat/contracts/chat-stream";
import { relay } from "@/server/backend/relay";
import { planErrorCodeSchema } from "@/features/planner/contracts";

type AccountPath = "/account/conversations" | `/account/conversations/${string}` | `/account/conversations/${string}/messages` | "/account/trips" | `/account/trips/${string}` | `/account/trips/${string}/versions` | "/account/data"
  | "/account/plans" | `/account/plans/${string}`;

/** Milliseconds to wait for the backend. The assistant runs the model; every plan route except the list and delete asks place, route and weather providers. */
function backendTimeout(method: string, path: AccountPath): number {
  if (method === "POST" && (path.endsWith("/messages") || path.endsWith("/assistant"))) return 125000;
  const asksProviders = path.startsWith("/account/plans") && (method === "POST" || (method === "GET" && path !== "/account/plans"));
  // The backend gives its providers up to 25 seconds, twice when a plan is created.
  return asksProviders ? 55000 : 15000;
}

async function* accountEvents(events: AsyncGenerator<ChatEvent, void, undefined>, requestId: string, checked: (raw: unknown) => unknown): AsyncGenerator<ChatEvent, void, undefined> {
  for await (const event of events) {
    if (event.type === "error") {
      const error = backendErrorResponseSchema.safeParse({ error: event.value });
      if (!error.success || error.data.error.request_id !== requestId) throw new AccountHttpError(502, "INVALID_ACCOUNT_RESPONSE");
      throw new AccountHttpError([404, 409, 429].includes(event.status) ? event.status : 503, event.status === 409 ? "STATE_CONFLICT" : "ACCOUNT_REQUEST_FAILED");
    }
    yield event.type === "done" ? { type: "done", value: checked(event.value) } : event;
  }
}

export function accountRoute<T, R>(method: "GET" | "POST" | "DELETE", path: AccountPath, input: z.ZodType<T> | null, output: z.ZodType<R> | null) {
  return (request: Request) => accountBoundary(async () => {
    if (method !== "GET") assertSameOrigin(request);
    const token = await verifiedAccountToken();
    if (!token) throw new AccountHttpError(401, "AUTH_REQUIRED");
    const body = input ? await accountBody(request, input) : undefined;
    const env = readBackendEnv();
    const requestId = randomUUID();
    let query = "";
    if (method === "GET" && (path === "/account/conversations" || path === "/account/trips" || path === "/account/plans")) {
      const parameters = new URL(request.url).searchParams;
      const offset = z.coerce.number().int().min(0).max(10000).safeParse(parameters.get("offset") ?? "0");
      if (!offset.success || [...parameters.keys()].some((key) => key !== "offset") || parameters.getAll("offset").length > 1) throw new AccountHttpError(422, "INVALID_REQUEST");
      query = `?offset=${offset.data}`;
    }
    const left = new AbortController();
    const inParts = path.endsWith("/messages") && (request.headers.get("accept") ?? "").includes(STREAM_TYPE);
    const signal = AbortSignal.any([request.signal, left.signal, AbortSignal.timeout(backendTimeout(method, path))]);
    let response: Response;
    try {
      response = await fetch(`${env.baseUrl}${path}${query}`, { method, cache: "no-store", signal, headers: { "Content-Type": "application/json", Accept: inParts ? `${STREAM_TYPE}, application/json` : "application/json", Authorization: `Bearer ${token}`, "X-API-Key": env.apiKey, "X-Request-ID": requestId }, body: body === undefined ? undefined : JSON.stringify(body) });
    } catch { throw new AccountHttpError(signal.aborted ? 504 : 503, signal.aborted ? "ACCOUNT_TIMEOUT" : "ACCOUNT_UNAVAILABLE"); }
    const checked = (raw: unknown): R => {
      const parsed = output?.safeParse(raw);
      if (!parsed?.success) throw new AccountHttpError(502, "INVALID_ACCOUNT_RESPONSE");
      if (path.endsWith("/messages") && body && typeof body === "object" && "model_variant" in body) {
        const result = z.object({ assistant_message: z.object({ model_variant: z.string(), response: z.object({ selected_model: z.string() }) }) }).safeParse(parsed.data);
        if (!result.success || result.data.assistant_message.model_variant !== body.model_variant || result.data.assistant_message.response.selected_model !== body.model_variant) throw new AccountHttpError(502, "MODEL_SELECTION_MISMATCH");
      }
      return parsed.data;
    };
    if (inParts && response.ok && isStream(response)) {
      return relay(accountEvents(readEvents(response.body), requestId, checked), privateHeaders, (error) => {
        const known = error instanceof AccountHttpError ? error : new AccountHttpError(signal.aborted ? 504 : 502, signal.aborted ? "ACCOUNT_TIMEOUT" : "INVALID_ACCOUNT_RESPONSE");
        return { type: "error", status: known.status, value: { code: known.code } };
      }, () => left.abort());
    }
    if (response.status !== 204 && !/^application\/json(?:\s*;.*)?$/i.test(response.headers.get("content-type") ?? "")) {
      await response.body?.cancel();
      throw new AccountHttpError(502, "INVALID_ACCOUNT_RESPONSE");
    }
    if (!response.ok) {
      let errorPayload: unknown;
      try { errorPayload = JSON.parse(await readLimitedBody(response.body, 16384, response.headers.get("content-length"))); }
      catch { throw new AccountHttpError(502, "INVALID_ACCOUNT_RESPONSE"); }
      const upstreamError = backendErrorResponseSchema.safeParse(errorPayload);
      if (!upstreamError.success || upstreamError.data.error.request_id !== requestId) throw new AccountHttpError(502, "INVALID_ACCOUNT_RESPONSE");
      if (response.status === 401) {
        if (upstreamError.data.error.code === "LOGIN_REQUIRED") throw new AccountHttpError(401, "AUTH_REQUIRED");
        if (upstreamError.data.error.code === "INVALID_API_KEY") throw new AccountHttpError(503, "UPSTREAM_CONFIGURATION_ERROR");
        throw new AccountHttpError(502, "INVALID_ACCOUNT_RESPONSE");
      }
      const planCode = planErrorCodeSchema.safeParse(upstreamError.data.error.code);
      if (path.startsWith("/account/plans") && planCode.success && [404, 409, 503].includes(response.status)) throw new AccountHttpError(response.status, planCode.data);
      const status = [401, 403, 404, 409, 422, 429].includes(response.status) ? response.status : 503;
      throw new AccountHttpError(status, status === 409 ? "STATE_CONFLICT" : "ACCOUNT_REQUEST_FAILED");
    }
    if (!output) {
      await response.body?.cancel();
      if (response.status !== 204) throw new AccountHttpError(502, "INVALID_ACCOUNT_RESPONSE");
      return new Response(null, { status: 204, headers: privateHeaders });
    }
    let raw: unknown;
    try { raw = JSON.parse(await readLimitedBody(response.body, 8 * 1024 * 1024, response.headers.get("content-length"))); }
    catch { throw new AccountHttpError(502, "INVALID_ACCOUNT_RESPONSE"); }
    return Response.json(checked(raw), { status: response.status, headers: privateHeaders });
  });
}

export async function accountId(params: Promise<{ id: string }>): Promise<string> {
  const id = z.uuid().safeParse((await params).id);
  if (!id.success) throw new AccountHttpError(404, "NOT_FOUND");
  return id.data;
}
