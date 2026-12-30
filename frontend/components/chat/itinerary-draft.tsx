import type { DashboardPayload } from "@/features/chat/contracts/chat-contracts";

type Item = NonNullable<DashboardPayload["itinerary"]>[number];

export function itineraryDays(payload: DashboardPayload): { day: number; items: Item[] }[] {
  const days = new Map<number, Item[]>();
  for (const item of payload.itinerary ?? []) days.set(item.day, [...(days.get(item.day) ?? []), item]);
  return [...days].sort(([first], [second]) => first - second).map(([day, items]) => ({ day, items }));
}

export function draftTitle(payload: DashboardPayload): string {
  const days = payload.trip_summary?.duration_days ?? itineraryDays(payload).length;
  const destination = payload.trip_summary?.destination;
  return destination ? `${days}-day ${destination} draft` : `${days}-day trip draft`;
}

function facts(payload: DashboardPayload): string[] {
  const weather = payload.weather?.data;
  const temperature = weather?.temperature ?? weather?.temperature_c;
  const cost = payload.budget_breakdown?.total_estimated_cost ?? payload.budget_breakdown?.model_estimated_total;
  const food = (payload.food_recommendations ?? []).map((place) => place.name);
  return [
    typeof temperature === "number" ? `Weather now: ${Math.round(temperature)} °C, ${weather?.description ?? weather?.condition ?? "no description"}` : "",
    typeof cost === "number" ? `Estimated cost: ${cost} ${payload.budget_breakdown?.currency ?? "EUR"}, not a price offer` : "",
    food.length > 0 ? `Food ideas: ${food.join(", ")}` : "",
  ].filter(Boolean);
}

/** The stored plan behind an answer, in words. Everything in it is an unchecked draft. */
export function ItineraryDraft({ payload }: { payload: DashboardPayload }) {
  const days = itineraryDays(payload);
  const notes = facts(payload);
  const warnings = payload.api_grounding?.warnings ?? [];
  if (days.length === 0 && notes.length === 0) return null;
  return (
    <div className="draft">
      {days.length > 0 ? (
        <ol className="draft__days" aria-label={draftTitle(payload)}>
          {days.map(({ day, items }) => (
            <li key={day}>
              <span className="draft__number" aria-hidden="true">{day}</span>
              <div>
                <strong>Day {day}</strong>
                <ul>
                  {items.map((item, index) => (
                    <li key={index}>
                      {item.time ? <span className="draft__time">{item.time}: </span> : null}
                      {item.activity}
                    </li>
                  ))}
                </ul>
              </div>
            </li>
          ))}
        </ol>
      ) : null}
      {notes.length > 0 ? <ul className="draft__facts">{notes.map((note) => <li key={note}>{note}</li>)}</ul> : null}
      {warnings.length > 0 ? (
        <details>
          <summary>What could not be checked ({warnings.length})</summary>
          <ul>{warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul>
        </details>
      ) : null}
      {days.length > 0 ? <p className="draft__label">Draft. Check places, times and prices before you book.</p> : null}
    </div>
  );
}
