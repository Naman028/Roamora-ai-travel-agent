"""Brings the providers together into one ``PlanningContext``. A provider that fails leaves a notice, never invented data."""

from __future__ import annotations

import asyncio
import logging
import os
import re
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from typing import Any

from pydantic import ValidationError

from backend.app.core.observability import log_operation_failure
from backend.app.features.facts.manage import zones
from backend.app.features.planner.contracts import (
    DAY_MINUTES,
    DayWeather,
    Destination,
    Notice,
    Opening,
    Place,
    PlanError,
    PlanningContext,
    Point,
    Preferences,
    SourceRef,
    TravelTime,
)
from backend.app.services import location_service as locations
from backend.app.services.events_service import events_service
from backend.app.services.weather_service import weather_service

from .guard import Guard, ProviderRefused
from .osm import osm_places
from .simulated import sample_places
from .travel import estimate

logger = logging.getLogger(__name__)
FORECAST_DAYS = 5
MUSEUM = re.compile(r"museum|mus[eé]e|museo|museu\b|pinacot|kunsthalle", re.IGNORECASE)
EVENT_MINUTES = 120  # the provider does not say how long an event takes
weather_guard = Guard(ttl=30 * 60, timeout=15)
events_guard = Guard(ttl=60 * 60, timeout=20, gap=0.25)


@lru_cache(maxsize=300)
def only_zone(country: str) -> str | None:
    """Only where the whole country has one clock; otherwise the zone of a city is not known."""
    found = zones(country)
    return found[0] if len(found) == 1 else None


def _located(destination: Destination) -> locations.Place:
    return locations.Place(name=destination.name, country=destination.country, latitude=destination.latitude, longitude=destination.longitude)


class CollectedData:
    def __init__(self, travel: TravelTime = estimate) -> None:
        self._places = os.getenv("ROAMORA_PLACES_PROVIDER") or "simulated"
        if self._places not in ("simulated", "osm"):
            raise ValueError("ROAMORA_PLACES_PROVIDER must be simulated or osm")
        self._travel = travel

    async def destination(self, name: str, country: str | None) -> Destination:
        found = await locations.location_service.resolve(name, country=country)
        if found.status == "unavailable":
            raise PlanError("place_unavailable")
        if found.status == "ambiguous":
            raise PlanError("place_ambiguous", "; ".join(place.label(detailed=True) for place in found.options))
        if found.place is None:
            raise PlanError("place_not_found")
        place = found.place
        return Destination(name=place.name, country=place.country, latitude=place.latitude, longitude=place.longitude, timezone=only_zone(place.country))

    async def context(self, destination: Destination, start: date, days: int, preferences: Preferences) -> PlanningContext:
        dates = [start + timedelta(days=offset) for offset in range(days)]
        (places, place_notices), (events, event_notices), weather = await asyncio.gather(
            self._get_places(destination), self._get_events(destination, dates), self._get_weather(destination, dates)
        )
        notices = [*place_notices, *event_notices, Notice(code="travel_time_estimated", severity="info")]
        notices += [Notice(code="weather_unknown", severity="info", day=index) for index, day in enumerate(dates) if day not in weather]
        wanted = tuple(place for place in (*places, *events) if not _avoided(place, preferences))
        return PlanningContext(places=wanted, travel=self._travel, weather=weather, notices=tuple(notices))

    async def _get_places(self, destination: Destination) -> tuple[list[Place], list[Notice]]:
        if self._places == "simulated":
            return sample_places(destination), [Notice(code="simulated_data", severity="warning", detail="places")]
        try:
            return await osm_places(destination), []
        except Exception as exc:
            return [], [_failure("places", exc)]

    async def _get_events(self, destination: Destination, dates: list[date]) -> tuple[list[Place], list[Notice]]:
        # A day more on both sides: the provider searches by UTC, a plan has local dates.
        first, last = dates[0] - timedelta(days=1), dates[-1] + timedelta(days=1)

        async def fetch() -> tuple[datetime, list[dict[str, Any]]]:
            rows = await events_service.fetch(_located(destination), first.isoformat(), last.isoformat(), size=100)
            return datetime.now(UTC), rows

        if not events_service.api_key:
            return [], [Notice(code="provider_unavailable", severity="info", detail="events")]
        try:
            retrieved_at, rows = await events_guard.call((_located(destination).key, first, last), fetch)
            return [place for row in rows if (place := event_place(row, dates, retrieved_at))], []
        except Exception as exc:
            return [], [_failure("events", exc)]

    async def _get_weather(self, destination: Destination, dates: list[date]) -> dict[date, DayWeather]:
        today = datetime.now(UTC).date()
        if not weather_service.api_key or dates[0] > today + timedelta(days=FORECAST_DAYS + 1) or dates[-1] < today - timedelta(days=1):
            return {}

        try:
            return {day: weather for day, weather in (await forecast(_located(destination))).items() if day in dates}
        except Exception as exc:
            _failure("weather", exc)
            return {}


