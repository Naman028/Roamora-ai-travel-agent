import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { mockOutside } from "./outside";

const conversationId = "10000000-0000-4000-8000-000000000001";
const userMessageId = "10000000-0000-4000-8000-000000000002";
const assistantMessageId = "10000000-0000-4000-8000-000000000003";
const tripId = "10000000-0000-4000-8000-000000000004";
const versionId = "10000000-0000-4000-8000-000000000005";
const created = "2026-10-14T10:00:00Z";
const summary = { id: conversationId, title: "Berlin weekend", revision: 1, created_at: created, updated_at: created };
const snapshot = {
  session_id: "account-test", selected_model: "fine_tuned", adapter_loaded: true,
  parse_success: true, fallback_used: false, retry_used: false,
  assistant_message: "Draft: visit a museum. Confirm opening hours before travel.",
  dashboard_payload: { schema_version: "travel_dashboard_v1", intent: "itinerary_generation", itinerary: [{ day: 1, activity: "Museum visit" }] },
};
const userMessage = { id: userMessageId, role: "user", content: "Plan a weekend in Berlin", model_variant: "fine_tuned", response: null, created_at: created };
const assistantMessage = { id: assistantMessageId, role: "assistant", content: snapshot.assistant_message, model_variant: "fine_tuned", response: snapshot, created_at: created };

// These tests exercise browser behavior with contract fixtures, not real Supabase
// sessions or PostgreSQL durability. Those remain separate acceptance gates.
test("login is keyboard accessible and registration awaits email confirmation", async ({ page }) => {
  let sent: unknown = null;
  await page.route("**/api/auth", (route) => { sent = route.request().postDataJSON(); return route.fulfill({ json: { confirmation_required: true } }); });
  await page.goto("/login");
  await expect(page.getByRole("heading", { name: "Welcome back" })).toBeVisible();
  await page.getByRole("button", { name: "Create an account" }).click();
  const create = page.getByRole("button", { name: "Create account", exact: true });
  await create.click();
  await expect(page.getByLabel("First name")).toBeFocused();
  await expect(page.getByLabel("First name")).toHaveAccessibleDescription("Enter your first name.");
  await page.getByLabel("First name").fill("Test");
  await page.getByLabel("Last name (optional)").fill("Traveller");
  await page.getByLabel("Email", { exact: true }).fill("someone@example.test");
  const password = page.getByLabel("Password", { exact: true });
  await password.fill("Password1234");
  await page.getByLabel("Repeat password", { exact: true }).fill("Password1234");
  await create.click();
  await expect(password).toBeFocused();
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  await password.fill("lamp river seven coat");
  await create.click();
  await expect(page.getByText("The two passwords are not the same.")).toBeVisible();
  expect(sent).toBeNull();
  await page.getByLabel("Repeat password", { exact: true }).fill("lamp river seven coat");
  await page.getByRole("button", { name: "Show password", exact: true }).click();
  await expect(password).toHaveAttribute("type", "text");
  await password.press("Enter");
  await expect(page.getByRole("heading", { name: "Check your inbox" })).toBeVisible();
  expect(sent).toEqual({ action: "register", name: "Test Traveller", email: "someone@example.test", password: "lamp river seven coat" });
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
});

