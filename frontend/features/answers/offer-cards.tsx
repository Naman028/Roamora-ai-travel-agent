import { BadgeCheck, BedDouble, CalendarDays, MapPin, Plane, Star, Ticket } from "lucide-react";
import type { Block, Price } from "./blocks";
import type { Words } from "./labels";
import { OutLink } from "./text";

const SHOWN = 6;

function PriceText({ price, words: { say, money } }: { price: Price | null; words: Words }) {
  if (!price) return <span className="answer__soft">{say("no_price")}</span>;
  return <span className="offer__price"><strong>{money(price.amount, price.currency)}</strong>{price.basis ? <span className="answer__soft">{say(price.basis === "night" ? "per_night" : "whole_stay")}</span> : null}</span>;
}

/** The lowest price, but only when all prices mean the same thing. */
export function lowest(prices: (Price | null)[]): number | null {
  const known = prices.filter((price) => price !== null);
  const same = known.every(({ currency, basis }) => currency === known[0].currency && basis === known[0].basis);
  return known.length > 1 && same ? Math.min(...known.map(({ amount }) => amount)) : null;
}

export function HotelCards({ items, words }: Block<"hotels"> & { words: Words }) {
  const { say } = words;
  const best = lowest(items.map((item) => item.price));
  return <section>
    <h2>{say("hotels")}</h2>
    <ul className="offers">{items.slice(0, SHOWN).map((hotel, index) => <li key={index}>
      <span className="answer-day__icon"><BedDouble size={18} aria-hidden="true" /></span>
      <div><h3>{hotel.name}</h3>
        {hotel.location || hotel.rating !== null ? <p className="answer__line">{hotel.location ? <span><MapPin size={15} aria-hidden="true" />{hotel.location}</span> : null}{hotel.rating !== null ? <span><Star size={15} aria-hidden="true" />{say("rating", hotel.rating)}</span> : null}</p> : null}
        {hotel.amenities.length > 0 ? <p className="answer__soft">{hotel.amenities.slice(0, 4).join(" · ")}</p> : null}
        {best !== null && hotel.price?.amount === best ? <span className="answer__tag">{say("lowest")}</span> : null}</div>
      <PriceText price={hotel.price} words={words} />
    </li>)}</ul>
  </section>;
}

export function FlightCards({ items, words }: Block<"flights"> & { words: Words }) {
  const { say, date } = words;
  const best = lowest(items.map((item) => item.price));
  return <section>
    <h2>{say("flights")}</h2>
    <ul className="offers">{items.slice(0, SHOWN).map((flight, index) => <li key={index}>
      <span className="answer-day__icon"><Plane size={18} aria-hidden="true" /></span>
      <div><h3>{flight.route}</h3>
        <p className="answer__line">{flight.carrier ? <span>{flight.carrier}</span> : null}{flight.dates.length > 0 ? <span><CalendarDays size={15} aria-hidden="true" />{flight.dates.map((day) => /^\d{4}-\d{2}-\d{2}$/.test(day) && !Number.isNaN(Date.parse(day)) ? date(day) : day).join(" – ")}</span> : null}</p>
        {best !== null && flight.price?.amount === best ? <span className="answer__tag">{say("lowest")}</span> : null}</div>
      <PriceText price={flight.price} words={words} />
    </li>)}</ul>
  </section>;
}

export function EventCards({ items, words: { say, date } }: Block<"events"> & { words: Words }) {
  return <section>
    <h2>{say("events")}</h2>
    <ul className="offers">{items.slice(0, SHOWN).map((event, index) => {
      const [first, ...more] = event.dates;
      return <li key={index}>
        <span className="answer-day__icon"><Ticket size={18} aria-hidden="true" /></span>
        <div><h3>{event.url ? <OutLink href={event.url} newTab={say("new_tab")}>{event.name}</OutLink> : event.name}</h3>
          <p className="answer__line">{first ? <span><CalendarDays size={15} aria-hidden="true" />{date(first.day)}{first.time ? `, ${first.time}` : ""}{more.length > 0 ? ` ${say("more_dates", more.length)}` : ""}</span> : null}{event.venue ? <span><MapPin size={15} aria-hidden="true" />{event.venue}</span> : null}</p></div>
      </li>;
    })}</ul>
    <p className="answer__fine">{say("source")}: Ticketmaster</p>
  </section>;
}

export function FactCards({ items, words: { say, date } }: Block<"facts"> & { words: Words }) {
  return <section>
    {/* These stand below the "Assistant" heading of a day plan. */}
    <h5>{say("facts")}</h5>
    <ul className="offers">{items.map((fact) => <li key={fact.text}>
      <span className="answer-day__icon"><BadgeCheck size={18} aria-hidden="true" /></span>
      <div><p className="offer__fact">{fact.text}</p><p className="answer__fine">{say("source")}: <OutLink href={fact.url} newTab={say("new_tab")}>{fact.source}</OutLink>, {say("checked", `${date(fact.checked_on)} ${fact.checked_on.slice(0, 4)}`)}</p></div>
    </li>)}</ul>
  </section>;
}
