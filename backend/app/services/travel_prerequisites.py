"""Request prerequisites; unknown details never become provider arguments."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date

_NUMBER = r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)"
# Whole words, tried in this order: "today" is no day trip, a "train" no rain and a "planet" no plan.
_INTENTS = tuple(
    (intent, re.compile(rf"\b(?:{words})\b", re.IGNORECASE))
    for intent, words in (
        ("weather_query", r"weather|forecasts?|temperatures?"),
        ("itinerary_generation", rf"plan|plans|planning|itinerary|itineraries|day trips?|trips?|schedule|route|vacation|holidays?|{_NUMBER}[\s-]*(?:days?|nights?)"),
        ("flight_search", r"flights?|fly|flying|airlines?|airports?|airfares?|planes?"),
        ("hotel_search", r"hotels?|hostels?|accommodations?|lodging|rooms?|resorts?|(?:place|places|where) to (?:stay|sleep)"),
        (
            "events_search",
            r"events?|activity|activities|things to do|attractions?|museums?|concerts?|festivals?|shows?|entertainment|tours?|sightseeing|what (?:can|could|should) (?:i|we) (?:do|see|visit)|what to (?:do|see|visit)",
        ),
        ("weather_query", r"rain|rains|raining|rainy|sunny|cloudy|climate|hot|cold"),
    )
)
_PLAN = re.compile(r"\b(?:plan|itinerary|schedule)\b", re.IGNORECASE)
_QUESTION = re.compile(r"\?|^\s*(?:do|does|is|are|can|could|should|what|which|who|when|where|why|how|tell me|explain)\b", re.IGNORECASE)


def travel_intent(message: str) -> str | None:
    """What the message asks for; None if no word says so."""
    if _PLAN.search(message):
        return "itinerary_generation"  # "Plan 3 days, look at the weather"
    return next((intent for intent, words in _INTENTS if words.search(message)), None)


def other_question(message: str) -> bool:
    """A question this chat has no answer for, such as visa rules: more questions back would not help."""
    return travel_intent(message) is None and _QUESTION.search(message) is not None


def known_city(value: object) -> bool:
    return isinstance(value, str) and value.strip().lower() not in {"", "unknown", "none", "null"}


def quote_prerequisites(info: Mapping[str, object], resource: str) -> list[str]:
    missing = []
    # A missing destination is reported by missing_prerequisites; without one there are no quotes.
    if not known_city(info.get("destination")):
        missing.append("destination")
    if resource == "flights":
        if not known_city(info.get("origin")):
            missing.append("origin")
        if info.get("origin") == info.get("destination") and known_city(info.get("origin")):
            missing.append("different origin and destination")
        if info.get("round_trip") and not info.get("return_date"):
            missing.append("return date")
    fields = ("departure_date",) if resource == "flights" else ("check_in", "check_out")
    dates = []
    for field in fields:
        value = info.get(field)
        try:
            parsed = date.fromisoformat(value) if isinstance(value, str) else None
        except ValueError:
            parsed = None
        if parsed is None:
            missing.append(field.replace("_", " ") + " (like 2027-03-14)")
        else:
            dates.append(parsed)
    if resource == "hotels":
        guests = info.get("guests")
        if not isinstance(guests, int) or isinstance(guests, bool) or not 1 <= guests <= 20:
            missing.append("guest count")
        if len(dates) == 2 and dates[1] <= dates[0]:
            missing.append("check out after check in")
    return missing


def missing_prerequisites(info: Mapping[str, object], intent: str) -> list[str]:
    invalid = info.get("invalid_fields")
    missing = [item for item in invalid if isinstance(item, str)] if isinstance(invalid, list) else []
    if not known_city(info.get("destination")) and not any(item.startswith(("the exact place", "a city in")) for item in missing):
        missing.append("a destination that I can find on the map, such as Lisbon")
    for field in ("departure_date", "return_date", "check_in", "check_out"):
        value = info.get(field)
        if value is not None:
            try:
                if not isinstance(value, str):
                    raise ValueError
                date.fromisoformat(value)
            except ValueError:
                missing.append("valid " + field.replace("_", " "))
    for start, end in (("departure_date", "return_date"), ("check_in", "check_out")):
        first, last = info.get(start), info.get(end)
        if isinstance(first, str) and isinstance(last, str) and (last < first or (start == "check_in" and intent == "hotel_search" and last == first)):
            missing.append("an ordered travel date range")
        days = info.get("duration_days")
        if isinstance(first, str) and isinstance(last, str) and isinstance(days, int):
            try:
                if days != (date.fromisoformat(last) - date.fromisoformat(first)).days + 1:
                    missing.append("a consistent trip duration and date range")
            except ValueError:
                pass  # Invalid calendar dates were already added above.
    if intent == "itinerary_generation":
        days = info.get("duration_days")
        if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 10:
            missing.append("trip duration (1 to 10 days)")
    if intent in {"flight_search", "hotel_search"}:
        missing.extend(item for item in quote_prerequisites(info, "flights" if intent == "flight_search" else "hotels") if item != "destination")
    return list(dict.fromkeys(missing))
