"use client";
import { useEffect, useState } from "react";
import { z } from "zod";

export type ServiceStatus = "checking" | "online" | "offline";
const statusSchema = z.object({ online: z.boolean(), model_choice: z.boolean().default(false) });

/** `modelChoice`: whether the backend has two models to choose from. */
export function useServiceStatus(): { status: ServiceStatus; modelChoice: boolean } {
  const [state, setState] = useState<{ status: ServiceStatus; modelChoice: boolean }>({ status: "checking", modelChoice: false });
  useEffect(() => {
    let active = true;
    async function check() {
      let online = false, modelChoice = false;
      try {
        const response = await fetch("/api/status", { cache: "no-store", signal: AbortSignal.timeout(8000) });
        const seen = statusSchema.parse(await response.json());
        online = response.ok && seen.online;
        modelChoice = seen.model_choice;
      } catch { /* No answer counts as offline. */ }
      if (active) setState({ status: online ? "online" : "offline", modelChoice });
    }
    void check();
    const timer = setInterval(() => { if (document.visibilityState === "visible") void check(); }, 60_000);
    return () => { active = false; clearInterval(timer); };
  }, []);
  return state;
}
