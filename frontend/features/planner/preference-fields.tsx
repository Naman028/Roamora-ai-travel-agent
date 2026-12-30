import { categorySchema, modeSchema, paceSchema, type Budget, type Preferences } from "./contracts";
import { categoryLabels, clock, fromClock, modeLabels, paceLabels } from "./format";

const defaults: Preferences = { travellers: 1, pace: "normal", interests: [], avoid: [], day_start: 9 * 60, day_end: 21 * 60, mode: "transit" };

export function PreferenceFields({ value = defaults }: { value?: Preferences }) {
  return <>
    <label>Travellers<input name="travellers" type="number" required min={1} max={20} defaultValue={value.travellers} /></label>
    <label>Pace<select name="pace" defaultValue={value.pace}>{paceSchema.options.map((pace) => <option key={pace} value={pace}>{paceLabels[pace]}</option>)}</select></label>
    <label>Getting around<select name="mode" defaultValue={value.mode}>{modeSchema.options.map((mode) => <option key={mode} value={mode}>{modeLabels[mode]}</option>)}</select></label>
    <label>Day starts<input name="day_start" type="time" required defaultValue={clock(value.day_start)} /></label>
    <label>Day ends<input name="day_end" type="time" required defaultValue={clock(Math.min(value.day_end, 24 * 60 - 1))} /></label>
    <fieldset className="planner-wide"><legend>Interests</legend><div className="planner-checks">
      {categorySchema.options.filter((category) => category !== "other").map((category) => <label key={category}>
        <input type="checkbox" name="interests" value={category} defaultChecked={value.interests.includes(category)} />{categoryLabels[category]}
      </label>)}
    </div></fieldset>
    {value.avoid.map((category) => <input key={category} type="hidden" name="avoid" value={category} />)}
  </>;
}

/** Turns the form into the contract, or says what is wrong. */
export function readPreferences(form: FormData): Preferences | string {
  const start = fromClock(String(form.get("day_start")));
  const end = fromClock(String(form.get("day_end")));
  if (start === null || end === null || end - start < 240) return "The day must end at least four hours after it starts.";
  return {
    travellers: Number(form.get("travellers")), pace: paceSchema.parse(form.get("pace")), mode: modeSchema.parse(form.get("mode")),
    interests: categorySchema.array().parse(form.getAll("interests")), avoid: categorySchema.array().parse(form.getAll("avoid")), day_start: start, day_end: end,
  };
}

export function budgetProblem(budget: Budget): string | null {
  const areas = Object.values(budget.areas).reduce((sum, cents) => sum + cents, 0);
  return budget.total_cents !== null && areas > budget.total_cents ? "The areas add up to more than the total budget." : null;
}
