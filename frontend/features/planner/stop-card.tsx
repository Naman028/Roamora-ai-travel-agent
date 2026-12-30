"use client";
import { ArrowDown, ArrowUp, Lock, LockOpen, Pencil, Shuffle, Trash2 } from "lucide-react";
import { useState, type ReactNode } from "react";
import { TravelLine } from "@/features/map/travel";
import type { Notice, Operation, PlanDetail, Stop } from "./contracts";
import { clock, dayDate, duration, isMealGap, kindLabels, money, NOT_KNOWN, openingText } from "./format";
import { ExternalLink, Notices, PlacePicture, SampleLabel, SourceLine } from "./place-info";
import { StopForm } from "./stop-form";
import { SuggestionList } from "./suggestion-list";
import type { PlannerState } from "./use-planner";

/** Stays focusable while a request runs, so keyboard users keep their place. */
function StopAction({ id, label, off, busy, pressed, onClick, children }: { id: string; label: string; off?: boolean; busy: boolean; pressed?: boolean; onClick: () => void; children: ReactNode }) {
  const inactive = off || busy;
  return <button id={id} type="button" aria-label={label} title={label} aria-disabled={inactive || undefined} aria-expanded={pressed} onClick={inactive ? undefined : onClick}>{children}</button>;
}

export function StopCard({ stop, day, position, plan, notices, planner }: { stop: Stop; day: number; position: number; plan: PlanDetail; notices: Notice[]; planner: PlannerState }) {
  const [editing, setEditing] = useState(false);
  const [target, setTarget] = useState(day);
  const { busy } = planner;
  const { days, preferences } = plan.itinerary;
  const order = days[day].stops.map((item) => item.id);
  const alternatives = planner.alternatives?.stopId === stop.id ? planner.alternatives : null;
  const { place } = stop;
  const mealGap = isMealGap(stop);
  const way = plan.legs.find((leg) => leg.to_stop === stop.id);
  const change = (operation: Operation) => void planner.change(operation);
  const swap = (step: 1 | -1) => {
    const next = [...order];
    [next[position], next[position + step]] = [next[position + step], next[position]];
    change({ op: "reorder", day, stop_ids: next });
  };
  const closeForm = () => { setEditing(false); document.getElementById(`${stop.id}-edit`)?.focus(); };
  return <li className="planner-stop">
    {way ? <p className="planner-travel">{way.from_stop === null && <span className="planner-fine">From your hotel</span>}<TravelLine way={way} /></p>
      : position > 0 && !mealGap && <p className="planner-travel">Travel time: {stop.travel_before_minutes === null ? NOT_KNOWN : `about ${duration(stop.travel_before_minutes)}`}</p>}
    <article aria-label={stop.title}>
      <p className="planner-time">{clock(stop.start)}–{clock(stop.start + stop.duration_minutes)}</p>
      <h5>{stop.title}</h5>
      <p className="planner-tags">
        {stop.kind !== "activity" && <span className="planner-tag">{mealGap ? "Free meal time" : kindLabels[stop.kind]}</span>}
        {stop.locked && <span className="planner-tag">Locked</span>}
        <SampleLabel source={place?.source} />
      </p>
      {place && <PlacePicture place={place} />}
      {mealGap ? <p className="planner-soft">Time kept free to eat where you like.</p> : <dl className="planner-facts">
        {place && place.name !== stop.title && <div><dt>Place</dt><dd>{place.name}</dd></div>}
        {place && <div><dt>Area</dt><dd>{place.area ?? NOT_KNOWN}</dd></div>}
        {place && <div><dt>Open</dt><dd>{openingText(place, days[day].date)}</dd></div>}
        <div><dt>Cost</dt><dd>{money(stop.cost_cents)}{stop.cost_cents !== null && preferences.travellers > 1 && " for all"}</dd></div>
      </dl>}
      {stop.note && <p className="preserve-lines">{stop.note}</p>}
      {place && <SourceLine source={place.source} />}
      {place?.link && <p className="planner-fine"><ExternalLink href={place.link}>Website of {place.name}</ExternalLink></p>}
      <Notices notices={notices} label={`Notes about ${stop.title}`} />
      <div className="planner-actions" role="group" aria-label={`Change ${stop.title}`}>
        <StopAction id={`${stop.id}-lock`} busy={busy} label={`${stop.locked ? "Unlock" : "Lock"} ${stop.title}`} onClick={() => change({ op: "set_lock", stop_id: stop.id, locked: !stop.locked })}>{stop.locked ? <Lock size={18} aria-hidden /> : <LockOpen size={18} aria-hidden />}</StopAction>
        <StopAction id={`${stop.id}-edit`} busy={busy} pressed={editing} label={`Edit ${stop.title}`} onClick={() => setEditing(!editing)}><Pencil size={18} aria-hidden /></StopAction>
        <StopAction id={`${stop.id}-up`} busy={busy} off={position === 0 || stop.locked} label={`Move ${stop.title} up`} onClick={() => swap(-1)}><ArrowUp size={18} aria-hidden /></StopAction>
        <StopAction id={`${stop.id}-down`} busy={busy} off={position === order.length - 1 || stop.locked} label={`Move ${stop.title} down`} onClick={() => swap(1)}><ArrowDown size={18} aria-hidden /></StopAction>
        <StopAction id={`${stop.id}-alternatives`} busy={busy} off={stop.locked} pressed={alternatives !== null} label={`Alternatives to ${stop.title}`} onClick={() => alternatives ? planner.closeAlternatives() : void planner.loadAlternatives(stop.id)}><Shuffle size={18} aria-hidden /></StopAction>
        <StopAction id={`${stop.id}-remove`} busy={busy} off={stop.locked} label={`Remove ${stop.title}`} onClick={() => change({ op: "remove", stop_id: stop.id })}><Trash2 size={18} aria-hidden /></StopAction>
      </div>
      {editing && <>
        <StopForm key={plan.version} stop={stop} busy={busy} onCancel={closeForm} onSave={(operation) => void planner.change(operation).then((saved) => { if (saved) closeForm(); })} />
        {days.length > 1 && (stop.locked ? <p className="planner-soft">Unlock this stop to move it to another day.</p> : <form className="planner-move" onSubmit={(event) => { event.preventDefault(); if (target !== day) change({ op: "move", stop_id: stop.id, day: target }); }}>
          <label>Move to<select value={target} onChange={(event) => setTarget(Number(event.target.value))}>
            {days.map((item, index) => <option key={item.date} value={index}>{index === day ? `Day ${index + 1} (now)` : `Day ${index + 1}, ${dayDate(item.date)}`}</option>)}
          </select></label>
          <button aria-disabled={busy || target === day || undefined}>Move</button>
        </form>)}
      </>}
      {alternatives && <section aria-label={`Alternatives to ${stop.title}`}>
        <SuggestionList options={alternatives} itinerary={plan.itinerary} busy={busy} label="Alternatives" empty="No alternative fits here." onApply={change} />
        <button type="button" onClick={() => { planner.closeAlternatives(); document.getElementById(`${stop.id}-alternatives`)?.focus(); }}>Close alternatives</button>
      </section>}
    </article>
  </li>;
}
