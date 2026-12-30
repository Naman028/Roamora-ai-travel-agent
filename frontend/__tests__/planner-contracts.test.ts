import { describe, expect, it, vi, beforeEach } from "vitest";
import detail from "./fixtures/plan-detail.json";
import { budgetSchema, operationInputSchema, planDetailSchema, planListSchema } from "@/features/planner/contracts";
import { hasSampleData, isMealGap, isOpenStreetMap, openingText, toCents } from "@/features/planner/format";

vi.mock("@/server/account/auth", () => ({ verifiedAccountToken: async () => "verified-token" }));
vi.mock("@/server/env/backend-env", () => ({ readBackendEnv: () => ({ baseUrl: "https://internal.example", apiKey: "server-secret" }) }));
import { accountRoute } from "@/server/account/backend";
import { GET as alternatives } from "@/app/api/account/plans/[id]/stops/[stopId]/alternatives/route";

const plan = planDetailSchema.parse(detail);
const operation = (value: unknown) => operationInputSchema.safeParse({ operation_id: plan.id, expected_version: 1, operation: value }).success;

describe("planner contracts", () => {
  it("reads the shared example without changing it and rejects unknown fields and broken invariants", () => {
    expect(planDetailSchema.parse(detail)).toEqual(detail);
    expect(planDetailSchema.safeParse({ ...detail, secret: 1 }).success).toBe(false);
    const days = detail.itinerary.days;
    expect(planDetailSchema.safeParse({ ...detail, itinerary: { ...detail.itinerary, days: [days[0], days[2]] } }).success).toBe(false);
    expect(planDetailSchema.safeParse({ ...detail, itinerary: { ...detail.itinerary, days: [days[0], { ...days[1], stops: days[0].stops }] } }).success).toBe(false);
    expect(budgetSchema.safeParse({ total_cents: 100, areas: { food: 101 } }).success).toBe(false);
  });
  it("keeps an explicit null, which clears a cost, apart from a field left out", () => {
    const input = { operation_id: plan.id, expected_version: 1, operation: { op: "edit", stop_id: plan.id, cost_cents: null } };
    expect(operationInputSchema.parse(input)).toEqual(input);
  });
  it("accepts one subject per added stop and a time for reservations", () => {
    expect(operation({ op: "add", day: 0, title: "Walk" })).toBe(true);
    expect(operation({ op: "add", day: 0, title: "Walk", place_id: "x" })).toBe(false);
    expect(operation({ op: "add", day: 0 })).toBe(false);
    expect(operation({ op: "add", day: 0, title: "Table", kind: "reservation" })).toBe(false);
    expect(operation({ op: "add", day: 14, title: "Walk" })).toBe(false);
  });
});

describe("planner texts", () => {
  it("tells unknown hours, closed days and open days apart", () => {
    const [museum, restaurant] = plan.itinerary.days[0].stops.map((stop) => stop.place);
    if (!museum || !restaurant) throw new Error("fixture");
    expect(openingText(restaurant, "2027-04-09")).toBe("Not known");
    expect(openingText(museum, "2027-04-09")).toBe("10:00–18:00");
    expect(openingText(museum, "2027-04-12")).toBe("Closed on this day");
  });
  it("detects sample data, meal gaps and map sources, and never reads an empty amount as zero", () => {
    expect(hasSampleData(plan)).toBe(true);
    const gap = plan.itinerary.days[1].stops[1];
    expect(isMealGap(gap)).toBe(true);
    expect(isMealGap({ ...gap, cost_cents: 0 })).toBe(false);
    expect(isOpenStreetMap({ name: "© OpenStreetMap contributors", origin: "live", url: null, licence: "ODbL", retrieved_at: null })).toBe(true);
    expect(isOpenStreetMap({ name: "OpenWeather", origin: "live", url: "https://openweathermap.org/", licence: "ODbL", retrieved_at: null })).toBe(false);
    expect(toCents("")).toBeNull();
    expect(toCents("19.99")).toBe(1999);
  });
});

describe("plan routes", () => {
  beforeEach(() => { vi.restoreAllMocks(); });
  const upstream = (code: string, status: number) => vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) =>
    Response.json({ error: { code, message: "private upstream detail", request_id: new Headers(init?.headers).get("X-Request-ID"), retryable: false, field_errors: [] } }, { status }));
  const call = (path: "/account/plans" | "/account/trips", query = "") => accountRoute("GET", path, null, planListSchema)(new Request(`https://roamora.test/api${path}${query}`));

  it.each([["VERSION_CONFLICT", 409], ["PLACE_NOT_FOUND", 404], ["PLACE_UNAVAILABLE", 503]])("passes on the plan code %s without its text", async (code, status) => {
    upstream(code, status);
    const response = await call("/account/plans");
    expect(response.status).toBe(status);
    const text = await response.text();
    expect(text).toContain(code); expect(text).not.toContain("private upstream detail");
  });
  it("keeps unknown codes and all other routes general", async () => {
    upstream("INTERNAL_THING", 409);
    expect(await (await call("/account/plans")).text()).toContain("STATE_CONFLICT");
    upstream("VERSION_CONFLICT", 409);
    expect(await (await call("/account/trips")).text()).toContain("STATE_CONFLICT");
  });
  it("forwards a valid offset and rejects any other query", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async () => Response.json({ items: [] }));
    expect((await call("/account/plans", "?offset=50")).status).toBe(200);
    expect(fetchMock.mock.calls[0]?.[0]).toBe("https://internal.example/account/plans?offset=50");
    expect((await call("/account/plans", "?owner=1")).status).toBe(422);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
  it("builds nested paths only from valid IDs", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async () => Response.json({ items: [], notices: [] }));
    const stopId = plan.itinerary.days[0].stops[0].id;
    const ask = (id: string) => alternatives(new Request("https://roamora.test/x"), { params: Promise.resolve({ id: plan.id, stopId: id }) });
    expect((await ask("../../data")).status).toBe(404);
    expect(fetchMock).not.toHaveBeenCalled();
    expect((await ask(stopId)).status).toBe(200);
    expect(fetchMock.mock.calls[0]?.[0]).toBe(`https://internal.example/account/plans/${plan.id}/stops/${stopId}/alternatives`);
  });
});
