"""Answers written by the backend from provider data, without any text from the model.

The model says what the user wants. Prices, sums, comparisons and yes or no come from here,
so no unsupported remark can stand next to a verified value.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from pydantic import Field

from backend.fine_tuning.v2.answer_language import (
    ANSWER,
    CHEAPER,
    CLOTHES,
    FEATURES,
    HUMIDITY,
    RAIN,
    RECOMMENDED,
    SNOW,
    WIND,
    asked_position,
)
from backend.fine_tuning.v2.candidate_contracts import PreparedApplicationState
from backend.fine_tuning.v2.candidate_evidence import ProviderEvidence
from backend.fine_tuning.v2.contracts import LanguageCode, StrictModel
from backend.fine_tuning.v2.safeguard_language import TEXT
from backend.fine_tuning.v2.safeguards import asked_rank, asks_affordability

LISTED = 5
POSSIBLE = 30  # percent; from here on "no rain" would be misleading, even under a cloudy symbol


def money(value: Decimal | float, currency: str) -> str:
    amount = f"{value:.2f}".removesuffix(".00")
    return f"€{amount}" if currency == "EUR" else f"{amount} {currency}"


# Weather


class Reading(StrictModel):
    """Measured or forecast weather. A value the provider did not give stays ``None``."""

    when: str  # "now", "today", "tomorrow" or an ISO date
    low: int
    high: int
    condition: str
    humidity: int | None = None
    wind: int | None = None  # km/h
    rain: bool | None = None
    snow: bool | None = None
    chance: int | None = None

    def facts(self) -> dict[str, str]:
        values = {"temperature": f"{self.low} °C" if self.low == self.high else f"{self.low} – {self.high} °C", "condition": self.condition}
        for key, value, unit in (("humidity", self.humidity, "%"), ("wind", self.wind, " km/h"), ("rain_chance", self.chance, "%")):
            if value is not None:
                values[key] = f"{value}{unit}"
        return values


def daily_readings(slots: list[dict[str, Any]], today: date) -> dict[date, Reading]:
    """One reading per local day from 3-hour forecasts."""
    days: dict[date, list[dict[str, Any]]] = {}
    for slot in slots:
        days.setdefault(date.fromisoformat(slot["local_date"]), []).append(slot)
    result = {}
    for day, rows in days.items():
        wet = [row for row in rows if row["precipitation"]]
        described = [row["description"] for row in wet or rows]
        temperatures = [round(row["temperature"]) for row in rows]
        chances = [row["chance"] for row in rows if row.get("chance") is not None]
        names = {today: "today", today + timedelta(days=1): "tomorrow"}
        result[day] = Reading(
            when=names.get(day, day.isoformat()),
            low=min(temperatures),
            high=max(temperatures),
            condition=max(described, key=described.count),
            humidity=round(sum(row["humidity"] for row in rows) / len(rows)),
            wind=round(max(row["wind_speed"] for row in rows) * 3.6),
            snow=any(row.get("snow") for row in wet),
            rain=any(not row.get("snow") for row in wet),
            chance=round(max(chances) * 100) if chances else None,
        )
    return result


def _when(reading: Reading, language: LanguageCode) -> str:
    return ANSWER[reading.when][language] if reading.when in ANSWER else reading.when


def weather_answer(message: str, readings: list[Reading], language: LanguageCode, *, ends: date | None = None, forecast_missing: bool = False, place: str | None = None) -> str:
    """Verdict first, then the values, then what to wear."""
    text = message.casefold()
    # Asked about now or today, the verdict is about today; tomorrow only follows as a value.
    known = [item for item in readings if item.rain is not None and (readings[0].when != "now" or item.when == "today")]
    lines = []

    def verdict(key: str, items: list[Reading]) -> None:
        if items:
            lines.append(ANSWER[key][language].format(x=", ".join(_when(item, language) for item in items)))

    rainy, snowy = ([item for item in known if getattr(item, key)] for key in ("rain", "snow"))
    maybe = [item for item in known if (item.chance or 0) >= POSSIBLE]
    if maybe and not rainy and not snowy and (RAIN.search(text) or SNOW.search(text)):
        verdict("wet_maybe", maybe)
    elif SNOW.search(text):
        verdict("snow" if snowy else "snow_no", snowy or known)
        verdict("rain_yes", rainy)
    elif RAIN.search(text):
        verdict("rain_yes" if rainy else "rain_no", rainy or ([] if snowy else known))
        verdict("snow", snowy)
    windy = bool(WIND.search(text))
    for item in readings:
        parts = [item.facts()["temperature"], item.condition]
        for key, value in (("humidity", item.humidity), ("chance", item.chance or None), ("wind", item.wind if windy else None)):
            if value is not None:
                parts.append(ANSWER[key][language].format(x=value))
        if HUMIDITY.search(text) and item.humidity is not None:
            parts.insert(0, parts.pop(2))
        lines.append(f"{_when(item, language)}: {', '.join(parts)}.")
    if forecast_missing:
        lines.append(ANSWER["forecast_missing"][language])
    if ends:
        lines.append(ANSWER["forecast_ends"][language].format(x=ends.isoformat()))
    advice = []
    if CLOTHES.search(text) or not any(words.search(text) for words in (RAIN, SNOW, HUMIDITY, WIND)):
        middle = (min(item.low for item in readings) + max(item.high for item in readings)) / 2
        advice.append(next(key for limit, key in ((5, "wear_winter"), (13, "wear_jacket"), (19, "wear_light"), (27, "wear_summer"), (99, "wear_hot")) if middle < limit))
    if any(item.rain or not item.snow and (item.chance or 0) >= POSSIBLE for item in readings):
        advice.append("umbrella")
    if advice:
        lines.append(" ".join(ANSWER[key][language] for key in advice))
    if place:
        lines.append(ANSWER["source"][language].format(x=place))
    return "\n".join(lines)


# Hotels


class Stay(StrictModel):
    nights: int = Field(ge=1)
    guests: int = Field(ge=1)
    guests_stated: bool


def stay_of(travel: PreparedApplicationState) -> Stay:
    assert travel.check_in and travel.check_out
    return Stay(nights=(travel.check_out - travel.check_in).days, guests=travel.travellers or 1, guests_stated=travel.travellers is not None)


def _rating(item: ProviderEvidence) -> float:
    return float(item.facts.get("rating", 0))


def _priced(items: list[ProviderEvidence]) -> list[ProviderEvidence]:
    """Cheapest first. Another currency than the first hotel's cannot be compared, so it is left out."""
    priced = [item for item in items if item.quote_amount is not None]
    return sorted((item for item in priced if item.quote_currency == priced[0].quote_currency), key=lambda item: item.quote_amount or 0)


