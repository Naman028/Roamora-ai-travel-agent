"use client";
import { useRef, useState, type FormEvent } from "react";
import { SAFETY_LINE } from "@/components/chat/chat-composer";
import { request, WorkspaceError } from "@/features/account/request";
import { assistantReplySchema, planDetailSchema, type AssistantReply, type Operation, type Place, type PlanDetail } from "./contracts";
import { changeText, money, noticeText, operationText } from "./format";
import { ExternalLink } from "./place-info";
import { operationInput, plansPath, refusal } from "./use-planner";

const KEPT = 4;
// Defined once: a new function on every render would scroll again with every key press.
const scrollToTop = (element: HTMLElement | null) => element?.scrollIntoView?.({ block: "start" });
const UNAVAILABLE = "The assistant does not answer right now. You can still change the plan yourself.";
type Proposal = { operation: Operation; version: number; preview: PlanDetail | null; problem: string; done: "" | "Applied" | "Discarded" };
type Exchange = { id: string; question: string; answer: string; proposal: Proposal | null };

/** Plain text with line breaks. Only https addresses become links. */
export function AssistantText({ text }: { text: string }) {
  return <div className="preserve-lines">{text.split(/(https:\/\/[^\s<>"')\]]*[^\s<>"')\].,;:!?])/).map((part, index) =>
    index % 2 === 1 ? <ExternalLink key={index} href={part}>{part}</ExternalLink> : part)}</div>;
}

function placeOf(operation: Operation, plan: PlanDetail | null): Place | null {
  const id = "place_id" in operation ? operation.place_id : null;
  return plan?.itinerary.days.flatMap((day) => day.stops).find((stop) => stop.place?.id === id)?.place ?? null;
}

function ProposalCard({ proposal, plan, busy, onApply, onDiscard }: { proposal: Proposal; plan: PlanDetail; busy: boolean; onApply: () => void; onDiscard: () => void }) {
  const { operation, preview, problem, done } = proposal;
  if (done) return <p><strong>{done}.</strong></p>;
  if (problem || !preview) return <p>{problem}</p>;
  const cost = preview.budget_summary.planned_cents;
  const problems = [...new Set(preview.notices.filter((notice) => notice.severity === "error").map(noticeText))];
  return <div className="planner-proposal">
    <p><strong>Proposed change: {operationText(operation, plan.itinerary, placeOf(operation, preview))}</strong></p>
    {preview.changes.length > 0 && <ul className="planner-changes" aria-label="What would change">{preview.changes.map((change) => <li key={`${change.stop_id}-${change.change}`}>{changeText(change)}</li>)}</ul>}
    {cost !== plan.budget_summary.planned_cents && proposal.version === plan.version && <p>Planned cost: {money(plan.budget_summary.planned_cents)} now, {money(cost)} after.</p>}
    {problems.map((text) => <p key={text} className="planner-invalid">Problem in the changed plan: {text}</p>)}
    {proposal.version === plan.version
      ? <><p className="planner-soft">Nothing is changed yet.</p><button type="button" className="planner-primary" aria-disabled={busy || undefined} onClick={busy ? undefined : onApply}>Apply</button></>
      : <p>The plan has changed since this proposal. Ask again to get a new one.</p>}
    <button type="button" onClick={onDiscard}>Discard</button>
  </div>;
}

/** Has its own request state: a slow or missing assistant never blocks the plan. */
export function AssistantPanel({ plan, busy, onChange, onSignedOut }: { plan: PlanDetail; busy: boolean; onChange: (operation: Operation) => Promise<boolean>; onSignedOut: () => void }) {
  const [question, setQuestion] = useState("");
  const [waiting, setWaiting] = useState(0);
  const pending = useRef(new Set<string>());
  const [emergency, setEmergency] = useState("");
  const [exchanges, setExchanges] = useState<Exchange[]>([]);
  const path = `${plansPath}/${plan.id}`;

  async function propose(reply: AssistantReply): Promise<Proposal | null> {
    const { operation } = reply;
    if (reply.kind !== "proposal" || !operation) return null;
    const proposal: Proposal = { operation, version: plan.version, preview: null, problem: "", done: "" };
    try { return { ...proposal, preview: await request(`${path}/preview`, planDetailSchema, "POST", operationInput(plan, operation)) }; }
    catch (error) {
      if (error instanceof WorkspaceError && error.status === 401) throw error;
      return { ...proposal, problem: `${refusal(error) ?? "The preview could not be loaded, so this change is not offered."} Nothing was changed.` };
    }
  }
  async function ask(event: FormEvent) {
    event.preventDefault();
    const message = question.trim();
    // A second message may be a call for help, so only the same message is held back while an answer is on its way.
    if (!message || pending.current.has(message)) return;
    pending.current.add(message); setWaiting(pending.current.size); setEmergency("");
    const answer = (text: string, proposal: Proposal | null) =>
      setExchanges((current) => [{ id: crypto.randomUUID(), question: message, answer: text, proposal }, ...current].slice(0, KEPT));
    try {
      const reply = await request(`${path}/assistant`, assistantReplySchema, "POST", { message });
      if (reply.kind === "emergency") setEmergency(reply.message);
      else answer(reply.message, await propose(reply));
      setQuestion((current) => current.trim() === message ? "" : current);
    } catch (error) {
      if (error instanceof WorkspaceError && error.status === 401) { onSignedOut(); return; }
      answer(refusal(error) ?? UNAVAILABLE, null);
    } finally { pending.current.delete(message); setWaiting(pending.current.size); }
  }
  const finish = (id: string, done: Proposal["done"]) => setExchanges((current) => current.map((item) => item.id === id && item.proposal ? { ...item, proposal: { ...item.proposal, done } } : item));

  return <section className="planner-panel planner-assistant" aria-labelledby="plan-assistant">
    <h4 id="plan-assistant">Assistant</h4>
    {emergency && <div role="alert" className="planner-emergency" ref={scrollToTop}><AssistantText text={emergency} /></div>}
    <form onSubmit={(event) => void ask(event)}>
      <label>Ask or change your plan<textarea value={question} onChange={(event) => setQuestion(event.target.value)} required maxLength={1000} rows={2} /></label>
      <button className="planner-primary">Send</button>
      <p className="planner-soft">{SAFETY_LINE}</p>
      {waiting > 0 && <p className="planner-soft" role="status">Waiting for an answer… This can take up to two minutes. You can keep working on the plan or send another message.</p>}
    </form>
    <div aria-live="polite">{exchanges.map((item) => <article key={item.id} className="planner-exchange" aria-label={`Answer to: ${item.question}`}>
      <p className="planner-soft">You: {item.question}</p>
      <AssistantText text={item.answer} />
      {item.proposal && <ProposalCard proposal={item.proposal} plan={plan} busy={busy} onDiscard={() => finish(item.id, "Discarded")}
        onApply={() => { if (item.proposal) void onChange(item.proposal.operation).then((saved) => { if (saved) finish(item.id, "Applied"); }); }} />}
    </article>)}</div>
  </section>;
}
