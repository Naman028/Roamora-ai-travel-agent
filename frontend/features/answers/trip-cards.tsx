"use client";
import { CalendarDays, MapPin, MapPinned, Moon, Sun, Sunrise, Thermometer, Users, Wallet, type LucideIcon } from "lucide-react";
import { useState, type ReactNode } from "react";
import { articleNear, placeTitles, useArticles } from "@/features/pictures/use-pictures";
import type { Block } from "./blocks";
import type { Words } from "./labels";
import { asked, Credits, Photo } from "./place-cards";
import { OutLink } from "./text";
import { tripPlaces, type DayPart } from "./trip";

function Fact({ Icon, name, children }: { Icon: LucideIcon; name: string; children: ReactNode }) {
  return <div><Icon size={20} strokeWidth={1.7} aria-hidden="true" /><dt>{name}</dt><dd>{children}</dd></div>;
}

export function TripFacts({ place, days, budget, travellers, temperature, words: { say, money, number } }: Block<"trip"> & { words: Words }) {
  return <dl className="trip-overview">
    <Fact Icon={CalendarDays} name={say("duration")}>{number(days, "day")}</Fact>
    {budget ? <Fact Icon={Wallet} name={say("budget")}>{money(budget.amount, budget.currency)}</Fact> : null}
    {place ? <Fact Icon={MapPin} name={say("destination")}>{place}</Fact> : null}
    {travellers ? <Fact Icon={Users} name={say("travellers")}>{travellers}</Fact> : null}
    {temperature !== null ? <Fact Icon={Thermometer} name={say("weather_now")}>{number(temperature, "celsius")}</Fact> : null}
  </dl>;
}

const parts: Record<DayPart, LucideIcon> = { morning: Sunrise, afternoon: Sun, evening: Moon };

export function ItineraryCard({ place: city, days, food, words, onOpenMap }: Block<"itinerary"> & { words: Words; onOpenMap?: ((day: number) => void) | null }) {
  const [chosen, setChosen] = useState(days[0]?.day);
  const shown = days.find(({ day }) => day === chosen) ?? days[0];
  const { say } = words;
  const first = city ? asked(city, tripPlaces(days)) : [];
  const here = shown?.items.flatMap(({ place }) => place && place !== city ? [place] : []) ?? [];
  // The same list as the card of the city. Only a later day of a long trip needs one more request, when it is opened.
  const known = useArticles(city ? placeTitles(first, city) : []);
  useArticles(city ? placeTitles(here.filter((name) => !first.includes(name)), city).slice(1) : []);
  if (!shown) return null;
  const loading = city !== null && here.length > 0 && !placeTitles(here, city).every((title) => known.has(title));
  const items = shown.items.map((item) => ({ ...item, article: city && item.place && item.place !== city ? articleNear(known, item.place, city) : null }));
  const found = items.flatMap(({ place, article }) => place && article ? [{ name: place, article }] : []);
  return <section>
    <h2>{say("itinerary")}</h2>
    <div className="answer__box">
      {days.length > 1 ? <div className="answer-tabs" role="group" aria-label={say("itinerary")}>
        {days.map(({ day }) => <button key={day} type="button" className="plain" aria-pressed={day === shown.day} onClick={() => setChosen(day)}>{say("day", day)}</button>)}
      </div> : null}
      {days.length === 1 ? <h3>{say("day", shown.day)}</h3> : null}
      <ol className={loading || found.length > 0 ? "answer-day answer-day--photos" : "answer-day"} aria-busy={loading}>{items.map(({ part, text, place, article }, index) => {
        const Icon = part ? parts[part] : MapPin;
        return <li key={`${shown.day}-${index}`}>
          {article?.picture ? <Photo picture={article.picture} width={132} height={96} className="answer-day__photo" />
            : <span className={loading ? "answer-day__icon skeleton" : "answer-day__icon"}><Icon size={18} aria-hidden="true" /></span>}
          <div>{part ? <span className="answer__soft">{say(part)}</span> : null}<strong>{text}</strong>
            {article?.text ? <p className="answer__soft">{article.text} <OutLink href={article.page} newTab={say("new_tab")}>Wikipedia<span className="visually-hidden">: {place}</span></OutLink></p> : null}</div>
        </li>;
      })}</ol>
      {onOpenMap ? <button type="button" className="button button--secondary" onClick={() => onOpenMap(shown.day)}><MapPinned size={17} aria-hidden="true" />{say("show_map")}</button> : null}
    </div>
    {food.length > 0 ? <p className="answer__soft">{say("food", food.join(", "))}</p> : null}
    {found.length > 0 ? <Credits articles={found} words={words} /> : null}
  </section>;
}

export function Unchecked({ lines, words: { say } }: Block<"unchecked"> & { words: Words }) {
  return <details><summary>{say("unchecked", lines.length)}</summary><ul>{lines.map((line) => <li key={line}>{line}</li>)}</ul></details>;
}
