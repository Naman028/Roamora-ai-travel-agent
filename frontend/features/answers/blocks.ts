import type { DashboardPayload } from "@/features/chat/contracts/chat-contracts";
import type { AssistantReply } from "@/features/planner/contracts";
import { tripDays, tripPlaces, type TripDay } from "./trip";

type WeatherSection = NonNullable<DashboardPayload["weather"]>;
export type Price = { amount: number; currency: string; basis: "night" | "stay" | null };
export const BUDGET_AREAS = ["stay", "meals", "activities", "transport", "reserve"] as const;
export type BudgetArea = (typeof BUDGET_AREAS)[number];

/**
 * Everything an answer can show. Each block is plain JSON and stands alone, so a server can later send them one by one.
 * A new kind of card needs an entry here, a rule in `answerBlocks` or `replyBlocks`, and a component in `answer.tsx`.
 */
type BlockData = {
  weather: { place: string; temperature: number | null; summary: string; humidity: number | null; wind: number | null; days: NonNullable<WeatherSection["forecast"]> };
  destination: { place: string; names: string[] };
  trip: { place: string | null; days: number; budget: { amount: number; currency: string } | null; travellers: number | null; temperature: number | null };
  itinerary: { place: string | null; days: TripDay[]; food: string[] };
  budget: { place: string | null; days: number; total: number; currency: string; found: Partial<Record<BudgetArea, number>> };
  hotels: { items: { name: string; location: string | null; price: Price | null; rating: number | null; amenities: string[] }[] };
  flights: { items: { route: string; carrier: string | null; dates: string[]; price: Price | null }[] };
  events: { items: { name: string; venue: string | null; dates: { day: string; time: string | null }[]; url: string | null }[] };
  facts: { items: AssistantReply["facts"] };
  unchecked: { lines: string[] };
};
export type BlockType = keyof BlockData;
export type Block<T extends BlockType = BlockType> = { [K in T]: { type: K } & BlockData[K] }[T];

const isNumber = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);
const filled = (value: string | null | undefined): string | null => value?.trim() || null;
const CURRENCY = /\b[A-Z]{3}\b/;

/** One plain amount such as 92, "92.50" or "EUR 214". Anything less clear is not a price. */
function amountOf(value: number | string | null | undefined): number | null {
  if (isNumber(value)) return value >= 0 ? value : null;
  const match = /^\D*(\d{1,7}(?:[.,]\d{1,2})?)\D*$/.exec(value ?? "");
  return match ? Number(match[1].replace(",", ".")) : null;
}

function currencyOf(...values: (number | string | null | undefined)[]): string | null {
  for (const value of values) {
    if (typeof value !== "string") continue;
    const found = CURRENCY.exec(value.toUpperCase())?.[0] ?? (value.includes("€") ? "EUR" : value.includes("£") ? "GBP" : null);
    if (found) return found;
  }
  return null;
}

function price(value: number | string | null | undefined, currency: string | null | undefined, basis: Price["basis"]): Price | null {
  const amount = amountOf(value);
  const known = currencyOf(currency, value);
  return amount === null || known === null ? null : { amount, currency: known, basis };
}

/** Only data that a provider returned. Sample data and model text never become an offer. */
const live = <T>(section: { data?: T[]; source?: string; status?: string } | undefined): T[] =>
  section?.source === "live_api" && section.status === "available" ? section.data ?? [] : [];

export function secureLink(url: string | null | undefined): string | null {
  return url && URL.canParse(url) && new URL(url).protocol === "https:" ? url : null;
}

function weatherBlock(section: WeatherSection, place: string | null): Block | null {
  if (section.status !== "available") return null;
  const now = section.data ?? {};
  const temperature = now.temperature ?? now.temperature_c ?? null;
  const days = section.forecast ?? [];
  const where = filled(now.location) ?? filled(now.city) ?? place;
  return where && (temperature !== null || days.length > 0)
    ? { type: "weather", place: where, temperature, summary: now.description ?? now.condition ?? "", humidity: now.humidity ?? null, wind: isNumber(now.wind_speed) ? now.wind_speed * 3.6 : null, days } : null;
}

function hotelsBlock(payload: DashboardPayload): Block | null {
  const items = live(payload.hotels).flatMap((hotel) => {
    const name = filled(hotel.name);
    const total = hotel.price_per_night == null && hotel.price_total != null;
    return name ? [{ name, location: filled(hotel.location), rating: hotel.rating ?? null, amenities: hotel.amenities ?? [],
      price: total ? price(hotel.price_total, hotel.currency, "stay") : price(hotel.price_per_night, hotel.currency, "night") }] : [];
  });
  return items.length > 0 ? { type: "hotels", items } : null;
}

function flightsBlock(payload: DashboardPayload): Block | null {
  const items = live(payload.flights).flatMap((flight) => {
    const route = [filled(flight.origin), filled(flight.destination)].filter(Boolean).join(" → ");
    return route ? [{ route, carrier: [filled(flight.airline), filled(flight.flight_number)].filter(Boolean).join(" ") || null,
      dates: [filled(flight.departure_date), filled(flight.return_date)].flatMap((day) => day ?? []), price: price(flight.price, flight.currency, null) }] : [];
  });
  return items.length > 0 ? { type: "flights", items } : null;
}

