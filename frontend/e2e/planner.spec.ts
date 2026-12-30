import AxeBuilder from "@axe-core/playwright";
import { readFileSync } from "node:fs";
import path from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { mockOutside } from "./outside";
import { planDetailSchema } from "../features/planner/contracts";

// Browser behaviour with a mocked API. The real backend and its providers are tested elsewhere.
const detail = planDetailSchema.parse(JSON.parse(readFileSync(path.join(process.cwd(), "__tests__/fixtures/plan-detail.json"), "utf8")));
const { id, title, destination, start_date, days, created_at, updated_at } = detail;
const [museum] = detail.itinerary.days[0].stops;
const park = detail.itinerary.days[1].stops[0];
const planPath = `/api/account/plans/${id}`;
const place = { ...museum.place, id: "sample:9", name: "Sample viewpoint 1", category: "view", cost_cents: null };

async function mockApi(page: Page) {
  await mockOutside(page);
  let plan = detail;
  let created = false;
  const sent: { operation: { op: string } }[] = [];
  await page.route("**/api/account/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url()).pathname;
    if (url === "/api/account/plans" && request.method() === "POST") { created = true; plan = { ...plan, version: 1, versions: detail.versions.slice(0, 1), changes: [], can_undo: false }; return route.fulfill({ status: 201, json: plan }); }
    if (url === "/api/account/plans") return route.fulfill({ json: { items: created ? [{ id, title, destination, start_date, days, version: plan.version, created_at, updated_at }] : [] } });
    if (url === planPath) { created = true; return route.fulfill({ json: plan }); }
    if (url === `${planPath}/places`) return route.fulfill({ json: { items: [place], notices: [] } });
    if (url === `${planPath}/suggestions` || url.endsWith("/alternatives")) return route.fulfill({ json: { notices: [], items: [{
      code: "swap_for_rain", operation: { op: "replace", stop_id: park.id, place_id: place.id }, recommended: true, place, cost_change_cents: null, travel_change_minutes: -5, reasons: ["indoor", "close_by"] }] } });
    if (url === `${planPath}/assistant`) {
      const { message } = request.postDataJSON();
      return route.fulfill({ json: message.includes("smoke") ? { kind: "emergency", message: "Leave the building and call 112 now.", operation: null }
        : { kind: "proposal", message: "I can make day 2 a rest day.", operation: { op: "set_rest", day: 1, rest: "full" } } });
    }
    if (url === `${planPath}/preview`) return route.fulfill({ json: { ...plan, changes: [{ change: "removed", stop_id: park.id, title: park.title, from_day: 1, to_day: null, from_start: park.start, to_start: null }] } });
    if (url === `${planPath}/operations`) {
      const input = request.postDataJSON();
      sent.push(input);
      if (input.expected_version !== plan.version) return route.fulfill({ status: 409, json: { error: { code: "VERSION_CONFLICT", message: "x" } } });
      const version = plan.version + 1;
      plan = { ...plan, version, versions: [...plan.versions, { version, operation: input.operation.op, created_at: updated_at }] };
      if (input.operation.op === "reorder") plan = { ...plan, itinerary: { ...plan.itinerary, days: plan.itinerary.days.map((day, index) => index === input.operation.day
        ? { ...day, stops: input.operation.stop_ids.map((stopId: string) => day.stops.find((stop) => stop.id === stopId)) } : day) } };
      if (input.operation.op === "set_hotel") plan = { ...plan, itinerary: { ...plan.itinerary, hotel: input.operation.hotel }, legs: input.operation.hotel ? [{ day: 0, from_stop: null, to_stop: museum.id, distance_meters: 900, mode: "walk", options: [{ mode: "walk", minutes: 15 }] }] : [] };
      return route.fulfill({ json: plan });
    }
    return route.fulfill({ json: { items: [] } });
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Plan a trip day by day" }).first().click();
  return { sent, changeElsewhere: () => { plan = { ...plan, version: plan.version + 1 }; } };
}

async function createPlan(page: Page) {
  await expect(page.getByText("No day plans yet.", { exact: false })).toBeVisible();
  await page.getByLabel("Destination", { exact: true }).fill("Berlin");
  await page.getByLabel("Start date").fill("2027-04-09");
  await page.getByRole("button", { name: "Create day plan" }).click();
  await expect(page.getByRole("dialog").getByRole("heading", { name: title })).toBeVisible();
}
const noOverflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
const violations = async (page: Page) => (await new AxeBuilder({ page }).analyze()).violations;

test("creates a plan, changes it with the keyboard and keeps focus", async ({ page }) => {
  const { sent } = await mockApi(page);
  expect(await violations(page)).toEqual([]);
  await createPlan(page);
  await expect(page.getByText("This plan contains invented places", { exact: false })).toBeVisible();
  const down = page.getByRole("button", { name: `Move ${museum.title} down` });
  await down.focus();
  await page.keyboard.press("Enter");
  await expect.poll(() => sent.length).toBe(1);
  await expect(page.locator("#plan-day-1 article").nth(1)).toHaveAccessibleName(museum.title);
  await expect(down).toBeFocused();
});

test("adds a place, applies a suggestion and shows versions", async ({ page }) => {
  const { sent } = await mockApi(page);
  await createPlan(page);
  await page.getByRole("button", { name: "Choose a place for day 3" }).click();
  await page.getByLabel("Filter by name or area").fill("view");
  await page.getByRole("button", { name: `Add ${place.name} to day 3` }).click();
  await expect.poll(() => sent.at(-1)?.operation).toMatchObject({ op: "add", day: 2, place_id: place.id });
  await page.getByRole("button", { name: "Show suggestions" }).click();
  await expect(page.getByText("Why: indoors, close by.")).toBeVisible();
  await page.getByRole("button", { name: `Edit ${museum.title}` }).click();
  await page.getByText(/All versions/).click();
  await expect(page.getByRole("button", { name: "Restore version 1" })).toBeVisible();
  expect(await violations(page)).toEqual([]);
  await page.getByRole("button", { name: `Apply: Replace ${park.title}` }).click();
  await expect.poll(() => sent.at(-1)?.operation.op).toBe("replace");
});

test("a chosen hotel becomes the start of the day", async ({ page }) => {
  const hotel = { name: "Sample hotel", address: "1, Sample street", position: { latitude: 52.5, longitude: 13.4 }, link: null };
  const { sent } = await mockApi(page);
  await page.route("**/api/places/hotels", (route) => { expect(route.request().postDataJSON().query).toBe(""); return route.fulfill({ json: { hotels: [hotel] } }); });
  await createPlan(page);
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await page.getByRole("button", { name: /^Sample hotel/ }).click();
  await expect.poll(() => sent.at(-1)?.operation).toEqual({ op: "set_hotel", hotel });
  await expect(page.getByText("From your hotel")).toBeVisible();
  await expect(page.getByRole("button", { name: "Remove hotel" })).toBeVisible();
  expect(await violations(page)).toEqual([]);
});

test("offers to load the plan again after a change in another tab", async ({ page }) => {
  const { changeElsewhere } = await mockApi(page);
  await createPlan(page);
  changeElsewhere();
  await page.getByRole("button", { name: `Lock ${museum.title}` }).click();
  await expect(page.getByText("changed somewhere else", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "Load the current plan" }).click();
  await expect(page.getByText(`${title} is open.`)).toBeVisible();
});

test("assistant proposes, and shows an emergency prominently", async ({ page }) => {
  const { sent } = await mockApi(page);
  await createPlan(page);
  const question = page.getByLabel("Ask or change your plan");
  await question.fill("Make day 2 easier");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page.getByText("Proposed change: Make day 2 a rest day")).toBeVisible();
  expect(sent).toHaveLength(0);
  await question.fill("There is smoke in my hotel");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page.locator(".planner-emergency")).toBeInViewport();
  expect(await violations(page)).toEqual([]);
});

test("fits 360 pixels with touch-sized controls", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 });
  await mockApi(page);
  expect(await noOverflow(page)).toBe(true);
  await createPlan(page);
  await page.getByRole("button", { name: `Edit ${museum.title}` }).click();
  await page.getByRole("button", { name: "Add your own stop to day 1" }).click();
  await page.getByRole("button", { name: "Change budget" }).click();
  expect(await noOverflow(page)).toBe(true);
  const small = await page.locator(".planner button, .planner-daynav a, .planner select").evaluateAll((elements) =>
    elements.filter((element) => { const box = element.getBoundingClientRect(); return box.width < 44 || box.height < 44; }).map((element) => element.outerHTML.slice(0, 120)));
  expect(small).toEqual([]);
  expect(await violations(page)).toEqual([]);
});
