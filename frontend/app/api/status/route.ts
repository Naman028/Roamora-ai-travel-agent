import { z } from "zod";
import { readBackendEnv } from "@/server/env/backend-env";

const readySchema = z.object({ status: z.literal("ready"), model_choice: z.boolean().default(false) });

/** The page may say "Online" only when the backend itself reports that it can answer. */
export async function GET(): Promise<Response> {
  let online = false, modelChoice = false;
  try {
    const response = await fetch(`${readBackendEnv().baseUrl}/ready`, { cache: "no-store", redirect: "error", signal: AbortSignal.timeout(5000) });
    const ready = readySchema.safeParse(await response.json());
    online = response.ok && ready.success;
    modelChoice = ready.data?.model_choice ?? false;
  } catch { /* Not reachable or not configured: not online. */ }
  return Response.json({ online, model_choice: modelChoice }, { headers: { "Cache-Control": "no-store" } });
}
