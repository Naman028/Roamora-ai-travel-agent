"use client";
import { useEffect, useState } from "react";
import { z } from "zod";

export type ServiceStatus = "checking" | "online" | "offline";
const statusSchema = z.object({ online: z.boolean() });

export function useServiceStatus(): ServiceStatus {
  const [status, setStatus] = useState<ServiceStatus>("checking");
  useEffect(() => {
    let active = true;
    async function check() {
      let online = false;
      try {
        const response = await fetch("/api/status", { cache: "no-store", signal: AbortSignal.timeout(8000) });
        online = response.ok && statusSchema.parse(await response.json()).online;
      } catch { /* No answer counts as offline. */ }
      if (active) setStatus(online ? "online" : "offline");
    }
    void check();
    const timer = setInterval(() => { if (document.visibilityState === "visible") void check(); }, 60_000);
    return () => { active = false; clearInterval(timer); };
  }, []);
  return status;
}
