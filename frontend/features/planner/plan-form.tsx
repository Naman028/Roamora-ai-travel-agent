"use client";
import { useState, type FormEvent } from "react";
import { MAX_DAYS, type PlanInput } from "./contracts";
import { toCents } from "./format";
import { PreferenceFields, readPreferences } from "./preference-fields";

export type PlanStart = { destination: string; days: number };

export function PlanForm({ busy, start, onCreate }: { busy: boolean; start?: PlanStart; onCreate: (input: PlanInput) => Promise<boolean> }) {
  const [invalid, setInvalid] = useState("");
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const text = (name: string) => String(form.get(name)).trim();
    const preferences = readPreferences(form);
    if (typeof preferences === "string") { setInvalid(preferences); return; }
    if (!text("destination")) { setInvalid("Enter a destination."); return; }
    setInvalid("");
    void onCreate({
      title: text("title") || text("destination"), destination: text("destination"), country: text("country").toUpperCase() || null,
      start_date: text("start_date"), days: Number(text("days")), budget: { total_cents: toCents(text("budget")), areas: {} }, preferences,
    });
  }
  return <form onSubmit={submit} className="planner-form" aria-label="New day plan">
    <label>Destination<input name="destination" required maxLength={120} defaultValue={start?.destination} autoComplete="off" /></label>
    <label>Country code (optional)<input name="country" placeholder="DE" maxLength={2} pattern="[A-Za-z]{2}" title="Two letters, for example DE" autoComplete="off" /></label>
    <label>Start date<input name="start_date" type="date" required /></label>
    <label>Number of days (up to {MAX_DAYS})<input name="days" type="number" required min={1} max={MAX_DAYS} defaultValue={start?.days ?? 3} /></label>
    <label>Total budget in euros (optional)<input name="budget" type="number" min={0} max={1_000_000} step="0.01" /></label>
    <label>Plan name (optional)<input name="title" maxLength={120} autoComplete="off" /></label>
    <PreferenceFields />
    {invalid && <p role="alert" className="planner-invalid planner-wide">{invalid}</p>}
    <div className="planner-wide"><button className="planner-primary" aria-disabled={busy || undefined}>Create day plan</button></div>
  </form>;
}
