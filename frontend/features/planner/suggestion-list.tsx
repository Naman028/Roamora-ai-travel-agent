import type { Itinerary, Operation } from "./contracts";
import { duration, money, operationText, reasonText } from "./format";
import { MapCredit, Notices, SampleLabel, SourceLine } from "./place-info";
import type { Options } from "./use-planner";

const costText = (cents: number | null) => cents === null ? "Cost change: Not known" : cents === 0 ? "Same cost" : cents > 0 ? `${money(cents)} more` : `Saves ${money(-cents)}`;
const travelText = (minutes: number | null) => minutes === null ? "Travel time change: Not known" : minutes === 0 ? "Same travel time" : `About ${duration(Math.abs(minutes))} ${minutes > 0 ? "more" : "less"} travel`;

export function SuggestionList({ options, itinerary, busy, empty, label, onApply }: {
  options: Options; itinerary: Itinerary; busy: boolean; empty: string; label: string; onApply: (operation: Operation) => void;
}) {
  return <>
    <Notices notices={options.notices} label={`Notes about ${label.toLowerCase()}`} />
    {options.items.length === 0 && <p>{empty}</p>}
    <ul className="planner-options" aria-label={label}>{options.items.map((item) => {
      const text = operationText(item.operation, itinerary, item.place);
      return <li key={JSON.stringify(item.operation)} className={item.recommended ? "planner-option--recommended" : undefined}>
        <p className="planner-tags">{item.recommended && <span className="planner-tag planner-tag--recommended">Recommended</span>}<SampleLabel source={item.place?.source} /></p>
        <p><strong>{text}</strong></p>
        {item.reasons.length > 0 && <p>Why: {reasonText(item.reasons)}.</p>}
        <p className="planner-soft">{costText(item.cost_change_cents)} · {travelText(item.travel_change_minutes)}</p>
        {item.place && <SourceLine source={item.place.source} />}
        <button aria-disabled={busy || undefined} aria-label={`Apply: ${text}`} onClick={() => onApply(item.operation)}>Apply</button>
      </li>;
    })}</ul>
    <MapCredit sources={options.items.flatMap((item) => item.place ? [item.place.source] : [])} />
  </>;
}
