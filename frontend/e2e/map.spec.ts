import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { mockOutside } from "./outside";

test("a chat trip puts its known places on the map and names the others", async ({ page }) => {
  await mockOutside(page);
  await page.route("**/api/places", (route) => {
    expect(route.request().postDataJSON()).toEqual({ destination: "Rome", names: ["Colosseum", "Wine bar", "Pantheon"] });
    return route.fulfill({ json: { places: [{ name: "Colosseum", latitude: 41.8909, longitude: 12.4919 }, { name: "Pantheon", latitude: 41.8986, longitude: 12.4768 }] } });
  });
  await page.route("**/api/places/legs", (route) => {
    expect(route.request().postDataJSON().points).toHaveLength(2);
    return route.fulfill({ json: { legs: [{ distance_meters: 1980, mode: "transit", options: [{ mode: "walk", minutes: 30 }, { mode: "bike", minutes: 15 }, { mode: "transit", minutes: 20 }] }] } });
  });
  await page.route("**/api/chat", (route) => route.fulfill({ json: {
    session_id: "demo-user-1", selected_model: "fine_tuned", adapter_loaded: true, parse_success: true, fallback_used: false, retry_used: false, assistant_message: "Here is Rome.",
    dashboard_payload: { schema_version: "travel_dashboard_v1", intent: "itinerary_generation", trip_summary: { destination: "Rome", duration_days: 2 },
      itinerary: [{ day: 1, activity: "Colosseum" }, { day: 1, activity: "Wine bar" }, { day: 1, activity: "Pantheon" }] },
  } }));
  await page.goto("/");
  await page.getByRole("textbox", { name: "Ask Roamora about your travel idea" }).fill("Two days in Rome");
  await page.getByRole("button", { name: "Send travel idea" }).click();
  await page.getByRole("button", { name: "Route and travel options" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("img", { name: "Map of Rome with 2 places" })).toBeVisible();
  await expect(dialog.getByRole("listitem")).toHaveCount(3);
  await expect(dialog.getByRole("listitem").nth(1)).toContainText("Public transport 20 min");
  await expect(dialog.getByRole("listitem").nth(1)).toContainText("Bike 15 min");
  await expect(dialog.getByRole("link", { name: /Route/ })).toHaveAttribute("href", /travelmode=transit$/);
  await expect(dialog.getByText("Not found on the map: Wine bar.")).toBeVisible();
  await dialog.getByRole("button", { name: "Zoom in" }).click();
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
});
