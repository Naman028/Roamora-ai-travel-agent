"""Providers of the day planner. No test uses the network."""

from __future__ import annotations

import asyncio
import runpy
import ssl
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from backend.app.features.planner.contracts import Destination, PlanError, Point, Preferences
from backend.app.features.planner.data import collect, osm, planning_data
from backend.app.features.planner.data.guard import Guard, ProviderRefused
from backend.app.features.planner.data.travel import estimate
from backend.app.services import hotel_service as hotels
from backend.app.services.events_service import EventsService
from backend.app.services.location_service import Place as Located
from backend.app.services.location_service import Resolution

VIENNA = Destination(name="Vienna", country="AT", latitude=48.21, longitude=16.37)
LOCATED = Located(name="Vienna", country="AT", latitude=48.21, longitude=16.37)
START = date(2027, 6, 7)  # a Monday
NOW = datetime(2027, 6, 1, tzinfo=UTC)


@pytest.fixture(autouse=True)
def separate(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fresh guards and no keys."""
    monkeypatch.delenv("ROAMORA_PLACES_PROVIDER", raising=False)
    for module, name in ((osm, "guard"), (collect, "events_guard"), (collect, "weather_guard")):
        monkeypatch.setattr(module, name, Guard(ttl=60, timeout=5))
    monkeypatch.setattr(hotels, "hotel_guard", Guard(ttl=60, timeout=5, monthly_limit=2))
    monkeypatch.setattr(collect.events_service, "api_key", "")
    monkeypatch.setattr(collect.weather_service, "api_key", "")


def answer(monkeypatch: pytest.MonkeyPatch, reply: Callable[[httpx.Request], httpx.Response]) -> list[httpx.Request]:
    sent: list[httpx.Request] = []

    async def handle(_: Any, request: httpx.Request) -> httpx.Response:
        sent.append(request)
        response = reply(request)
        response.request = request
        return response

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    return sent


def context(days: int = 3, start: date = START) -> Any:
    return asyncio.run(collect.CollectedData().context(VIENNA, start, days, Preferences()))


def codes(found: Any) -> list[tuple[str, str | None]]:
    return [(notice.code, notice.detail) for notice in found.notices if notice.code != "weather_unknown"]


# --- guard ---


def test_same_request_is_sent_once_while_running_and_while_remembered() -> None:
    now, sent = [0.0], []

    async def fetch() -> int:
        sent.append(1)
        await asyncio.sleep(0)
        return len(sent)

    async def run() -> None:
        guard = Guard(ttl=10, timeout=5, size=2, clock=lambda: now[0])
        first = asyncio.create_task(guard.call("a", fetch))
        await asyncio.sleep(0)
        others = [asyncio.create_task(guard.call("a", fetch)) for _ in range(3)]
        await asyncio.sleep(0)
        first.cancel()  # its user went away; the others still get the answer
        assert await asyncio.gather(*others) == [1, 1, 1] and await guard.call("a", fetch) == 1
        now[0] = 11
        assert await guard.call("a", fetch) == 2
        await guard.call("b", fetch)
        await guard.call("c", fetch)  # "a" is the oldest of more than two
        assert await guard.call("a", fetch) == 5
        assert await guard.call("d", fetch, keep=lambda _: False) == 6 and await guard.call("d", fetch) == 7

    asyncio.run(run())


def test_quota_is_a_hard_limit_until_the_reset_day() -> None:
    today, sent = [date(2026, 12, 29)], []

    async def fetch() -> None:
        sent.append(1)
        raise httpx.ConnectError("no answer")  # may still have cost a request

    async def tries(guard: Guard, count: int) -> list[str]:
        found = []
        for number in range(count):
            try:
                await guard.call(number, fetch)
            except (httpx.HTTPError, ProviderRefused) as exc:
                found.append(str(exc))
        return found

    guard = Guard(ttl=10, timeout=5, monthly_limit=2, reset_day=11, failures=100, today=lambda: today[0])
    assert asyncio.run(tries(guard, 3)) == ["no answer", "no answer", "quota_used_up"]
    today[0] = date(2027, 1, 10)
    assert asyncio.run(tries(guard, 1)) == ["quota_used_up"] and len(sent) == 2
    today[0] = date(2027, 1, 11)
    assert asyncio.run(tries(guard, 1)) == ["no answer"]


@pytest.mark.parametrize(("status", "requests", "pause"), [(500, 3, 60), (429, 1, 600)])
def test_pause_after_failures_and_at_once_when_the_provider_says_too_many(status: int, requests: int, pause: int) -> None:
    now, sent = [0.0], []

    async def fetch() -> None:
        sent.append(1)
        httpx.Response(status, request=httpx.Request("GET", "https://example.org")).raise_for_status()

    async def run() -> None:
        guard = Guard(ttl=10, timeout=5, failures=3, pause=60, limit_pause=600, clock=lambda: now[0])
        for _ in range(requests):
            with pytest.raises(httpx.HTTPStatusError):
                await guard.call("a", fetch)
        now[0] = pause - 1
        with pytest.raises(ProviderRefused, match="paused"):
            await guard.call("a", fetch)
        now[0] = pause
        with pytest.raises(httpx.HTTPStatusError):
            await guard.call("a", fetch)

    asyncio.run(run())
    assert len(sent) == requests + 1


def test_slow_provider_is_given_up() -> None:
    with pytest.raises(ProviderRefused, match="timeout"):
        asyncio.run(Guard(ttl=10, timeout=0.01).call("a", lambda: asyncio.sleep(5)))


# --- destination ---


def test_destination_is_certain_or_a_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def resolve(result: Resolution) -> Any:
        async def found(*_: Any, **__: Any) -> Resolution:
            return result

        monkeypatch.setattr(collect.locations.location_service, "resolve", found)
        return asyncio.run(planning_data().destination("x", None))

    vienna = Located(name="Vienna", country="AT", latitude=48.21, longitude=16.37)
    chicago = Located(name="Chicago", country="US", region="Illinois", latitude=41.9, longitude=-87.6)
    assert resolve(Resolution(status="resolved", place=vienna)).timezone == "Europe/Vienna"
    assert resolve(Resolution(status="resolved", place=chicago)).timezone is None  # the country has several zones
    for result, code, detail in (
        (Resolution(status="ambiguous", options=[vienna, chicago]), "place_ambiguous", "Vienna, Austria; Chicago, Illinois, United States"),
        (Resolution(status="not_found"), "place_not_found", ""),
        (Resolution(status="country", country="JP"), "place_not_found", ""),
        (Resolution(status="unavailable"), "place_unavailable", ""),
    ):
        with pytest.raises(PlanError) as error:
            resolve(result)
        assert (error.value.code, error.value.detail) == (code, detail)


# --- places ---


def test_simulated_places_are_marked_and_always_the_same() -> None:
    found = context()
    assert found.places == context().places and len(found.places) == 40 and len({place.id for place in found.places}) == 40
    assert all(place.source.origin == "simulated" and place.name.startswith("Sample ") and not (place.link or place.picture or place.source.url) for place in found.places)
    assert ("simulated_data", "places") in codes(found) and ("travel_time_estimated", None) in codes(found)
    assert any(place.openings is None for place in found.places) and any(place.cost_cents is None for place in found.places)
    assert all(estimate(VIENNA, place.position, "walk") <= 90 for place in found.places)


OSM = {
    "elements": [
        {
            "type": "node",
            "id": 1,
            "lat": 48.2,
            "lon": 16.36,
            "tags": {
                "tourism": "museum",
                "name": "Museum",
                "name:en": "The Museum",
                "fee": "no",
                "opening_hours": "Tu-Su 10:00-18:00",
                "website": "https://example.org/a",
                "addr:suburb": "Center",
            },
        },
        {"type": "way", "id": 2, "center": {"lat": 48.2, "lon": 16.36}, "tags": {"tourism": "museum", "name": "The Museum"}},
        {
            "type": "way",
            "id": 3,
            "center": {"lat": 48.3, "lon": 16.4},
            "tags": {"leisure": "park", "name": "Park", "opening_hours": "sunrise-sunset", "website": "http://example.org", "fee": "yes"},
        },
        {"type": "relation", "id": 4, "tags": {"leisure": "park", "name": "No position"}},
        {"type": "node", "id": 5, "lat": 1, "lon": 1, "tags": {"tourism": "museum"}},
    ]
}


def test_osm_places_carry_their_source_and_leave_unknown_values_open(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROAMORA_PLACES_PROVIDER", "osm")
    sent = answer(monkeypatch, lambda _: httpx.Response(200, json=OSM))
    found = context()
    museum, park = found.places
    assert museum.id == "osm:node/1" and museum.name == "The Museum" and museum.cost_cents == 0 and museum.link == "https://example.org/a" and len(museum.openings) == 6
    assert park.openings is None and park.cost_cents is None and park.link is None
    assert park.source.name == "© OpenStreetMap contributors" and park.source.licence == "ODbL 1.0" and park.source.url == "https://www.openstreetmap.org/way/3"
    assert "simulated_data" not in dict(codes(found))
    context()
    assert len(sent) == 1 and sent[0].headers["user-agent"] == "travel-planner/1.0"


@pytest.mark.parametrize("reply", [httpx.Response(504), httpx.Response(200, text="<html>"), httpx.Response(200, json={"elements": [], "remark": "runtime error: Query timed out"})])
def test_failing_osm_is_never_replaced_by_simulated_places(monkeypatch: pytest.MonkeyPatch, reply: httpx.Response) -> None:
    monkeypatch.setenv("ROAMORA_PLACES_PROVIDER", "osm")
    answer(monkeypatch, lambda _: reply)
    found = context()
    assert found.places == () and ("provider_unavailable", "places") in codes(found) and "simulated_data" not in dict(codes(found))


def test_unknown_places_provider_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROAMORA_PLACES_PROVIDER", "osmm")
    with pytest.raises(ValueError, match="ROAMORA_PLACES_PROVIDER"):
        collect.CollectedData()


def hours(text: str) -> list[tuple[int, int, int]] | None:
    found = osm.opening_hours(text)
    return None if found is None else [(item.weekday, item.opens // 60, item.closes // 60) for item in found]


def test_simple_opening_hours_are_read_exactly() -> None:
    assert hours("24/7") == [(day, 0, 24) for day in range(7)]
    assert hours("Mo-We,Sa 09:00-12:00,14:00-18:00") == [(day, *span) for day in (0, 1, 2, 5) for span in ((9, 12), (14, 18))]
    assert hours("08:00-20:00; Tu off; Su 10:00-16:00;") == [(0, 8, 20), (2, 8, 20), (3, 8, 20), (4, 8, 20), (5, 8, 20), (6, 10, 16)]
    assert hours("Su 18:00-02:00") == [(0, 0, 2), (6, 18, 24)]
    assert hours("Sa-Mo 10:00-11:00") == [(0, 10, 11), (5, 10, 11), (6, 10, 11)]
    assert hours("off") == []


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Mo-Fr 09:00-17:00; PH off",
        "Apr-Oct 09:00-18:00",
        "sunrise-sunset",
        "Mo-Fr 9-17",
        "Mo 09:00+",
        'Mo 09:00-17:00 || "on call"',
        "Su[1] 10:00-12:00",
        "Mo 25:00-26:00",
        "Mo 10:75-12:00",
        "Mo 18:00-26:00",
        "Mo 09:00-09:00",
        "by appointment",
    ],
)
def test_other_opening_hours_stay_unknown(text: str) -> None:
    assert osm.opening_hours(text) is None


@pytest.mark.parametrize(
    ("text", "weekday", "expected"),
    [("Mo-Fr 09:00-17:00; PH off", 5, []), ("PH,Tu-Su 10:00-18:00", 1, [(10, 18)]), ("PH,Tu-Su 10:00-18:00", 0, []), ("Mo-Su,PH 10:00-20:00; Jan 01,Dec 24 off", 0, [(10, 20)])],
)
def test_hours_with_exceptions_are_unknown_but_help_to_plan(text: str, weekday: int, expected: list[tuple[int, int]]) -> None:
    assert osm.opening_hours(text) is None
    assert [(item.opens // 60, item.closes // 60) for item in osm.likely_hours(text) or [] if item.weekday == weekday] == expected


def test_seasons_alone_say_nothing_about_an_ordinary_week() -> None:
    assert osm.likely_hours("Apr-Sep: Mo-Su 09:00-18:00; Oct-Mar: Mo-Su 10:00-16:00") is None


def test_places_nobody_can_visit_chains_and_second_names_are_left_out() -> None:
    def item(number: int, name: str, **tags: str) -> dict[str, Any]:
        return {"type": "node", "id": number, "lat": 48.2, "lon": 16.4, "tags": {"name": name} | tags}

    found = osm.parse(
        {
            "elements": [
                item(1, "Palace", historic="castle", access="private"),
                item(2, "Closed Museum", tourism="museum", opening_hours="off"),
                item(3, "Coffee Chain", amenity="cafe", brand="Coffee Chain"),
                item(4, "Bistro", amenity="restaurant", opening_hours="Mo-Su 11:00-22:00; PH off"),
                item(5, "Old Gate", tourism="attraction", wikidata="Q1"),
                item(6, "Porta Vecchia", historic="monument", wikidata="Q1"),
                item(7, "Square", tourism="attraction", wikidata="Q2"),
                item(8, "Square", amenity="marketplace"),
            ]
        },
        NOW,
    )
    assert [place.name for place in found] == ["Old Gate", "Square", "Bistro"]
    assert found[2].openings is None and found[2].likely and "likely" not in found[2].model_dump()


# --- events and weather ---


def event(**changes: Any) -> dict[str, Any]:
    return {
        "id": "e1",
        "name": "Concert",
        "url": "https://www.ticketmaster.at/e1",
        "dates": {"start": {"localDate": "2027-06-08", "localTime": "19:30:00"}, "status": {"code": "onsale"}},
        "priceRanges": [{"currency": "EUR", "min": 40, "max": 40}],
        "_embedded": {"venues": [{"location": {"latitude": "48.2", "longitude": "16.4"}}]},
    } | changes


def test_only_events_with_certain_day_time_and_position_are_places(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(collect.events_service, "api_key", "test")
    rows = [
        event(),
        event(id="e2", dates={"start": {"localDate": "2027-06-08"}}),
        event(id="e3", _embedded={}),
        event(id="e4", dates={"start": {"localDate": "2027-06-20", "localTime": "19:30:00"}}),
        event(id="e5", dates={**event()["dates"], "status": {"code": "cancelled"}}),
    ]
    answer(monkeypatch, lambda _: httpx.Response(200, json={"_embedded": {"events": rows}}))
    found = [place for place in context().places if place.category == "event"]
    assert [place.id for place in found] == ["ticketmaster:e1"] and found[0].cost_cents == 4000 and found[0].source.origin == "live"
    assert [(item.weekday, item.opens, item.closes) for item in found[0].openings] == [(1, 1170, 1290)]
    dates = [START + timedelta(days=offset) for offset in range(9)]
    assert collect.event_place(event(), dates, NOW) is None  # two Tuesdays: the plan could use the wrong one
    assert collect.event_place(event(priceRanges=[{"currency": "EUR", "min": 20, "max": 90}]), dates[:3], NOW).cost_cents is None


def test_an_event_without_place_or_category_does_not_hide_the_others(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(collect.events_service, "api_key", "test")
    full = event(classifications=[{"segment": {"name": "Music"}}], _embedded={"venues": [{"name": "Opera", "city": {"name": "Vienna"}}]})
    answer(monkeypatch, lambda _: httpx.Response(200, json={"_embedded": {"events": [full, {"name": "Bare"}]}}))
    found = asyncio.run(collect.events_service.search_events(LOCATED))
    assert [(item.name, item.location, item.category) for item in found] == [("Concert", "Opera, Vienna", "Music"), ("Bare", "Location not available", "General")]


def test_provider_clients_share_one_tls_context(monkeypatch: pytest.MonkeyPatch) -> None:
    seen, client = [], httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **options: seen.append(options.get("verify")) or client(**options))
    monkeypatch.setattr(collect.events_service, "api_key", "test")
    monkeypatch.setattr(collect.weather_service, "api_key", "test")
    asyncio.run(collect.events_service.search_events(LOCATED))
    asyncio.run(collect.weather_service.get_weather_forecast(LOCATED))
    assert len(seen) == 2 and isinstance(seen[0], ssl.SSLContext) and seen[0] is seen[1]


def test_failing_events_and_weather_leave_notices(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(collect.events_service, "api_key", "test")
    monkeypatch.setattr(collect.weather_service, "api_key", "test")
    found = context(days=2, start=datetime.now(UTC).date())
    assert ("provider_unavailable", "events") in codes(found) and found.weather == {}
    assert [notice.day for notice in found.notices if notice.code == "weather_unknown"] == [0, 1]


def test_weather_only_for_days_the_forecast_really_covers(monkeypatch: pytest.MonkeyPatch) -> None:
    today = datetime.now(UTC).date()

    async def forecast(*_: Any, **__: Any) -> list[dict[str, Any]]:
        return [
            {"local_date": (today + timedelta(days=day)).isoformat(), "temperature": 10 + hour, "chance": hour / 10, "description": "Light Rain"}
            for day, count in ((0, 3), (1, 8))
            for hour in range(count)
        ]

    monkeypatch.setattr(collect, "weather_service", SimpleNamespace(api_key="test", get_weather_forecast=forecast))
    found = context(days=3, start=today)
    assert list(found.weather) == [today + timedelta(days=1)]
    day = found.weather[today + timedelta(days=1)]
    assert (day.low, day.high, day.rain_chance, day.summary, day.source.origin) == (10, 17, 70, "Light Rain", "live")
    assert [notice.day for notice in found.notices if notice.code == "weather_unknown"] == [0, 2]


def test_travel_time_is_rounded_up_and_unknown_far_away() -> None:
    north = Point(latitude=48.219, longitude=16.37)  # 1 km
    assert estimate(VIENNA, VIENNA, "walk") == 0 and estimate(VIENNA, north, "walk") == 20 and estimate(VIENNA, north, "transit") == 15
    assert estimate(VIENNA, Point(latitude=52.5, longitude=13.4), "transit") is None


# --- hotels ---


def test_hotel_searches_share_one_cache_and_stop_at_the_quota(monkeypatch: pytest.MonkeyPatch) -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("searchDestination"):
            return httpx.Response(200, json={"data": [{"dest_id": "-1", "search_type": "city", "cc1": "at", "latitude": 48.2, "longitude": 16.4}]})
        return httpx.Response(200, json={"data": {"hotels": [{"property": {"name": "Hotel"}}]}})

    sent = answer(monkeypatch, reply)
    vienna = Located(name="Vienna", country="AT", latitude=48.21, longitude=16.37)

    async def search(check_out: str) -> Any:
        service = hotels.HotelService()  # the app creates several
        service.rapidapi_key = "test"
        return await service.search_hotels(vienna, "2027-06-07", check_out)

    assert asyncio.run(search("2027-06-09"))[0].name == "Hotel" and asyncio.run(search("2027-06-09"))[0].name == "Hotel"
    assert len(sent) == 2
    assert asyncio.run(search("2027-06-10")) is None and len(sent) == 2


def test_hotels_are_off_unless_a_limit_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    """Requests beyond the plan of the provider can cost money."""

    async def fetch() -> None:
        raise AssertionError("a request was sent")

    monkeypatch.setenv("ROAMORA_HOTEL_MONTHLY_LIMIT", "")
    monkeypatch.setenv("ROAMORA_HOTEL_QUOTA_RESET_DAY", "")
    with pytest.raises(ProviderRefused, match="quota_used_up"):
        asyncio.run(runpy.run_path(hotels.__file__)["hotel_guard"].call("a", fetch))
    for name, value in (("ROAMORA_HOTEL_MONTHLY_LIMIT", "many"), ("ROAMORA_HOTEL_QUOTA_RESET_DAY", "31")):
        monkeypatch.setenv(name, value)
        with pytest.raises(ValueError):
            runpy.run_path(hotels.__file__)
        monkeypatch.setenv(name, "")


@pytest.mark.parametrize(
    ("environment", "permitted", "active"),
    [
        ("development", "", True),
        ("production", "", False),
        ("production", "false", False),
        ("production", "true", True),
    ],
)
def test_events_stay_off_on_a_public_server_until_the_permission_is_confirmed(monkeypatch, environment, permitted, active):
    for name, value in (("TICKETMASTER_API_KEY", "test"), ("BACKEND_ENV", environment), ("ROAMORA_TICKETMASTER_PERMITTED", permitted)):
        monkeypatch.setenv(name, value)
    assert bool(EventsService().api_key) is active
