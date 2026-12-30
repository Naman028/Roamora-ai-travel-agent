import type { DashboardPayload } from "@/features/chat/contracts/chat-contracts";

const starters = [
  "Plan a slow weekend",
  "Explore by train",
  "Find a coastal escape",
];

/** Every request stands alone, so a follow-up names the trip again. */
function followUps(payload: DashboardPayload | undefined): { label: string; prompt: string }[] {
  const destination = payload?.trip_summary?.destination;
  const days = payload?.trip_summary?.duration_days;
  if (!destination || !days) return starters.map((label) => ({ label, prompt: label }));
  const trip = `${days}-day trip to ${destination}`;
  return [
    { label: "Make it slower paced", prompt: `Plan a ${trip} at a slow pace, with fewer stops per day.` },
    { label: "Add food experiences", prompt: `Plan a ${trip} with local food experiences every day.` },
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
