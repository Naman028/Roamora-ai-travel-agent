"use client";
import { useState, type FormEvent } from "react";
import type { Operation, Stop } from "./contracts";
import { clock, fromClock, toCents } from "./format";

/** Sends only what the user changed. An emptied cost or note becomes null, which clears it. */
export function StopForm({ stop, busy, onSave, onCancel }: { stop: Stop; busy: boolean; onSave: (operation: Operation) => void; onCancel: () => void }) {
  const [invalid, setInvalid] = useState("");
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const title = String(form.get("title")).trim();
    const start = fromClock(String(form.get("start")));
    const minutes = Number(form.get("duration"));
    const cost = toCents(String(form.get("cost")));
    const note = String(form.get("note")).trim() || null;
    if (!title || start === null) { setInvalid("Enter a name and a start time."); return; }
    if (start + minutes > 24 * 60) { setInvalid("A stop must end on the same day."); return; }
    const changed = {
      ...(title !== stop.title && { title }), ...(start !== stop.start && { start }), ...(minutes !== stop.duration_minutes && { duration_minutes: minutes }),
      ...(cost !== stop.cost_cents && { cost_cents: cost }), ...(note !== stop.note && { note }),
    };
    if (Object.keys(changed).length === 0) onCancel();
    else onSave({ op: "edit", stop_id: stop.id, ...changed });
  }
  return <form onSubmit={submit} className="planner-form planner-form--narrow" aria-label={`Edit ${stop.title}`}>
    <label className="planner-wide">Name<input name="title" required maxLength={160} defaultValue={stop.title} autoFocus /></label>
    <label>Start<input name="start" type="time" required defaultValue={clock(stop.start)} /></label>
    <label>Minutes<input name="duration" type="number" required min={15} max={1440} defaultValue={stop.duration_minutes} /></label>
    <label className="planner-wide">Cost for all travellers in euros (empty: not known)<input name="cost" type="number" min={0} max={1_000_000} step="0.01" defaultValue={stop.cost_cents === null ? "" : stop.cost_cents / 100} /></label>
    <label className="planner-wide">Note<textarea name="note" maxLength={500} rows={2} defaultValue={stop.note ?? ""} /></label>
    <p className="planner-soft planner-wide">Planning this day again recalculates the cost you type here, unless the stop is locked.</p>
    {invalid && <p role="alert" className="planner-invalid planner-wide">{invalid}</p>}
    <div className="planner-wide"><button className="planner-primary" aria-disabled={busy || undefined}>Save stop</button><button type="button" onClick={onCancel}>Cancel</button></div>
  </form>;
}
