import { describe, expect, it, vi, beforeEach } from "vitest";
import { assertSameOrigin, accountBody, accountBoundary, limitAttempts } from "@/server/account/http";
import { z } from "zod";

const verifiedToken = vi.hoisted(() => vi.fn());
vi.mock("@/server/account/auth", () => ({ verifiedAccountToken: verifiedToken }));
vi.mock("@/server/env/backend-env", () => ({ readBackendEnv: () => ({ baseUrl: "https://internal.example", apiKey: "server-secret" }) }));
import { accountRoute } from "@/server/account/backend";

describe("private account boundary", () => {
  beforeEach(() => { vi.restoreAllMocks(); verifiedToken.mockResolvedValue("verified-token"); });
  it("rejects absent and cross-origin mutation origins", () => {
    expect(() => assertSameOrigin(new Request("https://roamora.test/api/auth"))).toThrow();
    expect(() => assertSameOrigin(new Request("https://roamora.test/api/auth", { headers: { Origin: "https://attacker.test" } }))).toThrow();
    expect(() => assertSameOrigin(new Request("https://roamora.test/api/auth", { headers: { Origin: "https://roamora.test", "Sec-Fetch-Site": "cross-site" } }))).toThrow();
  });
  it("accepts exact same-origin mutations", () => {
    expect(() => assertSameOrigin(new Request("https://roamora.test/api/auth", { headers: { Origin: "https://roamora.test" } }))).not.toThrow();
  });
  it("compares with the public address behind a proxy that ends TLS", () => {
    const send = (origin: string) => () => assertSameOrigin(new Request("http://localhost:3000/api/auth", { headers: { Origin: origin, Host: "localhost:3000", "X-Forwarded-Host": "roamora.test", "X-Forwarded-Proto": "https" } }));
    expect(send("https://roamora.test")).not.toThrow();
    for (const origin of ["http://roamora.test", "http://localhost:3000", "https://attacker.test", "null"]) expect(send(origin)).toThrow();
  });
  it("stops password guessing for one email address without blocking others", () => {
    vi.useFakeTimers();
    for (let count = 0; count < 10; count++) limitAttempts("victim@example.org");
    expect(() => limitAttempts("Victim@example.org")).toThrow("TOO_MANY_ATTEMPTS");
    expect(() => limitAttempts("other@example.org")).not.toThrow();
    vi.advanceTimersByTime(10 * 60 * 1000);
    expect(() => limitAttempts("victim@example.org")).not.toThrow();
    vi.useRealTimers();
  });
  it("rejects oversized requests before parsing and never exposes exceptions", async () => {
    const response = await accountBoundary(async () => { await accountBody(new Request("https://roamora.test", { method: "POST", headers: { "Content-Type": "application/json", "Content-Length": "16385" }, body: "{}" }), z.object({})); return new Response(); });
    expect(response.status).toBe(413);
    expect(response.headers.get("Cache-Control")).toContain("no-store");
    const safe = await accountBoundary(async () => { throw new Error("secret stack trace"); });
    expect(await safe.text()).not.toContain("secret");
  });
  it("never contacts upstream without a verified user", async () => {
    verifiedToken.mockResolvedValue(null);
    const fetchMock = vi.spyOn(globalThis, "fetch");
    const response = await accountRoute("GET", "/account/conversations", null, z.object({ items: z.array(z.string()) }))(new Request("https://roamora.test/api/account/conversations"));
    expect(response.status).toBe(401); expect(fetchMock).not.toHaveBeenCalled();
  });
  it("does not forward browser authorization or cookies and validates output", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json({ items: ["saved"] }));
    const response = await accountRoute("GET", "/account/conversations", null, z.object({ items: z.array(z.string()) }).strict())(new Request("https://roamora.test/api/account/conversations", { headers: { Authorization: "Bearer attacker", Cookie: "private=cookie" } }));
    expect(response.status).toBe(200);
    const init = fetchMock.mock.calls[0]?.[1];
    expect(init?.headers).toMatchObject({ Authorization: "Bearer verified-token", "X-API-Key": "server-secret" });
    expect(JSON.stringify(init?.headers)).not.toContain("attacker");
    expect(JSON.stringify(init?.headers)).not.toContain("cookie");
    expect(response.headers.get("Cache-Control")).toContain("no-store");
  });
  it("rejects unexpected response fields instead of exposing upstream content", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json({ items: [], secret: "internal" }));
    const response = await accountRoute("GET", "/account/trips", null, z.object({ items: z.array(z.string()) }).strict())(new Request("https://roamora.test/api/account/trips"));
    expect(response.status).toBe(502); expect(await response.text()).not.toContain("internal");
  });

  it.each([["LOGIN_REQUIRED", 401], ["INVALID_API_KEY", 503], ["UNKNOWN_AUTH_FAILURE", 502]])("maps upstream auth code %s to safe status %s", async (code, status) => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => {
      const headers = new Headers(init?.headers);
      return Response.json({ error: { code, message: "private upstream detail", request_id: headers.get("X-Request-ID") } }, { status: 401 });
    });
    const response = await accountRoute("GET", "/account/conversations", null, z.object({ items: z.array(z.string()) }))(new Request("https://roamora.test/api/account/conversations"));
    expect(response.status).toBe(status); expect(await response.text()).not.toContain("private upstream detail");
  });

  it("rejects malformed upstream errors rather than treating them as expired identity", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json({ message: "secret" }, { status: 401 }));
    const response = await accountRoute("GET", "/account/conversations", null, z.object({ items: z.array(z.string()) }))(new Request("https://roamora.test/api/account/conversations"));
    expect(response.status).toBe(502); expect(await response.text()).not.toContain("secret");
  });
});
