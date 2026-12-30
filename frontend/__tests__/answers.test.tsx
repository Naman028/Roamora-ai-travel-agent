import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { RichAnswer } from "@/features/answers/answer";
import { answerBlocks, remainingText, replyBlocks, secureLink, type Block } from "@/features/answers/blocks";
import { split } from "@/features/answers/budget-card";
import { LABEL_KEYS, LANGUAGES, words, type LabelKey } from "@/features/answers/labels";
import { lowest } from "@/features/answers/offer-cards";
import { placeName, tripDays, withoutClaims } from "@/features/answers/trip";
import { clothes } from "@/features/answers/weather-card";
import { dashboardPayloadSchema } from "@/features/chat/contracts/chat-contracts";
import { twoSentences, withoutPronunciation } from "@/features/pictures/use-pictures";
import { assistantReplySchema } from "@/features/planner/contracts";

const read = (value: object) => dashboardPayloadSchema.parse(value);
const live = (data: object[]) => ({ data, source: "live_api", status: "available" });
const types = (blocks: Block[]) => blocks.map((block) => block.type);
const only = <T extends Block["type"]>(blocks: Block[], type: T) => blocks.find((block): block is Extract<Block, { type: T }> => block.type === type);

const trip = read({
  intent: "itinerary_generation", trip_summary: { destination: "Rome", duration_days: 3, budget: 500 },
  itinerary: [
    { day: 2, time: "morning", activity: "Explore Vatican Museums ticket 14:00" }, { day: 1, time: "morning", activity: "Visit Colosseum free tour 10:00" },
    { day: 1, time: "evening", activity: "Dine in Trastevere area €15/trip" }, { day: 0, activity: "Not a day" },
  ],
  weather: { data: { location: "Rome", temperature: 12.9, description: "Broken Clouds", humidity: 73, wind_speed: 6 }, source: "live_api", status: "available" },
  local_events: live([{ name: "Concert", date: "2026-12-31 at 21:30:00" }]),
  budget_breakdown: { currency: "EUR", cost_details: { accommodation: { amount: 184, currency: "EUR", verified: true }, food: { amount: 90, currency: "EUR", verified: false } } },
  api_grounding: { warnings: ["No hotels were found."] },
});
const weather = read({ intent: "weather_query", weather: { data: { location: "Oslo", temperature: -1.8, description: "Light Snow", humidity: 75, wind_speed: 2.5 }, source: "live_api", status: "available",
  forecast: [{ date: "2026-12-31", low: -7, high: -2, rain_chance: 80, summary: "Light snow" }] } });
const fact = { topic: "tipping", text: "A tip of 5 to 10 percent is usual.", source: "Sample Tourist Office", url: "https://example.org/tips", checked_on: "2026-12-01" };
const facts = replyBlocks(assistantReplySchema.parse({ kind: "answer", message: "x", operation: null, language: "de", facts: [fact] }));

/** Wikipedia with one article for each title, except the ones named in `none`; `far` lies in another country. */
function wikipedia({ none = [], far = [] }: { none?: string[]; far?: string[] } = {}) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const query = new URL(String(input)).searchParams;
    const titles = (query.get("titles") ?? "").split("|");
    return Response.json({ query: { pages: titles.map((title) => query.get("prop") === "imageinfo"
      ? { title, imageinfo: [{ mime: "image/jpeg", thumburl: "https://thumb.wikimedia.org/x.jpg", descriptionurl: "https://commons.wikimedia.org/wiki/File:X.jpg", extmetadata: { Artist: { value: "Sample Author" }, LicenseShortName: { value: "CC BY 4.0" } } }] }
      : none.includes(title) ? { title } : { title, pageimage: "X.jpg", extract: `${title} is a sample.`, coordinates: [far.includes(title) ? { lat: 40.7, lon: -74 } : { lat: 41.9, lon: 12.5 }] }) } });
  });
}

