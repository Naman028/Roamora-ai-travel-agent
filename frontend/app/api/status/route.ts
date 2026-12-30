import { z } from "zod";
import { readBackendEnv } from "@/server/env/backend-env";

const readySchema = z.object({ status: z.literal("ready") });

/** The page may say "Online" only when the backend itself reports that it can answer. */
export async function GET(): Promise<Response> {
  let online = false;
  try {
    const response = await fetch(`${readBackendEnv().baseUrl}/ready`, { cache: "no-store", redirect: "error", signal: AbortSignal.timeout(5000) });
    online = response.ok && readySchema.safeParse(await response.json()).success;
  } catch { /* Not reachable or not configured: not online. */ }
  return Response.json({ online }, { headers: { "Cache-Control": "no-store" } });
}