def _avoided(place: Place, preferences: Preferences) -> bool:
    """By category, and a museum also by its name: the map files some of them as sights."""
    return place.category in preferences.avoid or "museum" in preferences.avoid and MUSEUM.search(place.name) is not None


async def forecast(place: locations.Place) -> dict[date, DayWeather]:
    """The next days, remembered for half an hour. Raises when the provider does not answer."""

    async def fetch() -> tuple[datetime, list[dict[str, Any]]]:
        rows = await weather_service.get_weather_forecast(place, FORECAST_DAYS)
        if rows is None:
            raise ValueError("weather_unavailable")  # the service has logged the reason
        return datetime.now(UTC), rows

    retrieved_at, rows = await weather_guard.call(place.key, fetch)
    return day_weather(rows, retrieved_at)


def _failure(provider: str, error: Exception) -> Notice:
    log_operation_failure(logger, operation=f"planner_{provider}", error=error)
    used_up = isinstance(error, ProviderRefused) and error.reason == "quota_used_up"
    return Notice(code="quota_used_up" if used_up else "provider_unavailable", severity="warning", detail=provider)


def day_weather(rows: list[dict[str, Any]], retrieved_at: datetime) -> dict[date, DayWeather]:
    """Only days with at least 18 of 24 hours in the forecast: the rest of today says little about its highest and lowest temperature."""
    by_day: dict[date, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_day[date.fromisoformat(row["local_date"])].append(row)
    source = SourceRef(name="OpenWeather", origin="live", url="https://openweathermap.org/", licence="ODbL", retrieved_at=retrieved_at)
    found = {}
    for day, items in by_day.items():
        if len(items) < 6:
            continue
        temperatures, chances = [item["temperature"] for item in items], [item["chance"] for item in items if item["chance"] is not None]
        found[day] = DayWeather(
            date=day,
            low=round(min(temperatures)),
            high=round(max(temperatures)),
            rain_chance=round(max(chances) * 100) if chances else None,
            summary=Counter(item["description"] for item in items).most_common(1)[0][0][:120],
            source=source,
        )
    return found


def event_place(row: dict[str, Any], dates: list[date], retrieved_at: datetime) -> Place | None:
    """An event of the provider, or ``None`` unless its day, time and position are certain and it takes place."""
    try:
        when, venue = row["dates"]["start"], row["_embedded"]["venues"][0]
        if any(when.get(flag) for flag in ("dateTBD", "dateTBA", "timeTBA", "noSpecificTime")) or (row["dates"].get("status") or {}).get("code") in (
            "cancelled",
            "canceled",
            "postponed",
        ):
            return None
        day, clock = date.fromisoformat(when["localDate"]), re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)(?::\d\d)?", when["localTime"])
        # A place has opening hours by weekday, not by date. With two such weekdays in the plan the event could land on the wrong one.
        if clock is None or day not in dates or sum(day.weekday() == other.weekday() for other in dates) > 1:
            return None
        starts = int(clock[1]) * 60 + int(clock[2])
        minutes = min(EVENT_MINUTES, DAY_MINUTES - starts)
        url = row.get("url") or ""
        return Place(
            id=f"ticketmaster:{row['id']}",
            name=row["name"][:160],
            category="event",
            position=Point(latitude=venue["location"]["latitude"], longitude=venue["location"]["longitude"]),
            duration_minutes=minutes,
            cost_cents=_price(row.get("priceRanges")),
            openings=[Opening(weekday=day.weekday(), opens=starts, closes=starts + minutes)],
            link=url if url.startswith("https://") and len(url) <= 500 else None,
            source=SourceRef(name="Ticketmaster", origin="live", url="https://www.ticketmaster.com/", retrieved_at=retrieved_at),
        )
    except (KeyError, IndexError, TypeError, AttributeError, ValidationError, ValueError):
        return None


def _price(ranges: Any) -> int | None:
    """Only a single price in euros is a known cost."""
    if isinstance(ranges, list) and len(ranges) == 1 and ranges[0].get("currency") == "EUR" and ranges[0].get("min") == ranges[0].get("max") is not None:
        return round(float(ranges[0]["min"]) * 100)
    return None
