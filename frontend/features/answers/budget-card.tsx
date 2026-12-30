"use client";
import { BedDouble, Bus, PiggyBank, Ticket, Utensils, type LucideIcon } from "lucide-react";
import { useState } from "react";
import { BUDGET_AREAS, type Block, type BudgetArea } from "./blocks";
import type { Words } from "./labels";

/** A common rule of thumb for city trips, in percent. The rest goes to the reserve, so the parts always add up. */
const SHARES: Record<Exclude<BudgetArea, "reserve">, number> = { stay: 40, meals: 25, activities: 15, transport: 10 };
const icons: Record<BudgetArea, LucideIcon> = { stay: BedDouble, meals: Utensils, activities: Ticket, transport: Bus, reserve: PiggyBank };

export function split(total: number): Record<BudgetArea, number> {
  const part = (percent: number) => Math.round((total * percent) / 100);
  const parts = { stay: part(SHARES.stay), meals: part(SHARES.meals), activities: part(SHARES.activities), transport: part(SHARES.transport) };
  return { ...parts, reserve: total - parts.stay - parts.meals - parts.activities - parts.transport };
}

export function BudgetPlanner({ place, days, total, currency, found, words: { say, money }, onAsk }: Block<"budget"> & { words: Words; onAsk?: (question: string) => void }) {
  const [amount, setAmount] = useState(total);
  const step = 10 ** Math.max(0, Math.floor(Math.log10(total)) - 1);
  const parts = split(amount);
  return <section>
    <h2>{say("budget_title")}</h2>
    <div className="answer__box">
      <div className="budget-total"><span aria-hidden="true">{say("budget_total")}</span><output>{money(amount, currency)}</output>
        <input type="range" aria-label={say("budget_total")} min={total % step || step} max={total * 3} step={step} value={amount} aria-valuetext={money(amount, currency)} onChange={(event) => setAmount(Number(event.target.value))} />
      </div>
      <div className="budget-bar" aria-hidden="true">{BUDGET_AREAS.map((area) => <span key={area} data-area={area} style={{ flexGrow: parts[area] }} />)}</div>
      <dl className="budget-parts">{BUDGET_AREAS.map((area) => {
        const Icon = icons[area];
        const price = found[area];
        return <div key={area}><dt><i data-area={area} aria-hidden="true" /><Icon size={17} aria-hidden="true" />{say(area)}{price ? <span className="answer__soft">{say("price_found", money(price, currency))}</span> : null}</dt><dd>{money(parts[area], currency)}</dd></div>;
      })}
        <div className="budget-parts__day"><dt>{say("per_day")}</dt><dd>{money(Math.round(amount / days), currency)}</dd></div>
      </dl>
      {onAsk && place && amount !== total ? <button type="button" className="button button--secondary" onClick={() => onAsk(`Plan a ${days}-day trip to ${place} with a budget of ${currency} ${amount}.`)}>{say("ask_budget", money(amount, currency))}</button> : null}
    </div>
    <p className="answer__fine">{say("budget_note")}</p>
  </section>;
}
