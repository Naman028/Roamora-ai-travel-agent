import type { BudgetArea, Category, Itinerary, Notice, Operation, Place, PlanDetail, PlanErrorCode, Preferences, Source, Stop, StopChange, Suggestion } from "./contracts";

export const NOT_KNOWN = "Not known";

export const categoryLabels: Record<Category, string> = {
  sight: "Sights", museum: "Museums", food: "Food", nature: "Nature", view: "Views", shopping: "Shopping", event: "Events", relax: "Relaxing", other: "Other",
};
export const areaLabels: Record<BudgetArea, string> = { stay: "Stay", food: "Food", transport: "Transport", activities: "Activities", other: "Other" };
export const paceLabels: Record<Preferences["pace"], string> = { relaxed: "Relaxed", normal: "Normal", full: "Full" };
export const modeLabels: Record<Preferences["mode"], string> = { transit: "Public transport", walk: "Walking" };
export const restLabels: Record<Itinerary["days"][number]["rest"], string> = { none: "Normal day", half: "Half rest day", full: "Rest day" };
export const kindLabels: Record<Stop["kind"], string> = { activity: "Activity", meal: "Meal", reservation: "Reservation", free: "Free time" };

const euros = new Intl.NumberFormat("en-IE", { style: "currency", currency: "EUR" });
const days = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });

