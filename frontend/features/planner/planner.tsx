"use client";
import { PlanForm } from "./plan-form";
import { PlanView } from "./plan-view";
import { dayDate } from "./format";
import { PAGE_SIZE, usePlanner } from "./use-planner";
import "./planner.css";

export function Planner({ onSignedOut }: { onSignedOut: () => void }) {
  const planner = usePlanner(onSignedOut);
  const { plans, plan, busy, offset, problem, message } = planner;
  return <section className="planner" id="day-plans" aria-labelledby="planner-title" aria-busy={busy}>
    <h2 id="planner-title" tabIndex={-1}>Day plans</h2>
    {plan ? <PlanView plan={plan} planner={planner} onSignedOut={onSignedOut} /> : <>
      {plans === null ? busy && <div className="skeleton planner-loading" aria-hidden="true" /> : <>
        {plans.length === 0 && offset === 0 && <p>No day plans yet. Create your first one below.</p>}
        <ul className="planner-list" aria-label="Your day plans">{plans.map((item) => <li key={item.id}>
          <button type="button" aria-disabled={busy || undefined} aria-label={`Open day plan ${item.title}`} onClick={() => void planner.open(item.id)}>
            <strong>{item.title}</strong><span>{item.destination} · {dayDate(item.start_date)} · {item.days} {item.days === 1 ? "day" : "days"}</span>
          </button>
          <button type="button" aria-disabled={busy || undefined} aria-label={`Delete day plan ${item.title}`} onClick={() => {
            if (!busy && window.confirm(`Permanently delete the day plan "${item.title}" and all its versions?`)) void planner.remove(item.id);
          }}>Delete</button>
        </li>)}</ul>
        {(offset > 0 || plans.length === PAGE_SIZE) && <nav aria-label="Day plan pages">
          <button type="button" disabled={busy || offset === 0} onClick={() => void planner.loadPlans(offset - PAGE_SIZE)}>Previous</button>
          <span>Page {offset / PAGE_SIZE + 1}</span>
          <button type="button" disabled={busy || plans.length < PAGE_SIZE || offset >= 10000} onClick={() => void planner.loadPlans(offset + PAGE_SIZE)}>Next</button>
        </nav>}
        <div className="planner-panel"><h3>New day plan</h3><PlanForm busy={busy} onCreate={planner.create} /></div>
      </>}
    </>}
    <div className={plan || problem || busy || message ? "planner-status" : "planner-status planner-status--empty"}>
      {/* Not role="status": the workspace already has one, for its own messages. */}
      <p aria-live="polite">{problem ? "" : busy ? plans === null ? "Loading your day plans…" : "Working…" : message}</p>
      {problem && <p role="alert">{problem.text}</p>}
      {problem?.retry && <button type="button" onClick={problem.retry}>Try again</button>}
      {problem?.reload && <button type="button" onClick={() => void (plan ? planner.open(plan.id) : planner.loadPlans())}>{plan ? "Load the current plan" : "Reload the list"}</button>}
      {plan && <button type="button" id="plan-undo" aria-disabled={busy || !plan.can_undo || undefined} onClick={() => { if (plan.can_undo) void planner.change({ op: "undo" }); }}>Undo</button>}
    </div>
  </section>;
}
