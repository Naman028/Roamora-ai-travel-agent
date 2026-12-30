"use client";
import { BedDouble } from "lucide-react";
import { useState } from "react";
import { HOTEL, type MapLeg, type TripMapData } from "./contracts";
import { DayTabs, mapDays } from "./day-tabs";
import { TileMap } from "./tile-map";
import { kilometres, minutesOf, TravelLine, travelModes } from "./travel";
import { onDay } from "./use-pins";

type Position = { latitude: number; longitude: number };
const at = ({ latitude, longitude }: Position) => `${latitude},${longitude}`;

function Way({ leg, map }: { leg: MapLeg | undefined; map: TripMapData }) {
  if (!leg) return null;
  const end = (id: string): Position | undefined => id === HOTEL ? map.hotel?.position : map.pins.find((pin) => pin.id === id);
  const from = end(leg.from), to = end(leg.to);
  return <li className="route-day__way">
    <TravelLine way={leg} />
    {from && to && <a href={`https://www.google.com/maps/dir/?api=1&origin=${at(from)}&destination=${at(to)}&travelmode=${travelModes[leg.mode].google}`} target="_blank" rel="noopener noreferrer">Route<span className="visually-hidden"> in Google Maps (opens in a new tab)</span></a>}
  </li>;
}

function RouteDay({ day, map }: { day: number; map: TripMapData }) {
  const { pins, legs, hotel } = onDay(map, day);
  const stay = hotel && <li className="route-day__stop"><b><BedDouble size={15} aria-hidden="true" /></b><span>{hotel.name}</span></li>;
  return <section className="route-day" data-day={(day - 1) % 4} aria-label={`Route of day ${day}`}>
    <h3>Day {day}{legs.length > 0 && <span>{kilometres(legs.reduce((sum, leg) => sum + leg.distance_meters, 0))} · about {legs.reduce((sum, leg) => sum + minutesOf(leg), 0)} min on the way</span>}</h3>
    <ol>
      {stay}
      {pins.map((pin) => [
        <Way key={`${pin.id}-way`} leg={legs.find((leg) => leg.to === pin.id)} map={map} />,
        <li key={pin.id} className="route-day__stop"><b>{pin.number}</b>
          <a href={`https://www.openstreetmap.org/?mlat=${pin.latitude}&mlon=${pin.longitude}#map=17/${pin.latitude}/${pin.longitude}`} target="_blank" rel="noopener noreferrer">{pin.label}<span className="visually-hidden"> (opens OpenStreetMap in a new tab)</span></a></li>,
      ])}
      <Way leg={legs.find((leg) => leg.to === HOTEL)} map={map} />
      {stay}
    </ol>
  </section>;
}

/** The large map with the route of each day, and how to get from place to place. */
export function TripMap({ map, name, startDay }: { map: TripMapData; name: string; startDay: number | null }) {
  const [day, setDay] = useState(startDay);
  const days = mapDays(map.pins);
  const shown = onDay(map, day);
  return <div className="map-page">
    <DayTabs days={days} day={day} onChange={setDay} />
    <TileMap key={day ?? "all"} map={shown} label={`Map of ${name} with ${shown.pins.length} places`} />
    <div className="route-days">{(day === null ? days : [day]).map((item) => <RouteDay key={item} day={item} map={map} />)}</div>
    {map.legs.length > 0 && <p className="map-note">Distances and times are estimates, without traffic or timetables. “Route” opens Google Maps with real ones.</p>}
    {map.missing.length > 0 && <p className="map-note">Not found on the map: {map.missing.join(", ")}.</p>}
  </div>;
}
