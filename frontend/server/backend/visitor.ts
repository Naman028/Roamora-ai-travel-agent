import "server-only";
import { createHash } from "node:crypto";

/** Tells visitors apart for the limits of the backend, without passing on their address. The last entry is the one that the
 * nearest proxy has seen; earlier ones can be invented by the visitor. Without a proxy only the common limits are certain. */
export function visitorId(request: Request): string {
  const address = request.headers.get("x-forwarded-for")?.split(",").at(-1)?.trim() || "unknown";
  return createHash("sha256").update(address).digest("hex").slice(0, 32);
}
