"use client";
import { useEffect, useMemo, useState } from "react";
import { request } from "@/features/account/request";
import { isPlanned, placeName } from "@/features/answers/trip";
import type { DashboardPayload } from "@/features/chat/contracts/chat-contracts";
import type { PlanDetail } from "@/features/planner/contracts";
import { HOTEL, legsResultSchema, locateResultSchema, MAX_NAMES, type MapLeg, type Pin, type TripMapData } from "./contracts";

/** The trip limit keeps a long draft from using up the shared place search. */
const MAX_PLACES = 16;
const nothing: TripMapData = { pins: [], legs: [], hotel: null, searching: false, missing: [] };

function numbered(pins: Omit<Pin, "number">[]): Pin[] {
  const count = new Map<number, number>();
  return pins.map((pin) => { const number = (count.get(pin.day) ?? 0) + 1; count.set(pin.day, number); return { ...pin, number }; });
}

/** Sample places are invented, so they never go on a real map. */
export function planMap(plan: PlanDetail): TripMapData {
  const { days, hotel } = plan.itinerary;
  const pins = numbered(days.flatMap((day, index) => day.stops.flatMap(({ id, place }) =>
    place && place.source.origin !== "simulated" ? [{ id, label: place.name, day: index + 1, ...place.position }] : [])));
  const shown = new Set([HOTEL, ...pins.map((pin) => pin.id)]);
  const legs = plan.legs.map(({ day, from_stop, to_stop, ...way }) => ({ ...way, day: day + 1, from: from_stop ?? HOTEL, to: to_stop ?? HOTEL }))
    .filter((leg) => shown.has(leg.from) && shown.has(leg.to));
  return { ...nothing, pins, legs, hotel };
}

/** One day of the map, or all of it. */
export const onDay = (map: TripMapData, day: number | null): TripMapData =>
  day === null ? map : { ...map, pins: map.pins.filter((pin) => pin.day === day), legs: map.legs.filter((leg) => leg.day === day) };

type Found = { payload: DashboardPayload; at: Map<string, { latitude: number; longitude: number }>; legs: MapLeg[]; done: boolean };

/** Looks up the places of a chat trip. Pins appear in small groups: the free search answers one name per second. */
export function useDraftMap(payload: DashboardPayload | null): TripMapData {
  const [found, setFound] = useState<Found | null>(null);
  const destination = payload?.trip_summary?.destination ?? null;
  const items = useMemo(() => (payload?.itinerary ?? []).map((item) => ({ day: item.day, name: (payload && isPlanned(payload) ? item.location ?? item.activity : placeName(item)).slice(0, 160) })).filter((item) => item.name)
    .sort((first, second) => first.day - second.day).slice(0, MAX_PLACES), [payload]);
  useEffect(() => {
    if (!payload || !destination || items.length === 0) return;
    const stop = new AbortController();
    const names = [...new Set(items.map((item) => item.name))];
    const at: Found["at"] = new Map();
    let legs: MapLeg[] = [];
    const show = (done: boolean) => { if (!stop.signal.aborted) setFound({ payload, at: new Map(at), legs, done }); };
    void (async () => {
      try {
        // Places from the day planner already have their position.
        for (const { label, lat, lng } of isPlanned(payload) ? payload.map_data?.markers ?? [] : []) if (lat != null && lng != null) at.set(label.slice(0, 160), { latitude: lat, longitude: lng });
        const unknown = isPlanned(payload) ? [] : names;
        if (at.size > 0) show(false);
        for (let asked = 0; asked < unknown.length; asked += MAX_NAMES) {
          const result = await request("/api/places", locateResultSchema, "POST", { destination, names: unknown.slice(asked, asked + MAX_NAMES) }, stop.signal);
          for (const { name, ...position } of result.places) at.set(name, position);
          show(false);
        }
        const pins = draftPins(items, at);
        if (pins.length > 1) {
          const ways = await request("/api/places/legs", legsResultSchema, "POST", { points: pins.map(({ day, latitude, longitude }) => ({ day, latitude, longitude })) }, stop.signal);
          legs = ways.legs.flatMap((way, index) => way && pins[index + 1] ? [{ ...way, day: pins[index].day, from: pins[index].id, to: pins[index + 1].id }] : []);
        }
      } catch { /* The map shows what was found; the list names the rest. */ }
      show(true);
    })();
    return () => stop.abort();
  }, [payload, destination, items]);

  return useMemo(() => {
    if (!payload || !destination || items.length === 0) return nothing;
    if (found?.payload !== payload) return { ...nothing, searching: true };
    return { ...nothing, pins: draftPins(items, found.at), legs: found.legs, searching: !found.done, missing: found.done ? items.filter((item) => !found.at.has(item.name)).map((item) => item.name) : [] };
  }, [payload, destination, items, found]);
}

function draftPins(items: { day: number; name: string }[], at: Found["at"]): Pin[] {
  return numbered(items.flatMap((item, index) => {
    const position = at.get(item.name);
    return position ? [{ id: `${index}`, label: item.name, day: item.day, ...position }] : [];
  }));
}
