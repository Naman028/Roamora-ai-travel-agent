import { describe, expect, it, vi, beforeEach } from "vitest";
import { assertSameOrigin, accountBody, accountBoundary, limitAttempts } from "@/server/account/http";
import { passwordRules } from "@/features/account/password";
import { z } from "zod";

const verifiedToken = vi.hoisted(() => vi.fn());
const signUp = vi.hoisted(() => vi.fn());
const recovery = vi.hoisted(() => ({ resetPasswordForEmail: vi.fn(), verifyOtp: vi.fn(), updateUser: vi.fn(), signOut: vi.fn() }));
vi.mock("@/server/account/auth", () => ({ verifiedAccountToken: verifiedToken, accountAuth: async () => ({ auth: { signUp, ...recovery } }) }));
vi.mock("@/server/env/backend-env", () => ({ readBackendEnv: () => ({ baseUrl: "https://internal.example", apiKey: "server-secret" }) }));
import { visitorId } from "@/server/backend/visitor";
import { accountRoute } from "@/server/account/backend";
import { POST as authRoute } from "@/app/api/auth/route";
import { POST as askForLink, PUT as setPassword } from "@/app/api/auth/password/route";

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
  it("knows which new passwords are easy to guess", () => {
    const person = { name: "Mira Sample", email: "travel.fan@example.org" };
    const good = (password: string) => passwordRules(password, person).every((rule) => rule.met);
    for (const weak of ["", "short-Xy7!", "aaaaaaaaaaaa", "Password1234", "P@ssw0rd2026!", "qwerty123456789", "abcabcabcabc", "hello-sample-99x", "my-travel-is-nice"]) expect(good(weak), weak).toBe(false);
    for (const strong of ["lamp river seven coat", "a-long-test-password", "gT7#kqLw92!z"]) expect(good(strong), strong).toBe(true);
  });
  it("refuses a weak password on the server too, and passes on a refusal by the sign-in service", async () => {
    const register = (password: string) => authRoute(new Request("https://roamora.test/api/auth", { method: "POST", headers: { Origin: "https://roamora.test", "Content-Type": "application/json" }, body: JSON.stringify({ action: "register", name: "Mira", email: "new@example.org", password }) }));
    const weak = await register("Password1234");
    expect([weak.status, (await weak.json()).error.code]).toEqual([422, "WEAK_PASSWORD"]);
    expect(signUp).not.toHaveBeenCalled();
    signUp.mockResolvedValueOnce({ data: {}, error: { status: 422, code: "weak_password" } }).mockResolvedValueOnce({ data: { session: null }, error: null });
    expect((await register("lamp river seven coat")).status).toBe(422);
    expect(await (await register("lamp river seven coat")).json()).toEqual({ confirmation_required: true });
    expect(signUp).toHaveBeenLastCalledWith({ email: "new@example.org", password: "lamp river seven coat", options: { data: { name: "Mira" } } });
  });
  it("never shows whether an address can get a reset link, and limits the mails", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const ask = (email: string, origin = "https://roamora.test") => askForLink(new Request("https://roamora.test/api/auth/password", { method: "POST", headers: { Origin: origin, "Content-Type": "application/json" }, body: JSON.stringify({ email }) }));
    recovery.resetPasswordForEmail.mockResolvedValue({ error: null });
    expect((await ask("known@example.org", "https://attacker.test")).status).toBe(403);
    expect(recovery.resetPasswordForEmail).not.toHaveBeenCalled();
    expect((await ask("known@example.org")).status).toBe(204);
    recovery.resetPasswordForEmail.mockResolvedValueOnce({ error: { status: 429, code: "over_email_send_rate_limit" } });
    expect((await ask("known@example.org")).status).toBe(204);
    recovery.resetPasswordForEmail.mockResolvedValueOnce({ error: { status: 500 } });
    expect((await ask("known@example.org")).status).toBe(503);
    expect((await ask("Known@example.org")).status).toBe(429);
    expect(() => limitAttempts("known@example.org")).not.toThrow();
  });
  it("sets a new password only with a valid link and then ends every session", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const set = async (password: string) => (await setPassword(new Request("https://roamora.test/api/auth/password", { method: "PUT", headers: { Origin: "https://roamora.test", "Content-Type": "application/json" }, body: JSON.stringify({ token: "one-time", password }) }))).status;
    recovery.signOut.mockResolvedValue({ error: null });
    expect(await set("Password1234")).toBe(422);
    expect(recovery.verifyOtp).not.toHaveBeenCalled();
    recovery.verifyOtp.mockResolvedValueOnce({ error: { status: 403, code: "otp_expired" } }).mockResolvedValue({ error: null });
    expect(await set("lamp river seven coat")).toBe(400);
    expect(recovery.updateUser).not.toHaveBeenCalled();
    recovery.updateUser.mockResolvedValueOnce({ error: { status: 422, code: "same_password" } }).mockResolvedValueOnce({ error: null });
    expect(await set("lamp river seven coat")).toBe(409);
    expect(recovery.signOut).toHaveBeenLastCalledWith({ scope: "local" });
    expect(await set("lamp river seven coat")).toBe(204);
    expect(recovery.verifyOtp).toHaveBeenLastCalledWith({ token_hash: "one-time", type: "recovery" });
    expect(recovery.signOut).toHaveBeenLastCalledWith({ scope: "global" });
  });
  it("tells visitors apart by the address the nearest proxy saw, and hides it", () => {
    const id = (forwarded?: string) => visitorId(new Request("https://roamora.test/", { headers: forwarded ? { "X-Forwarded-For": forwarded } : {} }));
    expect(id("203.0.113.5")).toMatch(/^[0-9a-f]{32}$/);
    expect(id("1.2.3.4, 203.0.113.5")).toBe(id("203.0.113.5"));
    expect(id("203.0.113.6")).not.toBe(id("203.0.113.5"));
    expect(id()).toMatch(/^[0-9a-f]{32}$/);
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