beforeEach(() => { wikipedia(); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("which cards an answer gets", () => {
  it("shows the parts of a trip, but no events that nobody asked for", () => {
    expect(types(answerBlocks(trip))).toEqual(["destination", "trip", "itinerary", "budget", "unchecked"]);
  });
  it("shows only the card a simple question is about", () => {
    expect(types(answerBlocks(weather))).toEqual(["weather"]);
    expect(types(answerBlocks(read({ intent: "events_search", local_events: live([{ name: "Concert" }]) })))).toEqual(["events"]);
    expect(answerBlocks(read({ intent: "general_travel_chat" }))).toEqual([]);
  });
  it("shows no card when data is missing, empty, broken or only sample data", () => {
    const hotels = [{ name: "Hotel", price_per_night: 90, currency: "EUR" }];
    for (const value of [
      { intent: "weather_query" }, { intent: "weather_query", weather: null }, { intent: "weather_query", weather: { data: null, status: "available" } },
      { intent: "weather_query", weather: { data: { location: "Oslo" }, status: "available" } },
      { intent: "weather_query", weather: { data: { location: "Oslo", temperature: 3 }, status: "unavailable" } },
      { intent: "hotel_search", hotels: { data: hotels, source: "mock_api", status: "available" } }, { intent: "hotel_search", hotels: { data: hotels, source: "live_api", status: "unavailable" } },
      { intent: "hotel_search", hotels: live([{ name: "  " }]) }, { intent: "itinerary_generation", itinerary: [{ day: 1, activity: " " }] },
    ]) expect(answerBlocks(read(value))).toEqual([]);
  });
  it("shows a price only with a clear amount and currency", () => {
    const hotels = only(answerBlocks(read({ intent: "hotel_search", hotels: live([
      { name: "A", price_per_night: "92.50", currency: "EUR" }, { name: "B", price_total: 300, currency: "EUR" }, { name: "C", price_per_night: 80 }, { name: "D", price_per_night: "80 - 120", currency: "EUR" },
    ]) })), "hotels");
    expect(hotels?.items.map((hotel) => hotel.price)).toEqual([{ amount: 92.5, currency: "EUR", basis: "night" }, { amount: 300, currency: "EUR", basis: "stay" }, null, null]);
    expect(lowest(hotels?.items.map((hotel) => hotel.price) ?? [])).toBeNull();
    expect(lowest([{ amount: 90, currency: "EUR", basis: "night" }, null, { amount: 70, currency: "EUR", basis: "night" }])).toBe(70);
  });
  it("puts the dates of one show together and drops unsafe links", () => {
    const events = only(answerBlocks(read({ intent: "events_search", local_events: live([
      { name: "Show", location: "Hall", date: "2026-12-31 at 21:30:00", url: "javascript:alert(1)" }, { name: "Show", location: "Hall", date: "2027-01-01 at 18:00:00" }, { name: "Fair", date: "soon" },
    ]) })), "events");
    expect(events?.items).toEqual([
      { name: "Show", venue: "Hall", url: null, dates: [{ day: "2026-12-31", time: "21:30" }, { day: "2027-01-01", time: "18:00" }] }, { name: "Fair", venue: null, url: null, dates: [] }]);
    expect(secureLink("http://example.org")).toBeNull();
    expect(secureLink("https://example.org/a")).toBe("https://example.org/a");
  });
  it("keeps only provider prices as found prices and stays plain JSON", () => {
    const blocks = answerBlocks(trip);
    expect(only(blocks, "budget")).toMatchObject({ total: 500, currency: "EUR", days: 3, found: { stay: 184 } });
    expect(only(blocks, "budget")?.found).not.toHaveProperty("meals");
    expect(JSON.parse(JSON.stringify(blocks))).toEqual(blocks);
  });
});

describe("activities of the model", () => {
  it.each([
    ["Visit Colosseum free tour 10:00", "Visit Colosseum", "Colosseum"], ["Dine in Trastevere area €15/trip", "Dine in Trastevere area", "Trastevere"],
    ["Explore Vatican Museums ticket 14:00", "Explore Vatican Museums", "Vatican Museums"], ["Roman Forum free admission", "Roman Forum", "Roman Forum"],
    ["Visit the Alfama District Walk", "Visit the Alfama District Walk", "Alfama"], ["Climb the tower (2 hours), 12 EUR", "Climb the tower", "Climb the tower"],
    ["Pier 39", "Pier 39", "Pier 39"], ["Route 66 at 9 am", "Route 66", "Route 66"], ["10:00", "10:00", "10:00"],
  ])("%s loses what nobody has checked", (activity, shown, place) => {
    expect(withoutClaims(activity)).toBe(shown);
    expect(placeName({ activity })).toBe(place);
  });
  it("sorts the days and reads the part of the day", () => {
    expect(tripDays(trip).map(({ day, items }) => [day, items.map((item) => item.part)])).toEqual([[1, ["morning", "evening"]], [2, ["morning"]]]);
    expect(tripDays(read({ intent: "x", itinerary: ["14:30", "Lunch", null, "someday"].map((time) => ({ day: 1, activity: "Walk", time })) }))[0].items.map((item) => item.part)).toEqual(["afternoon", "afternoon", null, null]);
  });
});

describe("cards", () => {
  it("shows every card in all eight languages, without an English label left", () => {
    const blocks = [...answerBlocks(trip), ...answerBlocks(weather), ...facts, ...answerBlocks(read({ intent: "hotel_search", hotels: live([{ name: "A", price_per_night: 1, currency: "EUR", rating: 4 }]) }))];
    const keys: LabelKey[] = ["budget", "itinerary", "morning", "budget_total", "humidity", "facts", "per_night", "draft", "show_map"];
    for (const language of LANGUAGES) {
      const { container, unmount } = render(<RichAnswer text="Text" blocks={blocks} language={language} actions={{ onOpenMap: vi.fn() }} />);
      for (const key of keys) {
        expect(container.textContent).toContain(words(language).say(key));
        if (language !== "en") expect(words(language).say(key)).not.toBe(words("en").say(key));
      }
      expect(container.querySelector(".answer")).toHaveAttribute("lang", language);
      expect(container.textContent).not.toContain("{a}");
      unmount();
    }
    expect(LABEL_KEYS.length).toBeGreaterThan(40);
  });
  it("changes the day at once and opens the map on that day, without a new request", async () => {
    const onOpenMap = vi.fn();
    const request = vi.mocked(globalThis.fetch);
    render(<RichAnswer text="" blocks={answerBlocks(trip).filter((block) => block.type === "itinerary")} language="en" actions={{ onOpenMap }} />);
    expect(screen.getByText("Visit Colosseum")).toBeVisible();
    await screen.findByText(/^Colosseum, Rome is a sample/);
    request.mockClear();
    fireEvent.click(screen.getByRole("button", { name: "Day 2" }));
    expect(screen.getByRole("button", { name: "Day 2" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByText("Visit Colosseum")).not.toBeInTheDocument();
    expect(screen.getByText(/^Vatican Museums, Rome is a sample/)).toBeVisible();
    expect(screen.getByRole("link", { name: /^Wikipedia: Vatican Museums/ })).toHaveAttribute("href", expect.stringContaining("/wiki/Vatican_Museums"));
    fireEvent.click(screen.getByRole("button", { name: "Show on the map" }));
    expect(onOpenMap).toHaveBeenCalledWith(2);
    expect(request).not.toHaveBeenCalled();
  });
  it("gives one note for the whole answer, also when only some cards are there", () => {
    const offers = answerBlocks(read({ intent: "x", hotels: live([{ name: "A" }]), flights: live([{ origin: "LIS" }]) }));
    const { rerender } = render(<RichAnswer text="" blocks={offers} language="en" />);
    expect(screen.getAllByText(/can change/)).toHaveLength(1);
    rerender(<RichAnswer text="" blocks={[...answerBlocks(trip), ...offers]} language="en" />);
    expect(screen.queryByText(/can change/)).not.toBeInTheDocument();
    expect(screen.getAllByText(/^Draft\./)).toHaveLength(1);
    expect(screen.getByText("What could not be checked (1)")).toBeVisible();
  });
  it("splits any budget without losing money", () => {
    for (const total of [1, 7, 333, 500, 99_999]) expect(Object.values(split(total)).reduce((sum, part) => sum + part)).toBe(total);
  });
  it("calculates the budget in the page and only prepares a new question", () => {
    const onAsk = vi.fn();
    render(<RichAnswer text="" blocks={answerBlocks(trip).filter((block) => block.type === "budget")} language="en" actions={{ onAsk }} />);
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(screen.getByText("Price found: €184")).toBeVisible();
    expect(screen.getByText(/not prices/)).toBeVisible();
    fireEvent.change(screen.getByRole("slider", { name: /Total budget/ }), { target: { value: "800" } });
    expect(screen.getByText("€320")).toBeVisible();
    expect(onAsk).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Plan again with €800" }));
    expect(onAsk).toHaveBeenCalledWith("Plan a 3-day trip to Rome with a budget of EUR 800.");
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });
  it("shows the forecast and simple clothing advice", () => {
    render(<RichAnswer text="Current weather" blocks={answerBlocks(weather)} language="en" />);
    expect(screen.getByText("-7° / -2°")).toBeVisible();
    expect(screen.getByText("Pack a warm coat, a hat and gloves.")).toBeVisible();
    expect(clothes({ temperature: 27, summary: "Rain", days: [] })).toEqual(["wear_hot", "wear_rain"]);
    expect(clothes({ temperature: null, summary: "", days: [] })).toEqual([]);
  });
  it("shows a checked fact once, with its source and date", () => {
    const text = `${fact.text}\nQuelle: ${fact.source} (${fact.url}), geprüft am 1.12.2026`;
    render(<RichAnswer text={text} blocks={facts} language="de" />);
    expect(screen.getAllByText(fact.text)).toHaveLength(1);
    expect(screen.getByRole("link", { name: /Sample Tourist Office/ })).toHaveAttribute("href", fact.url);
    expect(screen.getByText(/geprüft am .*2026/)).toBeVisible();
    expect(remainingText(text, [])).toBe(text);
  });
  it("accepts an answer without the new fields, so that a call for help is never lost", () => {
    expect(assistantReplySchema.parse({ kind: "emergency", message: "Call 112.", operation: null })).toMatchObject({ language: "en", facts: [] });
    expect(assistantReplySchema.safeParse({ kind: "answer", message: "x", operation: null, facts: [{ ...fact, url: "http://example.org" }] }).success).toBe(false);
  });
  it("keeps the text and the other cards when one card breaks", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const events: Block = { type: "events", items: [{ name: "Show", venue: null, url: null, dates: [{ day: "not a date", time: null }] }] };
    render(<RichAnswer text={"Events:\n• Show"} blocks={[events, ...facts]} language="en" />);
    expect(await screen.findByText(/• Show/)).toBeVisible();
    expect(screen.getByText(fact.text)).toBeVisible();
    expect(screen.queryByRole("heading", { name: "Events" })).not.toBeInTheDocument();
  });
});

describe("texts and pictures of places", () => {
  it.each([
    ["The Pantheon (UK: , US: ; from Ancient Greek (Pantheion) 'of all the gods') is a temple.", "The Pantheon is a temple."],
    ["Rome is the capital of Italy (since 1871).", "Rome is the capital of Italy (since 1871)."], ["Broken ( text", "Broken ( text"], ["", ""],
  ])("shortens %j", (text, shown) => { expect(withoutPronunciation(text)).toBe(shown); });
  const extra = "ยาว".repeat(20);
  it.each([
    ["English", "One is here. Two is here. Three is here.", "One is here. Two is here."],
    ["an abbreviation", "The church of St. Peter is large. It is old. More.", "The church of St. Peter is large. It is old."],
    ["a long second sentence", `Short one. Long ${"word ".repeat(70)}end.`, "Short one."],
    ["Hindi", "रोम इटली की राजधानी है। यह एक पुराना शहर है। यहाँ बहुत लोग आते हैं।", "रोम इटली की राजधानी है। यह एक पुराना शहर है।"],
    ["Thai", Array(8).fill(extra).join(" "), `${Array(4).fill(extra).join(" ")}…`],
  ])("keeps whole sentences and words: %s", (_, text, shown) => { expect(twoSentences(text)).toBe(shown); });
  const at = (place: string, names: string[]): Block[] => [{ type: "destination", place, names },
    { type: "itinerary", place, days: [{ day: 1, items: names.map((name) => ({ part: null, text: `See ${name}`, place: name })) }], food: [] }];

  it("asks once for all places and names author and licence", async () => {
    render(<RichAnswer text="Text" blocks={at("Testville", ["Old Tower", "River Park"])} language="en" />);
    expect(screen.getByText("Text")).toBeVisible();
    expect(await screen.findByText(/^Old Tower, Testville is a sample\./)).toBeVisible();
    expect(screen.getByRole("link", { name: /^Wikipedia: River Park/ })).toBeVisible();
    expect(screen.getAllByText(/Sample Author, CC BY 4.0/)[0]).toBeVisible();
    expect(screen.getAllByRole("link", { name: /CC BY-SA 4.0/ }).length).toBeGreaterThan(0);
    expect(globalThis.fetch).toHaveBeenCalledTimes(2);
  });
  it("leaves out a place of the same name elsewhere, and unknown places", async () => {
    vi.restoreAllMocks();
    wikipedia({ none: ["Nowhere, Farville", "Nowhere", "Garden, Farville"], far: ["Garden"] });
    render(<RichAnswer text="" blocks={at("Farville", ["Garden", "Nowhere", "Castle"])} language="en" />);
    expect(await screen.findByRole("link", { name: /^Wikipedia: Castle/ })).toBeVisible();
    expect(screen.getAllByRole("link", { name: /^Wikipedia: / })).toHaveLength(1);
    expect(screen.getByText("See Nowhere")).toBeVisible();
  });
  it("asks for the places of a later day of a long trip once, when that day is opened", async () => {
    const request = vi.mocked(globalThis.fetch);
    const days = [1, 2, 3, 4].map((day) => ({ day, items: ["A", "B", "C"].map((name) => ({ part: null, text: `See ${name}${day}`, place: `${name}${day}` })) }));
    const { container } = render(<RichAnswer text="" blocks={[{ type: "itinerary", place: "Longville", days, food: [] }]} language="en" />);
    await screen.findByText(/^A1, Longville is a sample/);
    fireEvent.click(screen.getByRole("button", { name: "Day 3" }));
    expect(container.querySelectorAll("ol img")).toHaveLength(3);
    expect(request).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole("button", { name: "Day 4" }));
    await screen.findByText(/^C4, Longville is a sample/);
    fireEvent.click(screen.getByRole("button", { name: "Day 1" }));
    fireEvent.click(screen.getByRole("button", { name: "Day 4" }));
    expect(container.querySelectorAll("ol img")).toHaveLength(3);
    expect(request).toHaveBeenCalledTimes(4);
  });
  it("shows the answer without pictures when Wikipedia fails", async () => {
    vi.restoreAllMocks();
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("offline"));
    const { container } = render(<RichAnswer text="Text" blocks={at("Offlineville", ["Tower"])} language="en" />);
    await waitFor(() => expect(container.querySelector(".skeleton")).toBeNull());
    expect(screen.getByText("Text")).toBeVisible();
    expect(container.querySelector("img")).toBeNull();
  });
  it("shows a symbol in place of a picture that does not load", async () => {
    const { container } = render(<RichAnswer text="" blocks={at("Brokenville", ["Mill"])} language="en" />);
    await screen.findByRole("link", { name: /^Wikipedia: Mill/ });
    const before = container.querySelectorAll("img").length;
    const image = container.querySelector("li img");
    if (image) fireEvent.error(image);
    expect(container.querySelectorAll("img")).toHaveLength(before - 1);
    expect(container.querySelector("li .answer__no-photo")).toBeInTheDocument();
  });
});
