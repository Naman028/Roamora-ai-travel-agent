import "server-only";
import type { z } from "zod";
import { accountBody, accountBoundary, AccountHttpError, assertSameOrigin } from "@/server/account/http";
import { readLimitedBody } from "@/server/backend/read-limited-body";
import { visitorId } from "@/server/backend/visitor";
import { readBackendEnv } from "@/server/env/backend-env";

/** Place search for the map. Needs no account, like the chat itself. */
export function placesRoute<T, R>(path: "locate" | "hotels" | "legs", input: z.ZodType<T>, output: z.ZodType<R>) {
  return (request: Request) => accountBoundary(async () => {
    assertSameOrigin(request);
    const body = await accountBody(request, input);
    const env = readBackendEnv();
    let response: Response;
    try {
      response = await fetch(`${env.baseUrl}/places/${path}`, {
        method: "POST", cache: "no-store", redirect: "error", signal: AbortSignal.any([request.signal, AbortSignal.timeout(55_000)]),
        headers: { "Content-Type": "application/json", Accept: "application/json", "X-API-Key": env.apiKey, "X-Visitor": visitorId(request) }, body: JSON.stringify(body),
      });
    } catch { throw new AccountHttpError(503, "PLACES_UNAVAILABLE"); }
    if (!response.ok) { await response.body?.cancel(); throw new AccountHttpError(response.status === 429 ? 429 : 503, "PLACES_UNAVAILABLE"); }
    let raw: unknown;
    try { raw = JSON.parse(await readLimitedBody(response.body, 65_536, response.headers.get("content-length"))); }
    catch { throw new AccountHttpError(502, "INVALID_PLACES_RESPONSE"); }
    const parsed = output.safeParse(raw);
    if (!parsed.success) throw new AccountHttpError(502, "INVALID_PLACES_RESPONSE");
    return Response.json(parsed.data, { headers: { "Cache-Control": "no-store" } });
  });
}
