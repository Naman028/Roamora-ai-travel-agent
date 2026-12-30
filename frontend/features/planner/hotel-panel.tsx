"use client";
import { BedDouble } from "lucide-react";
import { useState, type FormEvent } from "react";
import { request } from "@/features/account/request";
import { hotelResultSchema } from "@/features/map/contracts";
import type { Hotel, Operation, PlanDetail } from "./contracts";
import { ExternalLink } from "./place-info";

/** Where the user stays. The backend then starts and ends every day there. */
export function HotelPanel({ plan, busy, onChange }: { plan: PlanDetail; busy: boolean; onChange: (operation: Operation) => Promise<boolean> }) {
  const { hotel, destination } = plan.itinerary;
  const [found, setFound] = useState<Hotel[] | null>(null);
  const [searching, setSearching] = useState(false);
  const [problem, setProblem] = useState("");
  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (searching) return;
    const query = String(new FormData(event.currentTarget).get("hotel") ?? "").trim();
    setSearching(true); setProblem(""); setFound(null);
    request("/api/places/hotels", hotelResultSchema, "POST", { latitude: destination.latitude, longitude: destination.longitude, query })
      .then((result) => setFound(result.hotels), () => setProblem("The hotel search does not answer right now. Try again later."))
      .finally(() => setSearching(false));
  }
  const choose = (next: Hotel | null) => { if (!busy) void onChange({ op: "set_hotel", hotel: next }).then((saved) => { if (saved) setFound(null); }); };
  return <section className="planner-panel planner-hotel" aria-labelledby="plan-hotel">
    <h4 id="plan-hotel"><BedDouble size={19} aria-hidden="true" /> Your hotel</h4>
    {hotel ? <div className="planner-hotel__chosen">
      <p><strong>{hotel.name}</strong>{hotel.address && <span className="planner-fine">{hotel.address}</span>}{hotel.link && <ExternalLink href={hotel.link}>Show on the map</ExternalLink>}</p>
      <button type="button" aria-disabled={busy || undefined} onClick={() => choose(null)}>Remove hotel</button>
    </div> : <p className="planner-soft">Every day then starts and ends at your hotel, and the stops of each day are put in the shortest order.</p>}
    <form onSubmit={search}>
      <label>{hotel ? "Search for another hotel" : "Hotel name or address"}<input name="hotel" type="search" maxLength={120} placeholder={`Leave empty for hotels in ${destination.name}`} /></label>
      <button className="planner-primary" aria-disabled={searching || undefined}>{searching ? "Searching…" : "Search"}</button>
    </form>
    <div aria-live="polite">
      {problem && <p className="planner-invalid">{problem}</p>}
      {found?.length === 0 && <p>Nothing found near {destination.name}. Try the street and house number.</p>}
      {found && found.length > 0 && <>
        <ul className="planner-hotel__list" aria-label="Hotels found">{found.map((item, index) => <li key={item.link ?? index}>
          <button type="button" aria-disabled={busy || undefined} onClick={() => choose(item)}><strong>{item.name}</strong><span className="planner-fine">{item.address}</span></button>
        </li>)}</ul>
        <p className="planner-fine">From OpenStreetMap, without prices or free rooms. Choosing one here books nothing.</p>
      </>}
    </div>
  </section>;
}
