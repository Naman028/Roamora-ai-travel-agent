import { z } from "zod";
import { hotelSchema, travelShape, type Hotel } from "@/features/planner/contracts";

export const MAX_NAMES = 4;
const name = z.string().trim().min(1).max(160);
const point = { latitude: z.number().min(-90).max(90), longitude: z.number().min(-180).max(180) };
export const locateInputSchema = z.object({ destination: name, names: z.array(name).min(1).max(MAX_NAMES) }).strict();
export const locateResultSchema = z.object({ places: z.array(z.object({ name: z.string(), ...point }).strict()).max(MAX_NAMES) }).strict();
export const hotelInputSchema = z.object({ ...point, query: z.string().trim().max(120) }).strict();
export const hotelResultSchema = z.object({ hotels: z.array(hotelSchema).max(10) }).strict();
export const legsInputSchema = z.object({ points: z.array(z.object({ ...point, day: z.number().int().min(1).max(60) }).strict()).min(1).max(60) }).strict();
const travelSchema = z.object(travelShape).strict();
export const legsResultSchema = z.object({ legs: z.array(travelSchema.nullable()).max(59) }).strict();

export type Travel = z.infer<typeof travelSchema>;
export type TravelMode = Travel["options"][number]["mode"];
/** `number` counts within the day. */
export type Pin = { id: string; label: string; day: number; number: number; latitude: number; longitude: number };
export const HOTEL = "hotel";
/** The way between two pins; an end can also be HOTEL. */
export type MapLeg = Travel & { day: number; from: string; to: string };
export type TripMapData = { pins: Pin[]; legs: MapLeg[]; hotel: Hotel | null; searching: boolean; missing: string[] };
