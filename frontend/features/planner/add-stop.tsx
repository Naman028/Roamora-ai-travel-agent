"use client";
import { useState, type FormEvent } from "react";
import { budgetAreaSchema, categorySchema, stopKindSchema, type BudgetArea, type Day, type Operation, type Place } from "./contracts";
import { areaLabels, categoryLabels, fromClock, kindLabels, money, NOT_KNOWN, openingText, toCents } from "./format";
import { MapCredit, Notices, SampleLabel, SourceLine } from "./place-info";
import type { Places } from "./use-planner";

const SHOWN = 12;

function OwnEntry({ day, busy, onAdd }: { day: number; busy: boolean; onAdd: (operation: Operation) => Promise<boolean> }) {
  const [kind, setKind] = useState<"activity" | "meal" | "free" | "reservation">("activity");
  const [area, setArea] = useState<BudgetArea>("activities");
  const [invalid, setInvalid] = useState("");
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const element = event.currentTarget;
    const form = new FormData(element);
    const title = String(form.get("title")).trim();
    const start = fromClock(String(form.get("start")));
    const minutes = String(form.get("duration"));
    if (!title) { setInvalid("Enter a name."); return; }
    if (start !== null && start + Number(minutes || 60) > 24 * 60) { setInvalid("A stop must end on the same day."); return; }
    setInvalid("");
    void onAdd({
      op: "add", day, title, kind, budget_area: area, start, duration_minutes: minutes ? Number(minutes) : null, cost_cents: toCents(String(form.get("cost"))),
      // A booked time must not move when the day is planned again.
      locked: kind === "reservation",
    }).then((saved) => { if (saved) element.reset(); });
  }
  return <form onSubmit={submit} className="planner-form planner-form--narrow" aria-label={`Own stop for day ${day + 1}`}>
    <label className="planner-wide">Type<select value={kind} onChange={(event) => {
      const next = stopKindSchema.parse(event.target.value);
      setKind(next); if (next !== "reservation") setArea(next === "meal" ? "food" : "activities");
    }}>{stopKindSchema.options.map((option) => <option key={option} value={option}>{kindLabels[option]}</option>)}</select></label>
    <label className="planner-wide">Name<input name="title" required maxLength={160} autoComplete="off" /></label>
    <label>Start{kind !== "reservation" && " (optional)"}<input name="start" type="time" required={kind === "reservation"} /></label>
    <label>Minutes<input name="duration" type="number" min={15} max={1440} defaultValue={60} /></label>
    <label>Cost in euros<input name="cost" type="number" min={0} max={1_000_000} step="0.01" placeholder={NOT_KNOWN} /></label>
    <label>Budget area<select value={area} onChange={(event) => setArea(budgetAreaSchema.parse(event.target.value))}>{budgetAreaSchema.options.map((option) => <option key={option} value={option}>{areaLabels[option]}</option>)}</select></label>
    <p className="planner-soft planner-wide">{kind === "reservation" ? "A reservation is locked at its time." : "Without a start time, a free time is found for you."}</p>
    {invalid && <p role="alert" className="planner-invalid planner-wide">{invalid}</p>}
    <div className="planner-wide"><button className="planner-primary" aria-disabled={busy || undefined}>Add to day {day + 1}</button></div>
  </form>;
}

function Candidates({ places, day, date, used, busy, onAdd, onReload }: { places: Places; day: number; date: string; used: Set<string>; busy: boolean; onAdd: (operation: Operation) => void; onReload: () => void }) {
  const [text, setText] = useState("");
  const [category, setCategory] = useState("");
  const wanted = text.trim().toLowerCase();
  const matches = places.items.filter((place) => !used.has(place.id) && (!category || place.category === category) && `${place.name} ${place.area ?? ""}`.toLowerCase().includes(wanted));
  const add = (place: Place) => onAdd({ op: "add", day, place_id: place.id, kind: place.category === "food" ? "meal" : "activity", budget_area: place.category === "food" ? "food" : "activities" });
  return <div>
    <Notices notices={places.notices} label="Notes about places" />
    <div className="planner-form planner-form--narrow">
      <label>Filter by name or area<input type="search" value={text} onChange={(event) => setText(event.target.value)} /></label>
      <label>Category<select value={category} onChange={(event) => setCategory(event.target.value)}><option value="">All</option>{categorySchema.options.map((option) => <option key={option} value={option}>{categoryLabels[option]}</option>)}</select></label>
    </div>
    <p>{matches.length === 0 ? "No places match." : matches.length > SHOWN ? `Showing ${SHOWN} of ${matches.length} places. Use the filter to see others.` : `${matches.length} ${matches.length === 1 ? "place" : "places"}`}</p>
    <ul className="planner-options" aria-label={`Places for day ${day + 1}`}>{matches.slice(0, SHOWN).map((place) => <li key={place.id}>
      <p className="planner-tags"><span className="planner-tag">{categoryLabels[place.category]}</span><SampleLabel source={place.source} /></p>
      <p><strong>{place.name}</strong></p>
      <p className="planner-soft">Area: {place.area ?? NOT_KNOWN} · Open: {openingText(place, date)} · Cost per person: {money(place.cost_cents)}</p>
      <SourceLine source={place.source} />
      <button type="button" aria-disabled={busy || undefined} aria-label={`Add ${place.name} to day ${day + 1}`} onClick={() => add(place)}>Add</button>
    </li>)}</ul>
    <MapCredit sources={matches.slice(0, SHOWN).map((place) => place.source)} />
    <button type="button" aria-disabled={busy || undefined} onClick={onReload}>Load places again</button>
  </div>;
}

export function AddStop({ day, info, places, used, busy, onAdd, onLoadPlaces }: {
  day: number; info: Day; places: Places | null; used: Set<string>; busy: boolean; onAdd: (operation: Operation) => Promise<boolean>; onLoadPlaces: () => void;
}) {
  const [mode, setMode] = useState<"closed" | "own" | "places">("closed");
  const toggle = (next: "own" | "places") => setMode(mode === next ? "closed" : next);
  return <div className="planner-add">
    <button type="button" aria-expanded={mode === "own"} aria-label={`Add your own stop to day ${day + 1}`} onClick={() => toggle("own")}>Add your own</button>
    <button type="button" aria-expanded={mode === "places"} aria-label={`Choose a place for day ${day + 1}`} onClick={() => { toggle("places"); if (mode !== "places" && !places) onLoadPlaces(); }}>Choose a place</button>
    {mode === "own" && <OwnEntry day={day} busy={busy} onAdd={onAdd} />}
    {mode === "places" && (places
      ? <Candidates places={places} day={day} date={info.date} used={used} busy={busy} onAdd={(operation) => void onAdd(operation)} onReload={onLoadPlaces} />
      : <p>{busy ? "Loading places…" : "Places are not loaded."} {!busy && <button type="button" onClick={onLoadPlaces}>Load places</button>}</p>)}
  </div>;
}
