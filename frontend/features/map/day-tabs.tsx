/** Chooses the day that the map shows. `null` is the whole trip. */
export function DayTabs({ days, day, onChange }: { days: number[]; day: number | null; onChange: (day: number | null) => void }) {
  if (days.length < 2) return null;
  return <div className="day-tabs" role="group" aria-label="Day on the map">
    {[null, ...days].map((item) => <button key={item ?? "all"} type="button" className="plain" data-day={item === null ? undefined : (item - 1) % 4} aria-pressed={day === item}
      aria-label={item === null ? "All days" : `Day ${item}`} onClick={() => onChange(item)}>{item === null ? "All" : item}</button>)}
  </div>;
}

export const mapDays = (pins: { day: number }[]) => [...new Set(pins.map((pin) => pin.day))];
