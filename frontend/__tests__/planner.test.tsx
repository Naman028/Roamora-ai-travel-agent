import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import detail from "./fixtures/plan-detail.json";
import { planDetailSchema, type AssistantReply } from "@/features/planner/contracts";
import { AnswerText } from "@/features/answers/text";
import { Planner as PlannerView } from "@/features/planner/planner";
import { usePlanner } from "@/features/planner/use-planner";

const plan = planDetailSchema.parse(detail);
const { id, title, destination, start_date, days, version, created_at, updated_at } = plan;
const summary = { id, title, destination, start_date, days, version, created_at, updated_at };
const path = `/api/account/plans/${id}`;
const [museum, , dinner] = plan.itinerary.days[0].stops;
type Call = { url: string; method: string; body: Record<string, unknown> | null };
type Handler = (call: Call) => Response | undefined | Promise<Response | undefined>;
const failed = (status: number, code: string) => Response.json({ error: { code, message: "x" } }, { status });
let calls: Call[];

function Planner({ onSignedOut }: { onSignedOut: () => void }) {
  return <PlannerView planner={usePlanner(onSignedOut)} onSignedOut={onSignedOut} />;
}

function serve(handler: Handler = () => undefined) {
  calls = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const call: Call = { url: String(input), method: init?.method ?? "GET", body: typeof init?.body === "string" ? JSON.parse(init.body) : null };
    calls.push(call);
    const answer = await handler(call);
    if (answer) return answer;
    if (call.url === "/api/account/plans" && call.method === "GET") return Response.json({ items: [summary] });
    return Response.json(detail);
  });
}
const operations = () => calls.filter((call) => call.url.endsWith("/operations"));
async function openPlan(onSignedOut = vi.fn()) {
  render(<Planner onSignedOut={onSignedOut} />);
  fireEvent.click(await screen.findByRole("button", { name: `Open day plan ${title}` }));
  await screen.findByRole("heading", { name: title });
}
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole("button", { name }));

