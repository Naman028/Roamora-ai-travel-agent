import { describe, expect, it } from "vitest";
import detail from "./fixtures/plan-detail.json";
import { fit, labelSides, project, visibleTiles } from "@/features/map/projection";
import { onDay, planMap } from "@/features/map/use-pins";
import { planDetailSchema } from "@/features/planner/contracts";

const vienna = { latitude: 48.2082, longitude: 16.3738 };
const airport = { latitude: 48.1103, longitude: 16.5697 };

describe("map", () => {
  it("uses the tile numbers of OpenStreetMap", () => {
    const at = project(vienna, 12);
    expect([Math.floor(at.x / 256), Math.floor(at.y / 256)]).toEqual([2234, 1420]);
  });

  it("fits every place into the box and loads only tiles on screen", () => {
    const { zoom, center } = fit([vienna, airport], 200, 200);
    for (const place of [vienna, airport]) {
      const at = project(place, zoom);
      expect(Math.abs(at.x - center.x * 2 ** zoom)).toBeLessThanOrEqual(100);
      expect(Math.abs(at.y - center.y * 2 ** zoom)).toBeLessThanOrEqual(100);
    }
    expect(visibleTiles(center, zoom, 280, 290).length).toBeLessThanOrEqual(9);
    expect(fit([vienna], 200, 200).zoom).toBe(15);
  });

  it("moves or hides a label that would cover another pin", () => {
    expect(labelSides([{ x: 0, y: 0 }], 300)).toEqual(["right"]);
    expect(labelSides([{ x: 100, y: 0 }], 300)).toEqual(["left"]);
    expect(labelSides([{ x: 0, y: 0 }, { x: 40, y: 0 }, { x: -40, y: 0 }], 300)[0]).toBeNull();
  });

  it("never puts invented sample places on the real map", () => {
    expect(planMap(planDetailSchema.parse(detail))).toMatchObject({ pins: [], legs: [] });
  });

  it("starts and ends each day at the hotel and counts places within the day", () => {
    const plan = planDetailSchema.parse(detail);
    const live = plan.itinerary.days.map((day) => ({ ...day, stops: day.stops.map((stop) => stop.place ? { ...stop, place: { ...stop.place, source: { ...stop.place.source, origin: "live" as const } } } : stop) }));
    const [first] = live[0].stops.filter((stop) => stop.place);
    const hotel = { name: "Hotel", address: null, link: null, position: { latitude: 52.5, longitude: 13.4 } };
    const way = { day: 0, distance_meters: 900, mode: "walk" as const, options: [{ mode: "walk" as const, minutes: 15 }] };
    const map = planMap({ ...plan, itinerary: { ...plan.itinerary, days: live, hotel }, legs: [{ ...way, from_stop: null, to_stop: first.id }, { ...way, from_stop: first.id, to_stop: null }] });
    expect(map.legs.map((leg) => [leg.day, leg.from, leg.to])).toEqual([[1, "hotel", first.id], [1, first.id, "hotel"]]);
    expect(onDay(map, 2).pins.map((pin) => pin.number)[0]).toBe(1);
    expect(onDay(map, 2).legs).toEqual([]);
  });
});
