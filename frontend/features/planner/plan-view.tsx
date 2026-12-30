"use client";
import { useEffect, useRef } from "react";
import type { Notice, PlanDetail } from "./contracts";
import { AssistantPanel } from "./assistant-panel";
import { DayCard } from "./day-card";
import { HotelPanel } from "./hotel-panel";
import { dayDate, hasSampleData, paceLabels, planSources } from "./format";
import { MapCredit, Notices } from "./place-info";
import { BudgetPanel, HistoryPanel, ReplanPanel } from "./plan-panels";
import { SuggestionList } from "./suggestion-list";
import type { PlannerState } from "./use-planner";

export function PlanView({ plan, planner, onSignedOut }: { plan: PlanDetail; planner: PlannerState; onSignedOut: () => void }) {
  const { itinerary } = plan;
  const { days, destination, preferences } = itinerary;
  const { busy } = planner;
  const lastFocus = useRef("");
  const title = useRef<HTMLHeadingElement>(null);
  // Opening the plan, or moving or removing a stop, can take the focused button out of the page. Without this, keyboard users start again at the top.
  useEffect(() => {
    if (document.activeElement !== document.body) return;
    (document.getElementById(lastFocus.current) ?? title.current)?.focus({ preventScroll: true });
  }, [plan.version]);

  const stops = new Map(days.flatMap((day) => day.stops.map((stop) => [stop.id, stop.title] as const)));
  const used = new Set(days.flatMap((day) => day.stops.flatMap((stop) => stop.place ? [stop.place.id] : [])));
  // Sample data has its own banner.
  const notices = plan.notices.filter((notice) => notice.code !== "simulated_data");
  const isLocal = (notice: Notice) => (notice.stop_id !== null && stops.has(notice.stop_id)) || (notice.day !== null && notice.day < days.length);
  const context = (notice: Notice) => [notice.day === null ? "" : `day ${notice.day + 1}`, stops.get(notice.stop_id ?? "") ?? ""].filter(Boolean).join(", ");
  const checks = notices.filter((notice) => isLocal(notice) && notice.severity === "warning").length;
  const change = planner.change;

  return <article className="planner-plan" aria-labelledby="plan-title" onFocusCapture={(event) => { lastFocus.current = event.target.id; }}>
    <header>
      <h3 id="plan-title" ref={title} tabIndex={-1}>{plan.title}</h3>
      <p>{destination.name}, {destination.country} · {dayDate(days[0].date)} to {dayDate(days[days.length - 1].date)} · {preferences.travellers} {preferences.travellers === 1 ? "traveller" : "travellers"} · {paceLabels[preferences.pace]} pace · Version {plan.version}</p>
      <button type="button" aria-disabled={busy || undefined} onClick={() => { if (!busy) { document.getElementById("planner-title")?.focus({ preventScroll: true }); planner.close(); } }}>Close plan</button>
    </header>
    {hasSampleData(plan) && <p className="planner-banner"><strong>Sample data.</strong> This plan contains invented places and prices, marked “Sample data”. Do not use them to book or travel.</p>}
    <Notices label="Notes about the plan" notices={notices.filter((notice) => !isLocal(notice) || notice.severity === "error")} name={(notice) => { const where = context(notice); return where && `${where[0].toUpperCase()}${where.slice(1)}: `; }} />
    {checks > 0 && <p className="planner-soft">{checks} more {checks === 1 ? "thing" : "things"} to check, shown at the days and stops.</p>}
    <nav aria-label="Parts of the plan" className="planner-daynav">
      {days.map((day, index) => <a key={day.date} href={`#plan-day-${index + 1}`}>Day {index + 1}</a>)}
      <a href="#plan-hotel">Hotel</a><a href="#plan-assistant">Assistant</a><a href="#plan-budget">Budget</a><a href="#plan-suggestions">Suggestions</a><a href="#plan-again">Plan again</a><a href="#plan-history">Versions</a>
    </nav>
    <HotelPanel plan={plan} busy={busy} onChange={change} />
    <div className="planner-days">{days.map((day, index) => <DayCard key={day.date} index={index} plan={plan} notices={notices} used={used} planner={planner} />)}</div>
    <MapCredit sources={planSources(plan)} />
    <div className="planner-panels">
      <AssistantPanel key={plan.id} plan={plan} busy={busy} onChange={change} onSignedOut={onSignedOut} />
      <BudgetPanel plan={plan} busy={busy} onChange={change} />
      <section className="planner-panel" aria-labelledby="plan-suggestions">
        <h4 id="plan-suggestions">Suggestions</h4>
        {planner.suggestions
          ? <SuggestionList options={planner.suggestions} itinerary={itinerary} busy={busy} label="Suggestions" empty="No suggestions for this version of the plan." onApply={(operation) => void change(operation)} />
          : <><p className="planner-soft">Ideas to improve this plan, each with its reason.</p><button type="button" id="load-suggestions" aria-disabled={busy || undefined} onClick={() => void planner.loadSuggestions()}>Show suggestions</button></>}
      </section>
      <ReplanPanel plan={plan} busy={busy} onChange={change} />
      <HistoryPanel plan={plan} busy={busy} onChange={change} />
    </div>
  </article>;
}
