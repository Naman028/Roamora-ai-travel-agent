import { z } from "zod";
import { factCardSchema } from "./fact-card";
import { LANGUAGES } from "@/features/answers/labels";

// Mirrors backend/app/features/planner/contracts.py. null always means "not known".
export const MAX_DAYS = 14;
export const DAY_MINUTES = 24 * 60;

export const categorySchema = z.enum(["sight", "museum", "food", "nature", "view", "shopping", "event", "relax", "other"]);
export const budgetAreaSchema = z.enum(["stay", "food", "transport", "activities", "other"]);
export const paceSchema = z.enum(["relaxed", "normal", "full"]);
export const restSchema = z.enum(["none", "half", "full"]);
export const stopKindSchema = z.enum(["activity", "meal", "reservation", "free"]);
export const modeSchema = z.enum(["walk", "transit"]);
const originSchema = z.enum(["live", "simulated", "user"]);
const minute = z.number().int().min(0).max(DAY_MINUTES);
const cents = z.number().int().min(0).max(100_000_000);
const name = z.string().min(1).max(160);
const link = z.string().regex(/^https:\/\//).max(500);
const country = z.string().regex(/^[A-Z]{2}$/);
const calendarDate = z.iso.date();
const timestamp = z.iso.datetime({ offset: true, local: true });
const dayIndex = z.number().int().min(0).max(MAX_DAYS - 1);
const stopMinutes = z.number().int().min(15).max(DAY_MINUTES);
const placeId = z.string().min(1).max(120);
const planVersion = z.number().int().min(1).max(500);

const pointShape = { latitude: z.number().min(-90).max(90), longitude: z.number().min(-180).max(180) };
const sourceSchema = z.object({ name, origin: originSchema, url: link.nullable(), licence: z.string().max(160).nullable(), retrieved_at: timestamp.nullable() }).strict();
const pictureSchema = z.object({ url: link, alt: name, credit: name, licence: name, source_url: link }).strict();
const openingSchema = z.object({ weekday: z.number().int().min(0).max(6), opens: minute, closes: minute }).strict()
  .refine((value) => value.closes > value.opens, "closing time must be after opening time");
export const placeSchema = z.object({
  id: placeId, name, category: categorySchema, position: z.object(pointShape).strict(), area: z.string().max(80).nullable(), indoor: z.boolean().nullable(),
  duration_minutes: z.number().int().min(15).max(600), cost_cents: cents.nullable(),
  openings: z.array(openingSchema).max(28).nullable(), link: link.nullable(), picture: pictureSchema.nullable(), source: sourceSchema,
}).strict();
const weatherSchema = z.object({
  date: calendarDate, low: z.number().int(), high: z.number().int(), rain_chance: z.number().int().min(0).max(100).nullable(), summary: z.string().max(120), source: sourceSchema,
}).strict();
export const noticeSchema = z.object({
  code: z.enum(["hours_unknown", "closed", "outside_day", "overlap", "too_little_travel_time", "over_budget", "cost_unknown", "too_many_stops",
    "rain_outdoors", "weather_unknown", "no_candidates", "simulated_data", "provider_unavailable", "travel_time_estimated", "locked_conflict", "quota_used_up"]),
  severity: z.enum(["info", "warning", "error"]), day: z.number().int().min(0).nullable(), stop_id: z.uuid().nullable(), detail: z.string().max(160).nullable(),
}).strict();
const stopSchema = z.object({
  id: z.uuid(), kind: stopKindSchema, title: name, start: minute, duration_minutes: stopMinutes, place: placeSchema.nullable(), locked: z.boolean(),
  cost_cents: cents.nullable(), budget_area: budgetAreaSchema, travel_before_minutes: minute.nullable(), note: z.string().max(500).nullable(),
}).strict().refine((value) => value.start + value.duration_minutes <= DAY_MINUTES, "a stop must end on its own day");
const daySchema = z.object({ date: calendarDate, rest: restSchema, stops: z.array(stopSchema).max(12), weather: weatherSchema.nullable() }).strict();
export const budgetSchema = z.object({ total_cents: cents.nullable(), areas: z.partialRecord(budgetAreaSchema, cents) }).strict()
  .refine((value) => value.total_cents === null || Object.values(value.areas).reduce((sum, area) => sum + area, 0) <= value.total_cents, "the areas add up to more than the total");
export const preferencesSchema = z.object({
  travellers: z.number().int().min(1).max(20), pace: paceSchema, interests: z.array(categorySchema).max(9), avoid: z.array(categorySchema).max(9).default([]), day_start: minute, day_end: minute, mode: modeSchema,
}).strict().refine((value) => value.day_end - value.day_start >= 240, "a day needs at least four hours");
export const hotelSchema = z.object({
  name, address: z.string().max(200).nullable(), position: z.object(pointShape).strict(),
  link: z.string().regex(/^https:\/\/www\.openstreetmap\.org\/(node|way|relation)\/\d{1,20}$/).nullable(),
}).strict();
export const travelShape = {
  distance_meters: z.number().int().min(0), mode: modeSchema,
  options: z.array(z.object({ mode: z.enum(["walk", "bike", "transit", "car"]), minutes: minute }).strict()),
};
const legSchema = z.object({ ...travelShape, day: z.number().int().min(0), from_stop: z.uuid().nullable(), to_stop: z.uuid().nullable() }).strict();
const itinerarySchema = z.object({
  schema_version: z.literal("1"), destination: z.object({ ...pointShape, name, country, timezone: z.string().nullable() }).strict(),
  days: z.array(daySchema).min(1).max(MAX_DAYS), budget: budgetSchema, preferences: preferencesSchema, hotel: hotelSchema.nullable(),
}).strict()
  .refine((value) => value.days.every((day, index) => index === 0 || Date.parse(day.date) - Date.parse(value.days[index - 1].date) === 86_400_000), "days must follow each other")
  .refine((value) => { const ids = value.days.flatMap((day) => day.stops.map((stop) => stop.id)); return new Set(ids).size === ids.length; }, "a stop may appear only once");

const addSchema = z.object({
  op: z.literal("add"), day: dayIndex, place_id: z.string().max(120).nullish(), title: name.nullish(), kind: stopKindSchema.optional(), start: minute.nullish(),
  duration_minutes: stopMinutes.nullish(), cost_cents: cents.nullish(), budget_area: budgetAreaSchema.optional(), locked: z.boolean().optional(),
}).strict()
  .refine((value) => (value.place_id == null) !== (value.title == null), "give either a place or a title")
  .refine((value) => value.kind !== "reservation" || value.start != null, "a reservation needs a time");
const editOptions = [
  addSchema,
  z.object({ op: z.literal("remove"), stop_id: z.uuid() }).strict(),
  z.object({ op: z.literal("replace"), stop_id: z.uuid(), place_id: placeId }).strict(),
  z.object({ op: z.literal("move"), stop_id: z.uuid(), day: dayIndex, start: minute.nullish() }).strict(),
  z.object({ op: z.literal("reorder"), day: dayIndex, stop_ids: z.array(z.uuid()).min(1).max(12) }).strict(),
  z.object({ op: z.literal("edit"), stop_id: z.uuid(), title: name.nullish(), start: minute.nullish(), duration_minutes: stopMinutes.nullish(), cost_cents: cents.nullish(), note: z.string().max(500).nullish() }).strict(),
  z.object({ op: z.literal("set_lock"), stop_id: z.uuid(), locked: z.boolean() }).strict(),
  z.object({ op: z.literal("set_rest"), day: dayIndex, rest: restSchema }).strict(),
  z.object({ op: z.literal("set_budget"), budget: budgetSchema }).strict(),
  z.object({ op: z.literal("set_preferences"), preferences: preferencesSchema }).strict(),
  z.object({ op: z.literal("replan"), days: z.array(z.number().int()).min(1).max(MAX_DAYS) }).strict(),
  z.object({ op: z.literal("set_hotel"), hotel: hotelSchema.nullable() }).strict(),
] as const;
const undoSchema = z.object({ op: z.literal("undo") }).strict();
const planEditSchema = z.discriminatedUnion("op", editOptions);
export const operationSchema = z.discriminatedUnion("op", [...editOptions, undoSchema, z.object({ op: z.literal("restore"), version: planVersion }).strict()]);

const changeSchema = z.object({
  change: z.enum(["added", "removed", "moved", "changed"]), stop_id: z.uuid(), title: name,
  from_day: z.number().int().nullable(), to_day: z.number().int().nullable(), from_start: minute.nullable(), to_start: minute.nullable(),
}).strict();
const budgetSummarySchema = z.object({
  total_cents: cents.nullable(), planned_cents: cents, remaining_cents: z.number().int().nullable(),
  lines: z.array(z.object({ area: budgetAreaSchema, planned_cents: cents, allowed_cents: cents.nullable(), unknown_costs: z.number().int().min(0) }).strict()),
}).strict();
const suggestionSchema = z.object({
  code: z.enum(["alternative_place", "add_rest_day", "swap_for_rain", "cheaper_place", "drop_stop", "fill_free_time"]),
  operation: planEditSchema, recommended: z.boolean(), place: placeSchema.nullable(), cost_change_cents: z.number().int().nullable(), travel_change_minutes: z.number().int().nullable(),
  reasons: z.array(z.enum(["matches_interest", "close_by", "cheaper", "indoor", "open", "hours_unknown", "less_travel", "lighter_day", "saves_money"])),
}).strict();

export const planInputSchema = z.object({
  operation_id: z.uuid().optional(),
  title: z.string().min(1).max(120), destination: z.string().min(1).max(120), country: country.nullable(), start_date: calendarDate,
  days: z.number().int().min(1).max(MAX_DAYS), budget: budgetSchema, preferences: preferencesSchema,
}).strict();
export const operationInputSchema = z.object({ operation_id: z.uuid(), expected_version: planVersion, operation: operationSchema }).strict();
const planViewShape = {
  id: z.uuid(), title: z.string(), destination: z.string(), start_date: calendarDate, days: z.number().int(), version: z.number().int(), created_at: timestamp, updated_at: timestamp,
};
export const planListSchema = z.object({ items: z.array(z.object(planViewShape).strict()) }).strict();
export const planDetailSchema = z.object({
  ...planViewShape, itinerary: itinerarySchema, legs: z.array(legSchema), budget_summary: budgetSummarySchema, notices: z.array(noticeSchema), changes: z.array(changeSchema), can_undo: z.boolean(),
  versions: z.array(z.object({ version: z.number().int(), operation: z.string().max(32), created_at: timestamp }).strict()),
}).strict();
export const placeListSchema = z.object({ items: z.array(placeSchema), notices: z.array(noticeSchema) }).strict();
export const suggestionListSchema = z.object({ items: z.array(suggestionSchema), notices: z.array(noticeSchema) }).strict();
export const assistantInputSchema = z.object({ message: z.string().min(1).max(1000) }).strict();
export const assistantReplySchema = z.object({
  kind: z.enum(["emergency", "proposal", "answer", "clarify", "unavailable"]), message: z.string().min(1).max(12_000),
  operation: z.discriminatedUnion("op", [...editOptions, undoSchema]).nullable(),
  // Defaults: a call for help must also get through from a server without these two fields.
  language: z.enum(LANGUAGES).default("en"),
  facts: z.array(factCardSchema).default([]),
}).strict();

/** Backend error codes the plan routes may pass on to the browser. Anything else stays general. */
export const planErrorCodeSchema = z.enum([
  "VERSION_CONFLICT", "UNKNOWN_STOP", "UNKNOWN_PLACE", "UNKNOWN_DAY", "STOP_LOCKED", "NO_TIME_LEFT", "DAY_FULL", "INVALID_ORDER", "INVALID_TIME",
  "NOTHING_TO_UNDO", "UNKNOWN_VERSION", "PLACE_NOT_FOUND", "PLACE_AMBIGUOUS", "PLACE_UNAVAILABLE",
  "PLACE_ALREADY_PLANNED", "VERSION_LIMIT", "PLAN_LIMIT", "PLAN_TOO_LARGE", "OPERATION_CONFLICT",
]);

export type Category = z.infer<typeof categorySchema>;
export type BudgetArea = z.infer<typeof budgetAreaSchema>;
export type Budget = z.infer<typeof budgetSchema>;
export type Preferences = z.infer<typeof preferencesSchema>;
export type Place = z.infer<typeof placeSchema>;
export type Source = z.infer<typeof sourceSchema>;
export type Notice = z.infer<typeof noticeSchema>;
export type Hotel = z.infer<typeof hotelSchema>;
export type Leg = z.infer<typeof legSchema>;
export type Stop = z.infer<typeof stopSchema>;
export type Day = z.infer<typeof daySchema>;
export type Itinerary = z.infer<typeof itinerarySchema>;
export type Operation = z.infer<typeof operationSchema>;
export type StopChange = z.infer<typeof changeSchema>;
export type Suggestion = z.infer<typeof suggestionSchema>;
export type PlanInput = z.infer<typeof planInputSchema>;
export type PlanSummary = z.infer<typeof planListSchema>["items"][number];
export type PlanDetail = z.infer<typeof planDetailSchema>;
export type AssistantReply = z.infer<typeof assistantReplySchema>;
export type PlanErrorCode = z.infer<typeof planErrorCodeSchema>;
