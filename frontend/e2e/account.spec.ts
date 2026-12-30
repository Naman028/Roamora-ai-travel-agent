import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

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
  await page.route("**/api/auth", (route) => route.fulfill({ json: { confirmation_required: true } }));
  await page.goto("/login");
  await expect(page.getByRole("heading", { name: "Welcome back" })).toBeVisible();
  await page.getByRole("button", { name: "Create an account" }).click();
  await page.getByLabel("Email", { exact: true }).fill("traveler@example.test");
  await page.getByLabel("Password", { exact: true }).fill("a-long-test-password");
  await page.getByRole("button", { name: "Register", exact: true }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("status")).toContainText("Check your email");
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
  await page.goto("/workspace");
  await page.getByRole("button", { name: summary.title, exact: true }).click();
  await expect(page.getByText(snapshot.assistant_message, { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Save latest response as a new trip" }).click();
  await expect(page.getByRole("status")).toContainText("could not be confirmed");
  await expect(page.getByRole("status")).not.toContainText("Trip draft saved");
  await page.reload();
  await page.getByRole("button", { name: summary.title, exact: true }).click();
  await page.getByRole("button", { name: "Save latest response as a new trip" }).click();
  await expect(page.getByRole("status")).toContainText("Trip draft saved");
  await page.reload();
  await page.getByRole("button", { name: /Berlin weekend.*v1/ }).click();
  await page.getByText(/Version 1/).click();
  await expect(page.getByText(snapshot.assistant_message, { exact: true })).toBeVisible();
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
});

test("expired identity clears private content and narrow screens do not overflow", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.route("**/api/account/**", (route) => route.fulfill({ status: 401, json: { error: { code: "AUTH_REQUIRED" } } }));
  await page.goto("/workspace");
  await expect(page.getByRole("link", { name: "Sign in or register" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Conversation history" })).toHaveCount(0);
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
  await page.goto("/workspace");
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
