import type { DashboardPayload } from "@/features/chat/contracts/chat-contracts";

type Item = NonNullable<DashboardPayload["itinerary"]>[number];
export type DayPart = "morning" | "afternoon" | "evening";
/** `place` is what the activity is about, for its picture and text. */
export type Activity = { part: DayPart | null; text: string; place: string | null };
export type TripDay = { day: number; items: Activity[] };

const CLAIMS = [
  /\b(?:at |from |around )?\d{1,2}[:.]\d{2}(?:\s?[ap]\.?m\b)?/gi,
  /\b(?:at |from |around )?\d{1,2}\s?[ap]m\b/gi,
  /(?:\b(?:for|about|around|only) )?(?:[€$£]|\b(?:EUR|USD|GBP)\b)\s?\d+(?:[.,]\d+)?(?:\s?(?:\/|per )\s?\w+)?/gi,
  /(?:\b(?:for|about|around|only) )?\b\d+(?:[.,]\d+)?\s?(?:[€$£]|(?:EUR|USD|GBP|euros?|dollars?)\b)(?:\s?(?:\/|per )\s?\w+)?/gi,
  /\b(?:with )?(?:free|skip-the-line)\s+(?:admission|entry|entrance|guided tour|tour|tickets?)\b/gi,
  /\(?\b\d+(?:\s?[-–]\s?\d+)?\s?(?:hours?|hrs?|minutes?|mins?)\b\)?/gi,
  /\s+tickets?\s*$/i,
];

/** The model adds prices, opening times and "free admission" that nobody has checked. Only the activity itself is shown. */
export function withoutClaims(activity: string): string {
  const text = CLAIMS.reduce((left, claim) => left.replace(claim, " "), activity)
    .replace(/\(\s*\)/g, " ").replace(/\s+/g, " ").replace(/\s+([,.;:])/g, "$1").replace(/[\s,;:–-]+$/, "").trim();
  return text || activity.trim();
}

const VERB = /^(?:visit|explore|discover|see|tour|enjoy|(?:take a )?(?:walk|stroll)(?: (?:through|around|along|in|to|across))?|(?:dine|eat|dinner|lunch|breakfast|relax|shop|shopping) (?:at|in|around)|(?:day )?trip to)\s+(?:the\s+)?/i;
const ENDING = /\s+(?:area|district|neighbou?rhood|tour|visit|walk)$/i;

/** "Visit the Alfama District Walk" is about "Alfama". */
export function placeName({ activity, location }: Pick<Item, "activity" | "location">): string {
  let name = (location ?? withoutClaims(activity).replace(VERB, "")).trim();
  while (ENDING.test(name)) name = name.replace(ENDING, "");
  return name || activity.trim();
}

function dayPart(time: string | null | undefined): DayPart | null {
  const text = time?.toLowerCase() ?? "";
  if (/morning|breakfast/.test(text)) return "morning";
  if (/afternoon|noon|lunch/.test(text)) return "afternoon";
  if (/evening|night|dinner/.test(text)) return "evening";
  const hour = /^\s*(\d{1,2})[:.]\d{2}/.exec(text);
  return hour === null ? null : Number(hour[1]) < 12 ? "morning" : Number(hour[1]) < 18 ? "afternoon" : "evening";
}

/** The day planner only names places from the map. Everything else was written by a model. */
export const isPlanned = (payload: DashboardPayload): boolean => payload.itinerary_source === "day_planner";

export function tripDays(payload: DashboardPayload): TripDay[] {
  const checked = isPlanned(payload);
  const days = new Map<number, Activity[]>();
  for (const item of payload.itinerary ?? []) {
    if (item.day < 1 || !item.activity.trim()) continue;
    const place = checked ? item.location?.trim() || "" : placeName(item);
    days.set(item.day, [...(days.get(item.day) ?? []), { part: dayPart(item.time), text: checked ? item.activity.trim() : withoutClaims(item.activity), place: !place || place.includes("|") ? null : place }]);
  }
  return [...days].sort(([first], [second]) => first - second).map(([day, items]) => ({ day, items }));
}

export const tripPlaces = (days: TripDay[]): string[] => [...new Set(days.flatMap(({ items }) => items.flatMap(({ place }) => place ?? [])))];

export function draftTitle(payload: DashboardPayload): string {
  const days = payload.trip_summary?.duration_days ?? tripDays(payload).length;
  const destination = payload.trip_summary?.destination;
  return destination ? `${days}-day ${destination} draft` : `${days}-day trip draft`;
}