export const money = (cents: number | null) => cents === null ? NOT_KNOWN : euros.format(cents / 100);
export const dayDate = (date: string) => days.format(new Date(`${date}T00:00:00Z`));
export const clock = (minutes: number) => `${String(Math.floor(minutes / 60)).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;
export const weekday = (date: string) => (new Date(`${date}T00:00:00Z`).getUTCDay() + 6) % 7;

export function duration(minutes: number): string {
  const hours = Math.floor(minutes / 60);
  return [hours ? `${hours} h` : "", minutes % 60 ? `${minutes % 60} min` : ""].filter(Boolean).join(" ") || "0 min";
}

/** Reads a time field ("09:30"). An empty field is null. */
export function fromClock(value: string): number | null {
  const match = /^(\d{2}):(\d{2})/.exec(value);
  return match ? Number(match[1]) * 60 + Number(match[2]) : null;
}

/** Reads an amount in euros. An empty field is null, which means "not known". */
export function toCents(value: string): number | null {
  return value.trim() === "" ? null : Math.round(Number(value) * 100);
}

export function openingText(place: Place, date: string): string {
  if (place.openings === null) return NOT_KNOWN;
  const today = place.openings.filter((opening) => opening.weekday === weekday(date));
  return today.length === 0 ? "Closed on this day" : today.map((opening) => `${clock(opening.opens)}–${clock(opening.closes)}`).join(", ");
}

/** A lunch or dinner time the planner left open; same rule as in optimiser.py. */
export const isMealGap = (stop: Stop) => stop.kind === "meal" && !stop.place && (stop.title === "Lunch" || stop.title === "Dinner") && !stop.locked && stop.note === null && stop.cost_cents === null;

export const isOpenStreetMap = (source: Source) => /openstreetmap/i.test(`${source.name} ${source.url ?? ""}`);

export function planSources(plan: PlanDetail): Source[] {
  return plan.itinerary.days.flatMap((day) => [...day.stops.flatMap((stop) => stop.place ? [stop.place.source] : []), ...(day.weather ? [day.weather.source] : [])]);
}

export function hasSampleData(plan: PlanDetail): boolean {
  return plan.notices.some((notice) => notice.code === "simulated_data") || planSources(plan).some((source) => source.origin === "simulated");
}

const noticeTexts: Record<Notice["code"], string> = {
  hours_unknown: "Opening hours are not known. Check them before you go.",
  closed: "Closed at the planned time.",
  outside_day: "Outside the hours you set for a day.",
  overlap: "Overlaps with another stop.",
  too_little_travel_time: "Not enough time to get here from the stop before.",
  over_budget: "The plan costs more than your budget.",
  cost_unknown: "Some costs are not known, so the total can be higher.",
  too_many_stops: "More stops than fit your pace.",
  rain_outdoors: "Rain is likely and this is outdoors.",
  weather_unknown: "The weather is not known yet.",
  no_candidates: "No suitable places were found.",
  simulated_data: "This contains sample data, not real places or forecasts.",
  provider_unavailable: "A data service did not answer. Some details can be missing.",
  travel_time_estimated: "Travel times are estimates.",
  locked_conflict: "A locked stop conflicts with another stop or with the day.",
  quota_used_up: "A data service has reached its limit for now. Some details can be missing.",
};
export const noticeText = (notice: Notice) => noticeTexts[notice.code];

const errorTexts: Record<PlanErrorCode, string> = {
  VERSION_CONFLICT: "This plan was changed somewhere else, for example in another tab. Nothing was changed here.",
  UNKNOWN_STOP: "This stop is not in the plan any more.",
  UNKNOWN_PLACE: "This place is not available for this plan any more.",
  UNKNOWN_DAY: "This day is not in the plan.",
  STOP_LOCKED: "This stop is locked. Unlock it first.",
  NO_TIME_LEFT: "There is no free time for this on that day. Nothing was changed.",
  DAY_FULL: "This day has no room for another stop.",
  INVALID_ORDER: "The stops cannot be put in this order.",
  INVALID_TIME: "This time does not work. A stop must start and end on the same day.",
  NOTHING_TO_UNDO: "There is nothing to undo.",
  UNKNOWN_VERSION: "This version does not exist.",
  PLACE_NOT_FOUND: "This destination or place was not found. Check the spelling.",
  PLACE_AMBIGUOUS: "More than one place has this name. Add the country code.",
  PLACE_UNAVAILABLE: "The place service does not answer right now. Nothing was changed. Try again later.",
  PLACE_ALREADY_PLANNED: "This place is already in the plan.",
  PLAN_LIMIT: "You have reached the number of saved plans. Delete one first.",
  VERSION_LIMIT: "This plan has reached its limit of changes.",
  PLAN_TOO_LARGE: "This plan is too large to save.",
  OPERATION_CONFLICT: "This request was already used for another change. Load the plan again.",
};
export const errorText = (code: PlanErrorCode) => errorTexts[code];

const reasonTexts: Record<Suggestion["reasons"][number], string> = {
  matches_interest: "matches your interests", close_by: "close by", cheaper: "cheaper", indoor: "indoors", open: "open at this time", hours_unknown: "opening hours not known",
  less_travel: "less travel", lighter_day: "makes the day lighter", saves_money: "saves money",
};
export const reasonText = (reasons: Suggestion["reasons"]) => reasons.map((reason) => reasonTexts[reason]).join(", ");

const at = (day: number | null, start: number | null) => [day === null ? "" : `day ${day + 1}`, start === null ? "" : clock(start)].filter(Boolean).join(", ");
export function changeText(change: StopChange): string {
  const from = at(change.from_day, change.from_start);
  const to = at(change.to_day, change.to_start);
  if (change.change === "added") return `Added ${change.title}${to && ` (${to})`}`;
  if (change.change === "removed") return `Removed ${change.title}${from && ` (${from})`}`;
  if (change.change === "moved") return `Moved ${change.title}${from && ` from ${from}`}${to && ` to ${to}`}`;
  return `Changed ${change.title}`;
}

/** Says what an operation will do, for suggestions and assistant proposals. */
export function operationText(operation: Operation, itinerary: Itinerary, place: Place | null): string {
  const title = (id: string) => itinerary.days.flatMap((day) => day.stops).find((stop) => stop.id === id)?.title ?? "a stop";
  switch (operation.op) {
    case "add": return `Add ${place?.name ?? operation.title ?? "a place"} to day ${operation.day + 1}`;
    case "remove": return `Remove ${title(operation.stop_id)}`;
    case "replace": return `Replace ${title(operation.stop_id)} with ${place?.name ?? "another place"}`;
    case "move": return `Move ${title(operation.stop_id)} to day ${operation.day + 1}`;
    case "reorder": return `Change the order of day ${operation.day + 1}`;
    case "edit": return `Edit ${title(operation.stop_id)}`;
    case "set_lock": return `${operation.locked ? "Lock" : "Unlock"} ${title(operation.stop_id)}`;
    case "set_rest": return `Make day ${operation.day + 1} a ${restLabels[operation.rest].toLowerCase()}`;
    case "set_budget": return `Set the budget to ${operation.budget.total_cents === null ? "no total" : money(operation.budget.total_cents)}`;
    case "set_preferences": {
      const { travellers, pace, mode } = operation.preferences;
      return `Change the settings: ${travellers} ${travellers === 1 ? "traveller" : "travellers"}, ${paceLabels[pace].toLowerCase()} pace, ${modeLabels[mode].toLowerCase()}`;
    }
    case "replan": return `Plan ${operation.days.map((day) => `day ${day + 1}`).join(", ")} again`;
    case "set_hotel": return operation.hotel ? `Stay at ${operation.hotel.name}` : "Remove the hotel";
    case "undo": return "Undo the last change";
    case "restore": return `Go back to version ${operation.version}`;
  }
}

const versionLabels: Record<string, string> = {
  create: "Plan created", add: "Stop added", remove: "Stop removed", replace: "Stop replaced", move: "Stop moved", reorder: "Order changed", edit: "Stop edited", set_lock: "Lock changed",
  set_rest: "Rest day changed", set_budget: "Budget changed", set_preferences: "Settings changed", replan: "Days planned again", set_hotel: "Hotel changed", undo: "Undone", restore: "Older version restored",
};
export const versionLabel = (operation: string) => versionLabels[operation] ?? "Plan changed";
