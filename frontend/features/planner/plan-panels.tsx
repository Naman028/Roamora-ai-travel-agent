"use client";
import { useState, type FormEvent } from "react";
import { budgetAreaSchema, type Budget, type Operation, type PlanDetail } from "./contracts";
import { areaLabels, changeText, dayDate, money, toCents, versionLabel } from "./format";
import { budgetProblem, PreferenceFields, readPreferences } from "./preference-fields";

type PanelProps = { plan: PlanDetail; busy: boolean; onChange: (operation: Operation) => Promise<boolean> };

export function BudgetPanel({ plan, busy, onChange }: PanelProps) {
  const [editing, setEditing] = useState(false);
  const [invalid, setInvalid] = useState("");
  const { total_cents: total, planned_cents: planned, remaining_cents: remaining, lines } = plan.budget_summary;
  const unknown = lines.reduce((sum, line) => sum + line.unknown_costs, 0);
  const { budget } = plan.itinerary;
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const areas: Budget["areas"] = {};
    for (const area of budgetAreaSchema.options) {
      const cents = toCents(String(form.get(area)));
      if (cents !== null) areas[area] = cents;
    }
    const next = { total_cents: toCents(String(form.get("total"))), areas };
    const problem = budgetProblem(next);
    setInvalid(problem ?? "");
    if (!problem) void onChange({ op: "set_budget", budget: next }).then((saved) => { if (saved) setEditing(false); });
  }
  const euros = (cents: number | null | undefined) => cents == null ? "" : cents / 100;
  return <section className="planner-panel" aria-labelledby="plan-budget">
    <h4 id="plan-budget">Budget</h4>
    <p><strong>{money(planned)}</strong> planned{total === null ? ". No total budget set." : ` of ${money(total)}`}{remaining !== null && (remaining < 0 ? ` · ${money(-remaining)} over budget` : ` · ${money(remaining)} left`)}</p>
    {unknown > 0 && <p className="planner-soft">{unknown} {unknown === 1 ? "stop has" : "stops have"} no known cost, so the real total can be higher.</p>}
    <table className="planner-budget">
      <caption className="visually-hidden">Budget per area in euros</caption>
      <thead><tr><th scope="col">Area</th><th scope="col">Planned</th><th scope="col">Allowed</th><th scope="col">Left</th></tr></thead>
      <tbody>{lines.map((line) => {
        const left = line.allowed_cents === null ? null : line.allowed_cents - line.planned_cents;
        return <tr key={line.area}>
          <th scope="row">{areaLabels[line.area]}{line.unknown_costs > 0 && <span className="planner-fine">{line.unknown_costs} × cost not known</span>}</th>
          <td>{money(line.planned_cents)}</td><td>{line.allowed_cents === null ? "Not set" : money(line.allowed_cents)}</td>
          <td className={left !== null && left < 0 ? "planner-over" : undefined}>{left === null ? "–" : left < 0 ? `${money(-left)} over` : money(left)}</td>
        </tr>;
      })}</tbody>
    </table>
    <button type="button" aria-expanded={editing} onClick={() => { setEditing(!editing); setInvalid(""); }}>{editing ? "Close budget form" : "Change budget"}</button>
    {editing && <form key={plan.version} onSubmit={submit} className="planner-form planner-form--narrow" aria-label="Change budget">
      <label className="planner-wide">Total in euros<input name="total" type="number" min={0} max={1_000_000} step="0.01" defaultValue={euros(budget.total_cents)} /></label>
      {budgetAreaSchema.options.map((area) => <label key={area}>{areaLabels[area]}<input name={area} type="number" min={0} max={1_000_000} step="0.01" defaultValue={euros(budget.areas[area])} /></label>)}
      <p className="planner-soft planner-wide">Empty areas share what is left of the total.</p>
      {invalid && <p role="alert" className="planner-invalid planner-wide">{invalid}</p>}
      <div className="planner-wide"><button className="planner-primary" aria-disabled={busy || undefined}>Save budget</button></div>
    </form>}
  </section>;
}

export function ReplanPanel({ plan, busy, onChange }: PanelProps) {
  const [chosen, setChosen] = useState<number[]>([]);
  const [settings, setSettings] = useState(false);
  const [invalid, setInvalid] = useState("");
  function saveSettings(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const preferences = readPreferences(new FormData(event.currentTarget));
    if (typeof preferences === "string") { setInvalid(preferences); return; }
    setInvalid("");
    void onChange({ op: "set_preferences", preferences }).then((saved) => { if (saved) setSettings(false); });
  }
  return <section className="planner-panel" aria-labelledby="plan-again">
    <h4 id="plan-again">Plan days again</h4>
    <p className="planner-soft">Open stops of the chosen days are planned again. Locked stops, reservations and other days stay.</p>
    <form onSubmit={(event) => { event.preventDefault(); if (chosen.length) void onChange({ op: "replan", days: [...chosen].sort((a, b) => a - b) }).then((saved) => { if (saved) setChosen([]); }); }}>
      <fieldset><legend>Days</legend><div className="planner-checks">{plan.itinerary.days.map((day, index) => <label key={day.date}>
        <input type="checkbox" checked={chosen.includes(index)} onChange={() => setChosen(chosen.includes(index) ? chosen.filter((item) => item !== index) : [...chosen, index])} />Day {index + 1}, {dayDate(day.date)}
      </label>)}</div></fieldset>
      <button className="planner-primary" aria-disabled={busy || chosen.length === 0 || undefined}>Plan chosen days again</button>
    </form>
    <button type="button" aria-expanded={settings} onClick={() => { setSettings(!settings); setInvalid(""); }}>{settings ? "Close trip settings" : "Change trip settings"}</button>
    {settings && <form key={plan.version} onSubmit={saveSettings} className="planner-form planner-form--narrow" aria-label="Trip settings">
      <PreferenceFields value={plan.itinerary.preferences} />
      <p className="planner-soft planner-wide">Existing stops stay as they are until you plan days again.</p>
      {invalid && <p role="alert" className="planner-invalid planner-wide">{invalid}</p>}
      <div className="planner-wide"><button className="planner-primary" aria-disabled={busy || undefined}>Save settings</button></div>
    </form>}
  </section>;
}

export function HistoryPanel({ plan, busy, onChange }: PanelProps) {
  return <section className="planner-panel" aria-labelledby="plan-history">
    <h4 id="plan-history">Last change and versions</h4>
    {plan.version === 1 ? <p className="planner-soft">This is the first version.</p>
      : plan.changes.length === 0 ? <p className="planner-soft">The last change did not touch any stop.</p>
        : <ul className="planner-changes" aria-label="What the last change did">{plan.changes.map((change) => <li key={`${change.stop_id}-${change.change}`}>{changeText(change)}</li>)}</ul>}
    <details>
      <summary>All versions ({plan.versions.length})</summary>
      <ol className="planner-versions" aria-label="Versions">{plan.versions.toSorted((a, b) => b.version - a.version).map((item) => <li key={item.version}>
        <span>Version {item.version}: {versionLabel(item.operation)}<span className="planner-fine">{new Date(item.created_at).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" })}</span></span>
        {item.version === plan.version ? <strong>Current</strong>
          : <button type="button" aria-disabled={busy || undefined} aria-label={`Restore version ${item.version}`} onClick={() => void onChange({ op: "restore", version: item.version })}>Restore</button>}
      </li>)}</ol>
    </details>
  </section>;
}
