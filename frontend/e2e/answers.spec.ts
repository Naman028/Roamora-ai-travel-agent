import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { mockOutside } from "./outside";

const trip = { intent: "itinerary_generation", trip_summary: { destination: "Rome", duration_days: 2, budget: 500 },
  itinerary: [{ day: 1, time: "morning", activity: "Visit Colosseum free tour 10:00" }, { day: 2, time: "evening", activity: "Explore Trastevere" }] };

async function ask(page: Page, payload: object) {
  let asked = 0;
  await mockOutside(page);
  await page.route("**/api/places", (route) => route.fulfill({ json: { places: [{ name: "Colosseum", latitude: 41.89, longitude: 12.49 }, { name: "Trastevere", latitude: 41.89, longitude: 12.47 }] } }));
  await page.route("**/api/places/legs", (route) => route.fulfill({ json: { legs: [] } }));
  await page.route("**/api/chat", (route) => { asked += 1; return route.fulfill({ json: { session_id: "demo-user-1", selected_model: "fine_tuned", adapter_loaded: true, parse_success: true, fallback_used: false, retry_used: false,
    assistant_message: "Here is your answer.", dashboard_payload: { schema_version: "travel_dashboard_v1", ...payload } } }); });
  await page.goto("/");
  await page.getByRole("textbox", { name: "Ask Roamora about your travel idea" }).fill("Tell me");
  await page.getByRole("button", { name: "Send travel idea" }).click();
  await expect(page.getByText("Here is your answer.")).toBeVisible();
  return () => asked;
}

for (const colorScheme of ["light", "dark"] as const) {
  test(`trip cards work by keyboard on a phone in ${colorScheme} mode, without asking the model again`, async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 740 });
    await page.emulateMedia({ colorScheme });
    const asked = await ask(page, trip);
    await expect(page.getByText("Colosseum, Rome is a sample text.")).toBeVisible();
    await page.getByRole("button", { name: "Day 2" }).focus();
    await page.keyboard.press("Enter");
    await expect(page.getByText("Explore Trastevere")).toBeVisible();
    await expect(page.getByText("Visit Colosseum", { exact: true })).toBeHidden();
    await page.getByRole("slider", { name: "Total budget" }).focus();
    await page.keyboard.press("ArrowRight");
    await expect(page.getByText("€510", { exact: true })).toBeVisible();
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
    await page.getByRole("button", { name: "Plan again with €510" }).click();
    await expect(page.getByRole("textbox", { name: "Ask Roamora about your travel idea" })).toHaveValue("Plan a 2-day trip to Rome with a budget of EUR 510.");
    expect(asked()).toBe(1);
    await page.getByRole("button", { name: "Show on the map" }).click();
    await expect(page.getByRole("dialog").getByRole("button", { name: "Day 2", pressed: true })).toBeVisible();
  });
}

test("the day shows pictures of its places, without a second list of the same places", async ({ page }) => {
  await ask(page, trip);
  const day = page.locator(".answer-day");
  await expect(day.getByRole("listitem")).toHaveCount(1);
  await expect(day.locator("img")).toBeVisible();
  await page.getByTestId("chat-panel").getByRole("button", { name: "Day 2" }).click();
  await expect(day.locator("img")).toBeVisible();
  await expect(day.getByRole("link", { name: /^Wikipedia.*Trastevere/ })).toBeVisible();
  await expect(page.getByText("Colosseum, Rome is a sample text.")).toHaveCount(0);
});

test("a weather question gets the weather and nothing else", async ({ page }) => {
  await ask(page, { intent: "weather_query", weather: { data: { location: "Oslo", temperature: -2, description: "Light Snow" }, source: "live_api", status: "available",
    forecast: [{ date: "2026-12-31", low: -7, high: -2, rain_chance: 80, summary: "Light snow" }] } });
  await expect(page.getByRole("heading", { name: "Oslo" })).toBeVisible();
  await expect(page.getByText("-7° / -2°")).toBeVisible();
  await expect(page.getByRole("slider")).toHaveCount(0);
});