test("restores a saved draft and only announces a trip save after confirmation", async ({ page }) => {
  let saved = false;
  let rejectSave = true;
  const trip = { id: tripId, title: summary.title, version: 1, created_at: created, updated_at: created };
  await page.route("**/api/account/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path === "/api/account/conversations") return route.fulfill({ json: { items: [summary] } });
    if (path === `/api/account/conversations/${conversationId}`) return route.fulfill({ json: { ...summary, messages: [userMessage, assistantMessage] } });
    if (path === "/api/account/trips" && request.method() === "POST") {
      expect(request.postDataJSON()).toEqual({ title: summary.title, source_message_id: assistantMessageId });
      if (rejectSave) { rejectSave = false; return route.fulfill({ status: 503, json: { error: { code: "SAVE_UNAVAILABLE" } } }); }
      saved = true;
      return route.fulfill({ status: 201, json: trip });
    }
    if (path === "/api/account/trips") return route.fulfill({ json: { items: saved ? [trip] : [] } });
    if (path === `/api/account/trips/${tripId}`) return route.fulfill({ json: { ...trip, versions: [{ id: versionId, version: 1, source_message_id: assistantMessageId, snapshot, created_at: created }] } });
    return route.fulfill({ status: 404, json: {} });
  });
  await page.goto("/");
  await page.getByRole("button", { name: summary.title, exact: true }).click();
  await expect(page.getByText(snapshot.assistant_message, { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Save this trip" }).click();
  await expect(page.locator(".notice")).toContainText("could not be confirmed");
  await expect(page.locator(".notice")).not.toContainText("Trip draft saved");
  await page.reload();
  await page.getByRole("button", { name: summary.title, exact: true }).click();
  await page.getByRole("button", { name: "Save this trip" }).click();
  await expect(page.locator(".notice")).toContainText("Trip draft saved");
  await page.reload();
  await page.locator(".trip-card").click();
  await expect(page.getByRole("dialog", { name: summary.title })).toBeVisible();
  await expect(page.getByText(snapshot.assistant_message, { exact: true })).toBeVisible();
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
});

test("expired identity clears private content and narrow screens do not overflow", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.route("**/api/account/**", (route) => route.fulfill({ status: 401, json: { error: { code: "AUTH_REQUIRED" } } }));
  await page.goto("/workspace");
  await expect(page).toHaveURL("/");
  await expect(page.getByRole("link", { name: "Sign in", exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Recent chats" })).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
});

test("a session-change signal discards the previous workspace", async ({ page }) => {
  let signedIn = true;
  await page.route("**/api/account/**", (route) => {
    if (!signedIn) return route.fulfill({ status: 401, json: { error: { code: "AUTH_REQUIRED" } } });
    const path = new URL(route.request().url()).pathname;
    return route.fulfill({ json: { items: path.endsWith("conversations") ? [summary] : [] } });
  });
  await page.goto("/");
  await expect(page.getByRole("button", { name: summary.title, exact: true })).toBeVisible();
  signedIn = false;
  await page.evaluate(() => {
    const channel = new BroadcastChannel("roamora-auth");
    channel.postMessage("session-changed");
    channel.close();
  });
  await expect(page.getByRole("link", { name: "Sign in or register" })).toBeVisible();
  await expect(page.getByRole("button", { name: summary.title, exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Sign out", exact: true })).toHaveCount(0);
});

test("saved trips show a credited picture and chats are deleted after a question", async ({ page }) => {
  await mockOutside(page);
  let chats = [summary];
  const trip = { id: tripId, title: "Rome trip", destination: "Rome", version: 1, created_at: created, updated_at: created };
  await page.route("**/api/account/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    if (route.request().method() === "DELETE") { expect(path).toBe(`/api/account/conversations/${conversationId}`); chats = []; return route.fulfill({ status: 204 }); }
    return route.fulfill({ json: { items: path.endsWith("conversations") ? chats : path.endsWith("trips") ? [trip] : [] } });
  });
  await page.goto("/");
  const panel = page.getByTestId("saved-trips-panel");
  await expect(panel.locator(".trip-card__photo")).toBeVisible();
  await expect(panel.getByText("Sample Author, CC BY-SA 4.0")).toBeVisible();
  await page.getByRole("button", { name: "All chats" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: `Delete chat ${summary.title}` }).click();
  await expect(dialog.getByRole("button", { name: "Keep" })).toBeFocused();
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  await page.keyboard.press("Escape");
  await expect(dialog.getByRole("button", { name: `Delete chat ${summary.title}` })).toBeFocused();
  await dialog.getByRole("button", { name: "Trips", exact: true }).click();
  await expect(dialog.getByRole("button", { name: "Open trip Rome trip" })).toBeVisible();
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  await page.keyboard.press("Escape");
  await panel.getByRole("button", { name: `Delete chat ${summary.title}` }).click();
  await panel.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(panel.getByRole("button", { name: summary.title, exact: true })).toHaveCount(0);
});

test("a forgotten password is replaced with the link from the email", async ({ page }) => {
  const sent: unknown[] = [];
  await page.route("**/api/auth/password", (route) => {
    sent.push(route.request().postDataJSON());
    return sent.length === 2 ? route.fulfill({ status: 400, json: { error: { code: "LINK_INVALID" } } }) : route.fulfill({ status: 204 });
  });
  await page.goto("/login");
  await page.getByRole("button", { name: "Forgot password?" }).click();
  await page.getByLabel("Email", { exact: true }).fill("someone@example.test");
  await page.getByRole("button", { name: "Send link" }).click();
  await expect(page.getByRole("status")).toContainText("If someone@example.test has an account");

  await page.goto("/reset-password");
  await expect(page.getByText("This page needs the link from the email.", { exact: false })).toBeVisible();
  await page.goto("/reset-password#token_hash=one-time");
  const password = page.getByLabel("New password", { exact: true });
  await expect(password).toBeVisible();
  expect(page.url()).not.toContain("one-time");
  await password.fill("Password1234");
  await page.getByRole("button", { name: "Save new password" }).click();
  await expect(password).toBeFocused();
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  expect(sent).toHaveLength(1);
  await password.fill("lamp river seven coat");
  await page.getByLabel("Repeat password", { exact: true }).fill("lamp river seven coat");
  await page.getByRole("button", { name: "Save new password" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "expired or was already used" })).toBeVisible();
  await page.getByRole("button", { name: "Save new password" }).click();
  await expect(page.getByRole("heading", { name: "Password changed" })).toBeVisible();
  expect(sent).toEqual([{ email: "someone@example.test" }, { token: "one-time", password: "lamp river seven coat" }, { token: "one-time", password: "lamp river seven coat" }]);
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
});

test("injected scripts are blocked, and the privacy page says who gets data", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("console", (message) => { if (message.text().includes("Content Security Policy")) errors.push(message.text()); });
  const response = await page.goto("/privacy");
  expect(response?.headers()["content-security-policy"]).toContain("'nonce-");
  await expect(page.getByRole("heading", { name: "Privacy" })).toBeVisible();
  await expect(page.getByText("This is a test version.")).toBeVisible();
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  await page.getByRole("link", { name: "Back to Roamora" }).click();
  await expect(page.getByTestId("chat-panel")).toBeVisible();
  await page.goto("/login?link=used");
  await expect(page.getByText("This link was already used or has expired.", { exact: false })).toBeVisible();
  expect(errors).toEqual([]);
  await page.evaluate(() => { const image = document.createElement("img"); image.setAttribute("onerror", "document.title = 'injected'"); image.src = "/missing"; document.body.append(image); });
  await expect.poll(() => errors.length).toBeGreaterThan(0);
  await expect(page).not.toHaveTitle("injected");
});
