import { BedDouble, CalendarDays, ChevronRight, Map as MapIcon, MapPinned, Users } from "lucide-react";
import { draftTitle, itineraryDays } from "@/components/chat/itinerary-draft";
import { RouteMap } from "@/components/itinerary/route-map";
import { Button, ButtonLink } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import type { DashboardPayload } from "@/features/chat/contracts/chat-contracts";
import type { PlanDetail } from "@/features/planner/contracts";
import { dayDate } from "@/features/planner/format";
import { TileMap } from "@/features/map/tile-map";
import { useState } from "react";
import type { TripMapData } from "@/features/map/contracts";
import { DayTabs, mapDays } from "@/features/map/day-tabs";
import { kilometres, minutesOf } from "@/features/map/travel";
import { onDay } from "@/features/map/use-pins";

export type CurrentTrip = { kind: "plan"; plan: PlanDetail } | { kind: "draft"; payload: DashboardPayload } | null;

function describe(trip: NonNullable<CurrentTrip>) {
  if (trip.kind === "draft") {
    const days = itineraryDays(trip.payload);
    const travellers = trip.payload.trip_summary?.travelers;
    return {
      heading: trip.payload.trip_summary?.destination ?? "Trip", title: draftTitle(trip.payload), dates: "No dates yet",
      travellers: travellers ? `${travellers} ${Number(travellers) === 1 ? "traveller" : "travellers"}` : null,
      stops: days.map(({ day, items }) => ({ label: items[0].location ?? items[0].activity, detail: `Day ${day}` })),
    };
  }
  const { days, preferences, destination } = trip.plan.itinerary;
  return {
    heading: destination.name, title: trip.plan.title, dates: `${dayDate(days[0].date)} – ${dayDate(days[days.length - 1].date)}`,
    travellers: `${preferences.travellers} ${preferences.travellers === 1 ? "traveller" : "travellers"}`,
    stops: days.map((day, index) => ({
      label: day.rest === "full" ? "Rest day" : (day.stops.find((stop) => stop.place) ?? day.stops[0])?.title ?? "No stops yet",
      detail: `Day ${index + 1}`,
    })),
  };
}

const CROWDED = 8; // places on the small map

/** The small map. It starts with one day when all places together would cover each other. */
function CardMap({ map, name, onOpenMap }: { map: TripMapData; name: string; onOpenMap: (day: number | null) => void }) {
  const days = mapDays(map.pins);
  const [chosen, setChosen] = useState<number | null | undefined>();
  const day = chosen === undefined || (chosen !== null && !days.includes(chosen)) ? (map.pins.length > CROWDED ? days[0] : null) : chosen;
  const shown = onDay(map, day);
  const { legs } = shown;
  return <>
    <DayTabs days={days} day={day} onChange={setChosen} />
    <TileMap key={day ?? "all"} map={shown} label={`Map of ${name} with ${shown.pins.length} places`} />
    {legs.length > 0 ? <p className="map-note">{day === null ? "Whole trip" : `Day ${day}`}: {kilometres(legs.reduce((sum, leg) => sum + leg.distance_meters, 0))}, about {legs.reduce((sum, leg) => sum + minutesOf(leg), 0)} min on the way</p> : null}
    <button type="button" className="panel-link" onClick={() => onOpenMap(day)}>Route and travel options<ChevronRight size={18} aria-hidden="true" /></button>
  </>;
}

export function CurrentTripCard({ trip, map, signedIn, onOpenMap, onOpenPlan, onNewPlan }: { trip: CurrentTrip; map: TripMapData; signedIn: boolean; onOpenMap: (day: number | null) => void; onOpenPlan: () => void; onNewPlan: () => void }) {
  const details = trip ? describe(trip) : null;
  return (
    <aside
      className="side-panel current-trip-panel"
      aria-labelledby="current-trip-title"
      data-testid="current-trip-panel"
    >
      <div className="panel-heading">
        <MapIcon size={20} aria-hidden="true" />
        <h2 id="current-trip-title">{details ? `${details.heading} route` : "Current trip"}</h2>
        {trip?.kind === "draft" ? <span className="panel-tag">Draft</span> : null}
      </div>
      {details ? (
        <>
          {map.pins.length > 0 ? <CardMap key={details.title} map={map} name={details.heading} onOpenMap={onOpenMap} /> : <RouteMap stops={details.stops} />}
          {map.searching ? <p className="map-note" role="status">Finding the places on the map…</p> : null}
          <div className="trip-facts">
            <h3>{details.title}</h3>
            <p><CalendarDays size={16} aria-hidden="true" />{details.dates}</p>
            {details.travellers ? <p><Users size={16} aria-hidden="true" />{details.travellers}</p> : null}
            {map.hotel ? <p><BedDouble size={16} aria-hidden="true" />{map.hotel.name}</p> : null}
          </div>
          {trip?.kind === "plan" && !map.hotel ? <button type="button" className="panel-link" onClick={onOpenPlan}>Add your hotel<ChevronRight size={18} aria-hidden="true" /></button> : null}
          {trip?.kind === "plan" ? (
            <button type="button" className="panel-link" onClick={onOpenPlan}>View full itinerary<ChevronRight size={18} aria-hidden="true" /></button>
          ) : signedIn ? (
            <button type="button" className="panel-link" onClick={onNewPlan}>Build the full day plan<ChevronRight size={18} aria-hidden="true" /></button>
          ) : (
            <ButtonLink href="/login" variant="secondary">Sign in to plan day by day</ButtonLink>
          )}
        </>
      ) : (
        <div className="trip-empty">
          <EmptyState
            icon={<MapPinned size={22} />}
            title="No trip in motion yet"
            description="Ask for a trip in the chat, or plan one day by day. Your route appears here."
            action={signedIn
              ? <Button variant="secondary" onClick={onNewPlan}>Plan a trip day by day</Button>
              : <ButtonLink href="/login" variant="secondary">Sign in to plan day by day</ButtonLink>}
          />
        </div>
      )}
    </aside>
  );
}
