import type { DashboardPayload } from "@/features/chat/contracts/chat-contracts";

/** The prompts name a city and days, because a request without them cannot be answered. The user can change both before sending. */
const starters = [
  { label: "Plan a slow weekend", prompt: "Plan a 2-day trip to Lisbon at a slow pace." },
  { label: "Explore by train", prompt: "Plan a 3-day trip to Vienna by public transport." },
  { label: "Find a coastal escape", prompt: "Plan a 3-day trip to Porto, by the sea." },
];

/** A draft is forgotten after half an hour, so a follow-up names the trip again. Only wishes the planner can carry out: it knows no prices of places. */
function followUps(payload: DashboardPayload | undefined): { label: string; prompt: string }[] {
  const destination = payload?.trip_summary?.destination;
  const days = payload?.trip_summary?.duration_days;
  if (!destination || !days) return starters;
  const trip = `${days}-day trip to ${destination}`;
  return [
    { label: "Make it slower paced", prompt: `Make this ${trip} more relaxed.` },
    { label: "Add more museums", prompt: `Add more museums to this ${trip}.` },
    { label: "Add markets", prompt: `Add more markets to this ${trip}.` },
  ];
}

export function SuggestionChips({
  payload,
  onSelect,
  onBuildPlan,
  disabled = false,
}: {
  payload?: DashboardPayload;
  onSelect: (suggestion: string) => void;
  /** Opens the day planner for the trip in the chat. */
  onBuildPlan: (() => void) | null;
  disabled?: boolean;
}) {
  return (
    <div className="suggestions" role="group" aria-label="Prompt suggestions">
      {payload && onBuildPlan ? (
        <button type="button" className="suggestion-chip suggestion-chip--primary" onClick={onBuildPlan}>
          Build the full day plan
        </button>
      ) : null}
      {followUps(payload).map(({ label, prompt }) => (
        <button
          key={label}
          type="button"
          className="suggestion-chip"
          onClick={() => onSelect(prompt)}
          disabled={disabled}
        >
          {label}
        </button>
      ))}
    </div>
  );
}
