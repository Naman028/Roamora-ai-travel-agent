"""Place search for the map. No test uses the network."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest
from fastapi import HTTPException

from backend.app.core.api_errors import ApiContractException
from backend.app.features.places import locate
from backend.app.features.planner.data.guard import Guard
from backend.app.services.location_service import Place, Resolution

ROME = Place(name="Rome", country="IT", latitude=41.89, longitude=12.48)
ROWS: dict[str, list[dict[str, Any]]] = {
    "Colosseum": [{"lat": "38.70", "lon": "12.49", "importance": 0.0}, {"lat": "41.8909", "lon": "12.4919", "importance": 0.58}],
    "hotel": [
        {
            "lat": "41.90",
            "lon": "12.50",
            "type": "hotel",
            "name": "Hotel Uno",
            "display_name": "Hotel Uno, 5, Via Roma, Rome",
            "osm_type": "node",
            "osm_id": 7,
            "address": {"road": "Via Roma", "house_number": "5", "city": "Rome", "postcode": "00184"},
        },
        {"lat": "41.89", "lon": "12.48", "type": "hostel", "name": "Near", "display_name": "Near, Rome", "osm_type": "node", "osm_id": 6},
        {"lat": "41.90", "lon": "12.51", "type": "bus_stop", "name": "Hotel", "display_name": "Hotel, Rome", "osm_type": "node", "osm_id": 8},
    ],
    "Via Roma 5": [{"lat": "41.90", "lon": "12.50", "type": "house", "name": "", "display_name": "5, Via Roma, Rome", "osm_type": "way", "osm_id": 9}, {"lat": "x"}],
    "Wine bar": [{"lat": "41.94", "lon": "12.51", "importance": 0.0}],
}


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    requests: list[httpx.Request] = []

    async def handle(_: Any, request: httpx.Request) -> httpx.Response:
        requests.append(request)
        words = request.url.params["q"]
        return httpx.Response(503, request=request) if words == "Broken" else httpx.Response(200, json=ROWS.get(words, []), request=request)

    async def resolve(*_: Any, **__: Any) -> Resolution:
        return Resolution(status="resolved", place=ROME)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    monkeypatch.setattr(locate.locations.location_service, "resolve", resolve)
    monkeypatch.setattr(locate, "guard", Guard(ttl=60, timeout=5))
    monkeypatch.setenv("ROAMORA_GEOCODER_URL", "https://places.example/search")
    return requests


def ask(*names: str) -> list[str]:
    found = asyncio.run(locate.locate(locate.LocateInput(destination="Rome", names=list(names))))
    return [f"{place.name}@{place.latitude:.2f}" for place in found.places]


def test_known_places_only_and_answers_are_remembered(sent: list[httpx.Request]) -> None:
    assert ask("Visit the Colosseum", "Wine bar", "Nowhere") == ["Visit the Colosseum@41.89"]
    assert ask("Colosseum tour", "Nowhere") == ["Colosseum tour@41.89"]
    assert len(sent) == 3


def test_a_failure_keeps_what_was_found(sent: list[httpx.Request]) -> None:
    assert ask("Colosseum", "Broken", "Nowhere") == ["Colosseum@41.89"]
    assert len(sent) == 2


def test_off_without_a_server(sent: list[httpx.Request], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ROAMORA_GEOCODER_URL")
    with pytest.raises((ApiContractException, HTTPException)) as refused:
        ask("Colosseum")
    assert refused.value.status_code == 503 and not sent


@pytest.mark.parametrize(
    ("activity", "words"),
    [("Visit Alfama District", "Alfama"), ("Explore Roman Forum", "Roman Forum"), ("Trastevere area", "Trastevere"), ("Pantheon", "Pantheon"), ("Visit", "Visit")],
)
def test_search_words(activity: str, words: str) -> None:
    assert locate.search_words(activity) == words


def test_hotels_or_an_address_near_the_plan(sent: list[httpx.Request]) -> None:
    def find(query: str) -> list[tuple[str, str | None]]:
        found = asyncio.run(locate.hotels(locate.HotelInput(latitude=41.89, longitude=12.48, query=query)))
        return [(hotel.name, hotel.address) for hotel in found.hotels]

    assert find("") == [("Near", "Rome"), ("Hotel Uno", "Via Roma 5, 00184 Rome")], "nearest first, no bus stop"
    assert find("Via Roma 5") == [("5 Via Roma", "5, Via Roma, Rome")]
    assert find("Nowhere") == []
    with pytest.raises((ApiContractException, HTTPException)) as refused:
        find("Broken")
    assert refused.value.status_code == 503


def test_legs_never_cross_days() -> None:
    points = [locate.DayPoint(day=day, latitude=41.89 + step / 100, longitude=12.48) for step, day in enumerate((1, 1, 2))]
    first, second = locate.legs(locate.LegsInput(points=points)).legs
    assert first is not None and first.distance_meters > 1000 and second is None