def in_order(items: list[ProviderEvidence]) -> list[ProviderEvidence]:
    """The order shown to the user, which is what "the second one" refers to."""
    priced = _priced(items)
    return [*priced, *(item for item in items if item not in priced)]


def suggestion(items: list[ProviderEvidence], budget: Decimal | None) -> ProviderEvidence | None:
    """Best rating within the budget, or in the cheaper half of the list when there is no budget."""
    priced = _priced(items)
    pool = [item for item in priced if item.quote_amount is not None and item.quote_amount <= budget] if budget is not None else priced[: (len(priced) + 1) // 2]
    rated = [item for item in pool if _rating(item)]
    return max(rated, key=_rating) if rated and len(items) > 1 else None


def hotel_line(item: ProviderEvidence, stay: Stay, language: LanguageCode, taxes: dict[str, Decimal]) -> str:
    name, total, currency = item.facts["name"], item.quote_amount, item.quote_currency
    if total is None or currency is None:
        parts = [ANSWER["no_price"][language]]
    else:
        parts = [
            ANSWER["total_one" if stay.nights == 1 else "total_many"][language].format(total=money(total, currency), n=stay.nights, night=money(total / stay.nights, currency))
        ]
        if stay.guests > 1:
            parts.append(ANSWER["per_person"][language].format(x=money(total / stay.guests, currency)))
        if tax := taxes.get(item.resource.resource_id):
            parts.append(ANSWER["taxes_in"][language].format(x=money(tax, currency)))
    if "rating" in item.facts:
        parts.append(ANSWER["rating"][language].format(x=item.facts["rating"]))
    return f"{name} – {', '.join(parts)}"


def budget_of(travel: PreparedApplicationState, items: list[ProviderEvidence]) -> Decimal | None:
    """The stated budget, only if it is in the currency of the prices."""
    currencies = {item.quote_currency for item in _priced(items)}
    return Decimal(travel.budget_amount) if travel.budget_amount is not None and currencies == {travel.budget_currency} else None


def hotel_answer(
    message: str,
    items: list[ProviderEvidence],
    travel: PreparedApplicationState,
    language: LanguageCode,
    *,
    about: ProviderEvidence | None = None,
    chosen: bool = False,
    check_budget: bool = False,
    taxes: dict[str, Decimal] | None = None,
) -> tuple[str, str | None]:
    """The reply and the ID of the one hotel it is about, if there is one."""
    text, stay, budget = message.casefold(), stay_of(travel), budget_of(travel, items)
    ordered, priced = in_order(items), _priced(items)
    number = {item.resource.resource_id: place for place, item in enumerate(ordered, 1)}

    def line(item: ProviderEvidence) -> str:
        return hotel_line(item, stay, language, taxes or {})

    def listing(rows: list[ProviderEvidence]) -> list[str]:
        return [f"{number[item.resource.resource_id]}. {line(item)}" for item in rows]

    def say(key: str, **values: Any) -> str:
        return ANSWER[key][language].format(**values)

    lines: list[str] = []
    rank, cheaper = asked_rank(message), bool(CHEAPER.search(text)) and asked_rank(message) is None
    subject = about
    if check_budget or asks_affordability(message):
        subject = about or (priced[0] if priced else None)
        if subject is None or subject.quote_amount is None or (travel.budget_amount is not None and budget is None):
            lines = [TEXT["price_unknown"][language], *([line(subject)] if subject else [])]
        elif budget is None:
            lines = [line(subject), TEXT["ask_budget"][language]]
        else:
            rest, currency = budget - subject.quote_amount, str(subject.quote_currency)
            lines = [TEXT["price_fits" if rest >= 0 else "price_over"][language], line(subject), say("left_over" if rest >= 0 else "over_by", x=money(abs(rest), currency))]
            fitting = [item for item in priced if item.quote_amount is not None and item.quote_amount <= budget]
            if rest < 0:
                lines += [say("cheaper"), *listing(fitting[:3])] if fitting else [say("none_cheaper")]
            lines.append(say("stay_only"))
    elif cheaper:
        limit = about.quote_amount if about else None
        below = [item for item in priced if item is not about and (limit is None or (item.quote_amount or 0) < limit)]
        lines = [say("cheaper"), *listing(below[:3])] if below else [say("none_cheaper")]
        subject = None
    elif chosen and about:
        lines = [say("chosen", x=line(about))]
    elif about:
        lines = [line(about)]
    elif rank:
        order = priced if rank == "price_rank" else sorted((item for item in items if _rating(item)), key=lambda item: (-_rating(item), item.quote_amount or 0))
        if order:
            subject = order[0]
            lines = [say("cheapest" if rank == "price_rank" else "best_rated", x=line(order[0]))]
            if len(order) > 1:
                lines.append(say("next", x=line(order[1])))
    if not lines:
        shown = [item for item in ordered if budget is None or (item.quote_amount is not None and item.quote_amount <= budget)]
        lines = [say("hotels"), *listing(shown[:LISTED])] if shown else [TEXT["price_over"][language], say("cheapest", x=line(priced[0]))]
    advised = suggestion(items, budget)
    if advised and subject is None and not cheaper:
        lines.append(say("suggest_budget" if budget is not None else "suggest_value", x=advised.facts["name"]))
    if subject is None:
        lines.append(say("choose"))
    if FEATURES.search(text):
        lines.append(say("unchecked"))
    if priced:
        lines.append(say("guests", n=stay.guests))
        if not stay.guests_stated:
            lines.append(say("assumed_guest"))
    return "\n".join(lines), subject.resource.resource_id if subject else None


# Events


def event_line(item: ProviderEvidence) -> str:
    return f"{item.facts['name']} – " + ", ".join(item.facts[key] for key in ("venue", "date", "time", "price") if key in item.facts)


def event_answer(items: list[ProviderEvidence], language: LanguageCode, *, about: ProviderEvidence | None = None, chosen: bool = False) -> str:
    if about:
        return ANSWER["chosen"][language].format(x=event_line(about)) if chosen else event_line(about)
    return "\n".join([ANSWER["events"][language], *(f"{place}. {event_line(item)}" for place, item in enumerate(items[:LISTED], 1))])


# Which of the shown options is meant

_GENERIC = {"hotel", "hotels", "hostel", "apartment", "apartments", "room", "rooms", "the", "and", "one", "city", "center", "centre", "house", "guest"}


def _plain(text: str) -> str:
    # Accents matter in Hindi and Thai, where they are vowels.
    folded = unicodedata.normalize("NFD", text.casefold())
    return unicodedata.normalize("NFC", re.sub(r"[\u0300-\u036f]", "", folded))


def named_option(message: str, items: list[ProviderEvidence], city: str, *, choosing: bool) -> list[ProviderEvidence]:
    """Options whose name is in the message: complete, in good part, or with a small typing error."""
    text = _plain(message)
    words = re.findall(r"[^\W_]+", text)
    names = {item.resource.resource_id: _plain(item.facts.get("name", "")) for item in items}
    if whole := [item for item in items if (name := names[item.resource.resource_id]) and name in text]:
        return whole
    skip = _GENERIC | set(re.findall(r"[^\W_]+", _plain(city)))
    parts = {key: {word for word in re.findall(r"[^\W_]+", name) if len(word) > 2 and word not in skip} for key, name in names.items()}
    scores: dict[str, float] = {}
    for key, own in parts.items():
        found = sum(
            word in words or (len(word) > 3 and word in text and not text.isascii()) or (len(word) > 4 and bool(difflib.get_close_matches(word, words, 1, 0.84))) for word in own
        )
        if own and found and (choosing or found / len(own) >= 0.5):
            scores[key] = found / len(own)
    return [item for item in items if scores and scores.get(item.resource.resource_id) == max(scores.values())]


def pick_option(message: str, shown: list[ProviderEvidence], city: str, *, choosing: bool, selected: str | None, budget: Decimal | None) -> tuple[ProviderEvidence | None, bool]:
    """The option meant, and whether the message pointed at one at all.

    ``shown`` is in the order the user saw. Nothing is guessed: two possible options give none.
    """
    named = named_option(message, shown, city, choosing=choosing)
    if named:
        return (named[0], True) if len(named) == 1 else (None, True)
    place = asked_position(message)
    if place is not None:
        index = place - 1 if place > 0 else len(shown) - 1
        return (shown[index], True) if 0 <= index < len(shown) else (None, True)
    text = message.casefold()
    if choosing or re.search(r"\b(?:recommended|suggested)\b", text):
        if RECOMMENDED.search(text):
            return suggestion(shown, budget), True
        if rank := asked_rank(message):
            order = _priced(shown) if rank == "price_rank" else sorted((item for item in shown if _rating(item)), key=lambda item: -_rating(item))
            return (order[0] if order else None), True
        if CHEAPER.search(text):
            now = next((item for item in shown if item.resource.resource_id == selected), None)
            below = [item for item in _priced(shown) if now and now.quote_amount is not None and (item.quote_amount or 0) < now.quote_amount]
            return (below[0] if len(below) == 1 else None), True
    return None, False