describe("day planner", () => {
  beforeEach(() => { vi.restoreAllMocks(); });

  it("marks sample data and shows unknown values as not known", async () => {
    serve(); await openPlan();
    expect(screen.getByText(/This plan contains invented places/)).toBeVisible();
    const day = screen.getByRole("region", { name: /Day 1/ });
    const restaurant = within(day).getByRole("article", { name: "Sample restaurant 1" });
    expect(within(restaurant).getByText("Sample data", { selector: ".planner-tag" })).toBeVisible();
    expect(within(restaurant).getAllByText("Not known")).toHaveLength(2);
    expect(within(day).getByText("Travel time: Not known")).toBeVisible();
    expect(screen.getByText("Weather: Not known")).toBeVisible();
    expect(screen.getByText("Free meal time")).toBeVisible();
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
    expect(screen.queryByText(/OpenStreetMap contributors/)).not.toBeInTheDocument();
  });

  it("shows picture credit, map credit and the weather source for live data", async () => {
    const live = { name: "OpenStreetMap", origin: "live", url: "https://www.openstreetmap.org/node/1", licence: "ODbL", retrieved_at: null };
    const [first, ...rest] = detail.itinerary.days;
    const picture = { url: "https://pictures.example/1.jpg", alt: "Front of the museum", credit: "A. Author", licence: "CC BY 4.0", source_url: "https://pictures.example/1" };
    const day = { ...first, weather: { ...first.weather, source: { ...live, name: "OpenWeather", url: "https://openweathermap.org/" } }, stops: [{ ...first.stops[0], place: { ...first.stops[0].place, source: live, picture } }] };
    serve((call) => call.url === path ? Response.json({ ...detail, itinerary: { ...detail.itinerary, days: [day, ...rest] } }) : undefined);
    await openPlan();
    expect(screen.getByRole("img", { name: "Front of the museum" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /A. Author/ })).toHaveAttribute("href", picture.source_url);
    expect(screen.getByText(/CC BY 4.0/)).toBeVisible();
    expect(screen.getByRole("link", { name: /OpenStreetMap contributors/ })).toHaveAttribute("href", "https://www.openstreetmap.org/copyright");
    expect(screen.getByRole("link", { name: /OpenWeather/ })).toBeVisible();
  });

  it("moves focus to the plan when it opens, and back to the section when it closes", async () => {
    serve(); render(<Planner onSignedOut={vi.fn()} />);
    const opener = await screen.findByRole("button", { name: `Open day plan ${title}` });
    opener.focus(); fireEvent.click(opener);
    expect(await screen.findByRole("heading", { name: title })).toHaveFocus();
    await waitFor(() => expect(screen.getByRole("button", { name: "Close plan" })).not.toHaveAttribute("aria-disabled"));
    screen.getByRole("button", { name: "Close plan" }).focus();
    press("Close plan");
    expect(screen.getByRole("heading", { name: "Day plans" })).toHaveFocus();
    await screen.findByRole("button", { name: `Open day plan ${title}` });
  });

  it("sends the new order, and leaves locked stops alone", async () => {
    serve(); await openPlan();
    press("Move Sample museum 1 down");
    await waitFor(() => expect(operations()).toHaveLength(1));
    const ids = plan.itinerary.days[0].stops.map((stop) => stop.id);
    expect(operations()[0].body).toMatchObject({ expected_version: 3, operation: { op: "reorder", day: 0, stop_ids: [ids[1], ids[0], ids[2]] } });
    await screen.findByText(/Saved as version/);
    press("Remove Dinner with friends");
    expect(operations()).toHaveLength(1);
    press("Unlock Dinner with friends");
    await waitFor(() => expect(operations()[1].body).toMatchObject({ operation: { op: "set_lock", stop_id: dinner.id, locked: false } }));
  });

  it("sends only edited fields, and null for an emptied cost", async () => {
    serve(); await openPlan();
    press("Edit Sample museum 1");
    const form = screen.getByRole("form", { name: "Edit Sample museum 1" });
    expect(within(form).getByText(/recalculates the cost/)).toBeVisible();
    fireEvent.change(within(form).getByLabelText(/^Cost/), { target: { value: "" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save stop" }));
    await waitFor(() => expect(operations()[0].body?.operation).toEqual({ op: "edit", stop_id: museum.id, cost_cents: null }));
  });

  it("runs one request at a time and retries an unconfirmed change with the same operation ID", async () => {
    let fail = true;
    let release = () => {};
    const gate = new Promise<void>((resolve) => { release = resolve; });
    serve(async (call) => {
      if (!call.url.endsWith("/operations")) return undefined;
      if (!fail) return Response.json({ ...detail, version: 4 });
      await gate; return failed(504, "ACCOUNT_TIMEOUT");
    });
    await openPlan();
    press("Undo"); press("Undo"); press("Remove Sample museum 1");
    expect(operations()).toHaveLength(1);
    await act(async () => release());
    expect(await screen.findByRole("alert")).toHaveTextContent("not certain that the change was saved");
    fail = false;
    press("Try again");
    await screen.findByText(/Saved as version 4/);
    expect(operations()).toHaveLength(2);
    expect(operations()[1].body).toEqual(operations()[0].body);
  });

  it("offers to load the plan again after a conflict, and says why a refused change failed", async () => {
    let code = "VERSION_CONFLICT";
    serve((call) => call.url.endsWith("/operations") ? failed(409, code) : undefined);
    await openPlan();
    press("Remove Sample museum 1");
    expect(await screen.findByRole("alert")).toHaveTextContent("changed somewhere else");
    expect(screen.queryByRole("button", { name: "Try again" })).not.toBeInTheDocument();
    press("Load the current plan");
    await screen.findByText(`${title} is open.`);
    code = "NO_TIME_LEFT";
    press("Remove Sample museum 1");
    expect(await screen.findByRole("alert")).toHaveTextContent("no free time");
    expect(screen.queryByRole("button", { name: "Load the current plan" })).not.toBeInTheDocument();
  });

  it("reports the end of the session", async () => {
    const onSignedOut = vi.fn();
    serve((call) => call.url === path ? failed(401, "AUTH_REQUIRED") : undefined);
    render(<Planner onSignedOut={onSignedOut} />);
    fireEvent.click(await screen.findByRole("button", { name: `Open day plan ${title}` }));
    await waitFor(() => expect(onSignedOut).toHaveBeenCalledTimes(1));
  });

  it("creates a plan once, also when an unconfirmed creation is tried again", async () => {
    serve((call) => call.method === "POST" ? failed(504, "ACCOUNT_TIMEOUT") : undefined);
    render(<Planner onSignedOut={vi.fn()} />);
    fireEvent.change(await screen.findByLabelText("Destination"), { target: { value: " Berlin " } });
    fireEvent.change(screen.getByLabelText(/^Country code/), { target: { value: "de" } });
    fireEvent.change(screen.getByLabelText("Start date"), { target: { value: "2027-04-09" } });
    fireEvent.change(screen.getByLabelText(/^Total budget/), { target: { value: "500.50" } });
    fireEvent.click(screen.getByLabelText("Museums"));
    press("Create day plan");
    expect(await screen.findByRole("alert")).toHaveTextContent("not certain that the plan was created");
    expect(calls.find((call) => call.method === "POST")?.body).toEqual({
      operation_id: expect.any(String),
      title: "Berlin", destination: "Berlin", country: "DE", start_date: "2027-04-09", days: 3, budget: { total_cents: 50050, areas: {} },
      preferences: { travellers: 1, pace: "normal", interests: ["museum"], avoid: [], day_start: 540, day_end: 1260, mode: "transit" },
    });
    press("Try again");
    await waitFor(() => expect(calls.filter((call) => call.method === "POST")).toHaveLength(2));
    const [first, second] = calls.filter((call) => call.method === "POST");
    expect(second.body).toEqual(first.body);
    expect(screen.getByLabelText("Destination")).toHaveValue(" Berlin ");
  });

  it("checks the budget before sending it", async () => {
    serve(); await openPlan();
    press("Change budget");
    const form = screen.getByRole("form", { name: "Change budget" });
    fireEvent.change(within(form).getByLabelText("Total in euros"), { target: { value: "10" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save budget" }));
    expect(screen.getByRole("alert")).toHaveTextContent("more than the total");
    expect(operations()).toHaveLength(0);
    fireEvent.change(within(form).getByLabelText("Total in euros"), { target: { value: "" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save budget" }));
    await waitFor(() => expect(operations()[0].body?.operation).toEqual({ op: "set_budget", budget: { total_cents: null, areas: { food: 5000 } } }));
  });

  it("applies a suggestion exactly as offered", async () => {
    const operation = { op: "set_rest", day: 1, rest: "full" };
    serve((call) => call.url.endsWith("/suggestions")
      ? Response.json({ items: [{ code: "add_rest_day", operation, recommended: true, place: null, cost_change_cents: null, travel_change_minutes: -20, reasons: ["lighter_day"] }], notices: [] }) : undefined);
    await openPlan();
    press("Show suggestions");
    expect(await screen.findByText("Recommended")).toBeVisible();
    expect(screen.getByText("Why: makes the day lighter.")).toBeVisible();
    expect(screen.getByText(/Cost change: Not known/)).toBeVisible();
    press("Apply: Make day 2 a rest day");
    await waitFor(() => expect(operations()[0].body?.operation).toEqual(operation));
  });
});

describe("assistant panel", () => {
  beforeEach(() => { vi.restoreAllMocks(); });
  async function ask(reply: AssistantReply | Response, others: Handler = () => undefined) {
    serve((call) => call.url.endsWith("/assistant") ? reply instanceof Response ? reply : Response.json(reply) : others(call));
    await openPlan();
    fireEvent.change(screen.getByLabelText("Ask or change your plan"), { target: { value: "Please help" } });
    press("Send");
    await waitFor(() => expect(calls.some((call) => call.url.endsWith("/assistant"))).toBe(true));
  }
  it("lets a call for help through while a slow answer is on its way, and keeps what is typed", async () => {
    let finish: (value: Response) => void = () => undefined;
    serve((call) => {
      if (!call.url.endsWith("/assistant")) return undefined;
      const { message } = call.body as unknown as { message: string };
      return message === "Will it rain?" ? new Promise<Response>((resolve) => { finish = resolve; }) : Response.json({ kind: "emergency", message: "Call for help now.", operation: null });
    });
    await openPlan();
    const field = screen.getByLabelText("Ask or change your plan");
    fireEvent.change(field, { target: { value: "Will it rain?" } });
    press("Send"); press("Send");
    fireEvent.change(field, { target: { value: "She is not breathing" } });
    press("Send");
    expect(await screen.findByRole("alert")).toHaveTextContent("Call for help now.");
    expect(calls.filter((call) => call.url.endsWith("/assistant"))).toHaveLength(2);
    fireEvent.change(field, { target: { value: "half typed" } });
    finish(Response.json({ kind: "answer", message: "No rain.", operation: null }));
    expect(await screen.findByText("No rain.")).toBeVisible();
    expect(field).toHaveValue("half typed");
    expect(screen.getByRole("alert")).toHaveTextContent("Call for help now.");
  });

  const proposal: AssistantReply = { kind: "proposal", message: "I can remove it.", operation: { op: "remove", stop_id: museum.id }, language: "en", facts: [] };
  const preview = { ...detail, changes: [{ change: "removed", stop_id: museum.id, title: museum.title, from_day: 0, to_day: null, from_start: 600, to_start: null }], budget_summary: { ...detail.budget_summary, planned_cents: 6000 } };

  it("previews a proposal and changes nothing before Apply", async () => {
    await ask(proposal, (call) => call.url.endsWith("/preview") ? Response.json(preview) : call.url.endsWith("/operations") ? Response.json({ ...preview, version: 4 }) : undefined);
    expect(await screen.findByText("Proposed change: Remove Sample museum 1")).toBeVisible();
    expect(screen.getByText("Removed Sample museum 1 (day 1, 10:00)")).toBeVisible();
    expect(screen.getByText("Planned cost: €84.00 now, €60.00 after.")).toBeVisible();
    expect(operations()).toHaveLength(0);
    press("Apply");
    expect(await screen.findByText("Applied.")).toBeVisible();
    expect(operations()).toHaveLength(1);
    expect(operations()[0].body).toMatchObject({ expected_version: 3, operation: proposal.operation });
  });
  it("discards a proposal, and does not offer one that is out of date or cannot be previewed", async () => {
    await ask(proposal, (call) => call.url.endsWith("/preview") ? Response.json(preview) : call.url.endsWith("/operations") ? Response.json({ ...detail, version: 4 }) : undefined);
    await screen.findByRole("button", { name: "Apply" });
    press("Undo");
    expect(await screen.findByText(/plan has changed since this proposal/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Apply" })).not.toBeInTheDocument();
    press("Discard");
    expect(screen.getByText("Discarded.")).toBeVisible();
  });
  it("explains a proposal that cannot be previewed", async () => {
    await ask(proposal, (call) => call.url.endsWith("/preview") ? failed(409, "STOP_LOCKED") : undefined);
    expect(await screen.findByText(/This stop is locked/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Apply" })).not.toBeInTheDocument();
  });
  it("shows a checked fact in the language of the answer and changes nothing in the plan", async () => {
    await ask({ kind: "answer", message: "Der Notruf ist 112.", operation: null, language: "de", facts: [{ topic: "emergency", text: "Der Notruf ist 112.", source: "Sample Office", url: "https://example.org/112", checked_on: "2026-12-01" }] });
    expect(await screen.findByRole("heading", { name: "Geprüfte Reisefakten" })).toBeVisible();
    expect(screen.getAllByText("Der Notruf ist 112.")).toHaveLength(1);
    expect(operations()).toHaveLength(0);
  });
  it("shows an emergency at once as an alert", async () => {
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    await ask({ kind: "emergency", message: "Call 112 now.\nStay on the line.", operation: null, language: "en", facts: [] });
    expect(await screen.findByRole("alert")).toHaveTextContent("Call 112 now.");
    for (const value of ["a", "ab", "abc"]) fireEvent.change(screen.getByLabelText("Ask or change your plan"), { target: { value } });
    expect(scroll).toHaveBeenCalledOnce();
    Reflect.deleteProperty(Element.prototype, "scrollIntoView");
    expect(screen.queryByRole("button", { name: "Apply" })).not.toBeInTheDocument();
  });
  it("stays out of the way when it is unavailable", async () => {
    await ask(failed(503, "ACCOUNT_UNAVAILABLE"));
    expect(await screen.findByText(/assistant does not answer right now/)).toBeVisible();
    expect(screen.getByLabelText("Ask or change your plan")).toHaveValue("Please help");
    press("Undo");
    await waitFor(() => expect(operations()).toHaveLength(1));
  });
  it("turns only https addresses into links and never renders markup", () => {
    const { container } = render(<AnswerText text={"See https://example.org/a?b=1.\nNot http://example.org or javascript:alert(1) <img src=x>"} />);
    const links = screen.getAllByRole("link");
    expect(links).toHaveLength(1);
    expect(links[0]).toHaveAttribute("href", "https://example.org/a?b=1");
    expect(links[0].getAttribute("rel")).toContain("noopener");
    expect(container.querySelector("img")).toBeNull();
    expect(container.textContent).toContain("\nNot http://example.org");
  });
});