/** The provider lists a show once for each date. */
function eventsBlock(payload: DashboardPayload): Block | null {
  const shows = new Map<string, Block<"events">["items"][number]>();
  for (const event of live(payload.local_events)) {
    const name = filled(event.name);
    if (!name) continue;
    const venue = filled(event.venue) ?? filled(event.location);
    const when = /^(\d{4}-\d{2}-\d{2})(?:\D+(\d{2}:\d{2}))?/.exec(event.date ?? "");
    const day = when && !Number.isNaN(Date.parse(when[1])) ? [{ day: when[1], time: when[2] ?? /^\d{2}:\d{2}/.exec(event.time ?? "")?.[0] ?? null }] : [];
    const show = shows.get(`${name}|${venue}`);
    if (show) show.dates.push(...day);
    else shows.set(`${name}|${venue}`, { name, venue, dates: day, url: secureLink(event.url) });
  }
  return shows.size > 0 ? { type: "events", items: [...shows.values()] } : null;
}

const FOUND = { stay: "accommodation", meals: "food", activities: "activities" } as const;

function budgetBlock(payload: DashboardPayload, days: number): Block | null {
  const { budget, currency, destination } = payload.trip_summary ?? {};
  const total = amountOf(budget);
  if (!total) return null;
  const unit = currencyOf(currency, budget, payload.budget_breakdown?.currency) ?? "EUR";
  const found: Partial<Record<BudgetArea, number>> = {};
  for (const area of ["stay", "meals", "activities"] as const) {
    const cost = payload.budget_breakdown?.cost_details?.[FOUND[area]];
    if (cost?.verified && cost.currency === unit && cost.amount) found[area] = cost.amount;
  }
  return { type: "budget", place: filled(destination), days, total: Math.round(total), currency: unit, found };
}

/** Chooses the cards for a chat answer. Only the checked data decides; no model is asked. */
export function answerBlocks(payload: DashboardPayload): Block[] {
  const place = filled(payload.trip_summary?.destination);
  const weather = payload.weather ? weatherBlock(payload.weather, place) : null;
  const days = tripDays(payload);
  const warnings = payload.api_grounding?.warnings ?? [];
  const names = tripPlaces(days);
  const blocks: (Block | null)[] = [];
  if (days.length > 0) {
    const length = Math.max(payload.trip_summary?.duration_days ?? 0, days.length);
    const budget = budgetBlock(payload, length);
    const travellers = Number(payload.trip_summary?.travelers ?? Number.NaN);
    blocks.push(
      place ? { type: "destination", place, names } : null,
      { type: "trip", place, days: length, budget: budget?.type === "budget" ? { amount: budget.total, currency: budget.currency } : null,
        travellers: Number.isInteger(travellers) && travellers > 0 ? travellers : null, temperature: weather?.type === "weather" ? weather.temperature : null },
      { type: "itinerary", place, days, food: (payload.food_recommendations ?? []).flatMap((food) => filled(food.name) ?? []) },
      // The forecast of the travel days, never today's weather.
      weather?.type === "weather" && weather.temperature === null ? weather : null,
      budget, hotelsBlock(payload), flightsBlock(payload),
      warnings.length > 0 ? { type: "unchecked", lines: warnings } : null,
    );
  } else if (payload.intent === "weather_query") blocks.push(weather);
  // The city is settled while its days are still being planned.
  else if (payload.intent === "itinerary_generation") blocks.push(place ? { type: "destination", place, names: [] } : null);
  else if (payload.intent === "places_search") blocks.push(place ? { type: "destination", place, names: (payload.map_data?.markers ?? []).map(({ label }) => label) } : null);
  else {
    const events = eventsBlock(payload);
    blocks.push(hotelsBlock(payload), flightsBlock(payload), events, payload.intent === "events_search" && !events && place ? { type: "destination", place, names } : null);
  }
  if (payload.facts?.length) blocks.push({ type: "facts", items: payload.facts });
  return blocks.filter((block) => block !== null);
}

/** Chooses the cards for an answer of the assistant beside a day plan. */
export function replyBlocks(reply: Pick<AssistantReply, "facts">): Block[] {
  return reply.facts.length > 0 ? [{ type: "facts", items: reply.facts }] : [];
}

/** The text of an answer is complete without cards. Lines that a card shows better are left out beside it. */
export function remainingText(text: string, blocks: Block[]): string {
  const listed = blocks.some(({ type }) => type === "hotels" || type === "flights" || type === "events");
  const facts = blocks.flatMap((block) => block.type === "facts" ? block.items : []);
  if (!listed && facts.length === 0) return text;
  return text.split("\n").filter((line) => !(listed && line.startsWith("• ")) && !facts.some((fact) => line === fact.text || line.includes(fact.url))).join("\n").trim();
}
