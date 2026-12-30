"use client";
import { Luggage } from "lucide-react";
import { SavedRow } from "@/components/saved-trips/saved-row";
import type { Article } from "@/features/pictures/use-pictures";
import { PlanForm, type PlanStart } from "./plan-form";
import { PlanView } from "./plan-view";
import { dayDate } from "./format";
import { PAGE_SIZE, type PlannerState } from "./use-planner";
import "./planner.css";

/** Saved day plans, each with a button that deletes it. */
export function PlanList({ planner, articles, onOpen }: { planner: PlannerState; articles?: ReadonlyMap<string, Article | null>; onOpen: (id: string) => void }) {
  const { plans, busy, offset } = planner;
  if (plans === null) return null;
  return <>
    <ul className="saved-rows" aria-label="Your day plans">{plans.map((item) => <SavedRow key={item.id} title={item.title} busy={busy}
      note={`${item.destination} · ${dayDate(item.start_date)} · ${item.days} ${item.days === 1 ? "day" : "days"}`} icon={<Luggage size={21} aria-hidden="true" />} picture={articles?.get(item.destination)?.picture}
      openLabel={`Open day plan ${item.title}`} deleteLabel={`Delete day plan ${item.title}`} question="Delete this plan and its versions?"
      onOpen={() => onOpen(item.id)} onDelete={() => void planner.remove(item.id)} />)}</ul>
    {(offset > 0 || plans.length === PAGE_SIZE) && <nav aria-label="Day plan pages">
      <button type="button" disabled={busy || offset === 0} onClick={() => void planner.loadPlans(offset - PAGE_SIZE)}>Previous</button>
      <span>Page {offset / PAGE_SIZE + 1}</span>
      <button type="button" disabled={busy || plans.length < PAGE_SIZE || offset >= 10000} onClick={() => void planner.loadPlans(offset + PAGE_SIZE)}>Next</button>
    </nav>}
  </>;
}

/** With `start`, the form for a new plan is shown even while another plan is open. */
export function Planner({ planner, start, onShowPlan, onSignedOut }: { planner: PlannerState; start?: PlanStart | "empty"; onShowPlan?: () => void; onSignedOut: () => void }) {
  const { plans, busy, offset, problem, message } = planner;
  const plan = start ? null : planner.plan;
  const shown = (done: boolean) => { if (done) onShowPlan?.(); return done; };
  return <section className="planner" id="day-plans" aria-labelledby="planner-title" aria-busy={busy}>
    <h2 id="planner-title" tabIndex={-1}>Day plans</h2>
    {plan ? <PlanView plan={plan} planner={planner} onSignedOut={onSignedOut} /> : <>
      {plans === null ? busy && <div className="skeleton planner-loading" aria-hidden="true" /> : <>
        {plans.length === 0 && offset === 0 && <p>No day plans yet. Create your first one below.</p>}
        <PlanList planner={planner} onOpen={(id) => void planner.open(id).then(shown)} />
        <div className="planner-panel"><h3>New day plan</h3><PlanForm busy={busy} start={start === "empty" ? undefined : start} onCreate={(input) => planner.create(input).then(shown)} /></div>
      </>}
    </>}
    <div className={plan || problem || busy || message ? "planner-status" : "planner-status planner-status--empty"}>
      {/* Not role="status": the page already has one, for its own messages. */}
      <p aria-live="polite">{problem ? "" : busy ? plans === null ? "Loading your day plans…" : "Working…" : message}</p>
      {problem && <p role="alert">{problem.text}</p>}
      {problem?.retry && <button type="button" onClick={problem.retry}>Try again</button>}
      {problem?.reload && <button type="button" onClick={() => void (plan ? planner.open(plan.id) : planner.loadPlans())}>{plan ? "Load the current plan" : "Reload the list"}</button>}
      {plan && <button type="button" id="plan-undo" aria-disabled={busy || !plan.can_undo || undefined} onClick={() => { if (plan.can_undo) void planner.change({ op: "undo" }); }}>Undo</button>}
    </div>
  </section>;
}
