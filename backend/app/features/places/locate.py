"""Finds places and hotels on the map, and the ways between them. Off unless ROAMORA_GEOCODER_URL is set.

The public Nominatim server allows one request per second for the whole application, only for searches that a user started,
with remembered answers, a User-Agent that names the application and the OpenStreetMap credit
(https://operations.osmfoundation.org/policies/nominatim/). Another server with the same API needs only another URL.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import AsyncIterator
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from backend.app.core.api_errors import ApiContractException
from backend.app.core.observability import log_operation_failure
from backend.app.core.request_controls import GenerationRequestController, visitor_share
from backend.app.core.security import require_api_key
from backend.app.core.tls import tls_context
from backend.app.features.planner.contracts import Hotel, Mode, Point, Travel
from backend.app.features.planner.data.guard import Guard, ProviderRefused
from backend.app.features.planner.data.travel import distance_km, ways
from backend.app.services import location_service as locations

logger = logging.getLogger(__name__)
guard = Guard(ttl=30 * 24 * 3600, timeout=12, size=5000, monthly_limit=20_000, gap=1.1, pause=300, limit_pause=600)
limits = GenerationRequestController(rate=30, concurrent=3, prefix="PLACES")
visitor_limits = GenerationRequestController(rate=20, concurrent=2, prefix="PLACES_VISITOR")
# Known sights score 0.04 to 0.7. A wine bar or a bus stop that only shares the words scores 0.
KNOWN = 0.03
BOX_DEGREES = 0.5
_VERB = re.compile(
    r"^(?:visit|explore|discover|see|tour|walk (?:through|around|along|in)|stroll (?:through|around|along|in)|day trip to|trip to)\s+(?:to\s+)?(?:the\s+)?", re.IGNORECASE
)
_ENDING = re.compile(r"\s+(?:area|district|neighbou?rhood|tour|visit)$", re.IGNORECASE)

NEARBY_DEGREES = 0.05  # hotels when nothing was typed: about 5 km around the point
LODGING = {"hotel", "hostel", "guest_house", "apartment", "motel", "chalet"}

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]


class LocateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    destination: Name
    names: list[Name] = Field(min_length=1, max_length=4)


class LocatedPlace(BaseModel):
    name: str  # as it was asked for
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class LocateResult(BaseModel):
    places: list[LocatedPlace]


class HotelInput(Point):
    query: str = Field(default="", max_length=120, description="Empty: hotels near the point")


class HotelResult(BaseModel):
    hotels: list[Hotel]


class DayPoint(Point):
    day: int = Field(ge=1, le=60)


class LegsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    points: list[DayPoint] = Field(min_length=1, max_length=60)
    mode: Mode = "transit"


class LegsResult(BaseModel):
    legs: list[Travel | None] = Field(description="From each point to the next. None: another day, or too far for an estimate")


def search_words(activity: str) -> str:
    """ "Visit the Alfama District" is found as "Alfama"."""
    text = _VERB.sub("", activity.strip())
    return _ENDING.sub("", text) or text


async def _rows(url: str, words: str, near: Point | locations.Place, limit: int, reach: float = BOX_DEGREES) -> list[dict[str, Any]]:
    latitude, longitude = round(near.latitude, 2), round(near.longitude, 2)
    box = (longitude - reach, latitude + reach, longitude + reach, latitude - reach)

    async def fetch() -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=6, verify=tls_context(), headers={"User-Agent": os.getenv("ROAMORA_GEOCODER_USER_AGENT") or "travel-planner/1.0"}) as client:
            response = await client.get(
                url,
                params={
                    "q": words,
                    "format": "jsonv2",
                    "limit": limit,
                    "bounded": 1,
                    "accept-language": "en",
                    "addressdetails": 1,
                    "viewbox": ",".join(f"{edge:.3f}" for edge in box),
                },
            )
        response.raise_for_status()
        return list(response.json())

    rows: list[dict[str, Any]] = await guard.call((url, latitude, longitude, limit, reach, words.casefold()), fetch)
    return rows


async def _search(url: str, words: str, near: locations.Place) -> tuple[float, float] | None:
    best = max(await _rows(url, words, near, 5), key=lambda row: float(row.get("importance") or 0), default=None)
    return (float(best["lat"]), float(best["lon"])) if best and float(best.get("importance") or 0) >= KNOWN else None


def _hotel(row: dict[str, Any]) -> Hotel | None:
    parts = [part.strip() for part in str(row.get("display_name") or "").split(",")]
    name = str(row.get("name") or "") or " ".join(parts[:2])
    known = row.get("address") or {}
    street = " ".join(str(known[key]) for key in ("road", "house_number") if known.get(key))
    town = " ".join(filter(None, (known.get("postcode"), known.get("city") or known.get("town") or known.get("village"))))
    address = (", ".join(filter(None, (street, town))) or ", ".join(part for part in parts if part != name))[:200]
    try:
        return Hotel(
            name=name[:160],
            address=address or None,
            position=Point(latitude=row["lat"], longitude=row["lon"]),
            link=f"https://www.openstreetmap.org/{row['osm_type']}/{row['osm_id']}",
        )
    except (KeyError, ValueError):
        return None


async def limited(request: Request) -> AsyncIterator[None]:
    with visitor_share(visitor_limits, request):
        limits.acquire("all")  # one quota for the whole application
        try:
            yield
        finally:
            limits.release("all")


def _server() -> str:
    url = os.getenv("ROAMORA_GEOCODER_URL")
    if not url:
        raise ApiContractException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, code="PLACE_SEARCH_OFF", message="Place search is not set up.", retryable=False)
    return url


router = APIRouter(tags=["places"], dependencies=[Depends(require_api_key)])


@router.post("/places/locate", response_model=LocateResult, dependencies=[Depends(limited)])
async def locate(command: LocateInput) -> LocateResult:
    """Leaves out every place that is not certain. The page then says so; it never shows a guessed position."""
    url = _server()
    near = (await locations.location_service.resolve(command.destination)).place
    places: list[LocatedPlace] = []
    if near is None:
        return LocateResult(places=places)
    for name in command.names:
        try:
            at = await _search(url, search_words(name), near)
        except (ProviderRefused, httpx.HTTPError, KeyError, ValueError) as exc:
            log_operation_failure(logger, operation="place_search", error=exc, level=logging.WARNING)
            break
        if at and near.distance_km(*at) <= 80:
            places.append(LocatedPlace(name=name, latitude=at[0], longitude=at[1]))
    return LocateResult(places=places)


@router.post("/places/hotels", response_model=HotelResult, dependencies=[Depends(limited)])
async def hotels(command: HotelInput) -> HotelResult:
    """Places to stay near a point. With words, also a street address: not everyone stays in a hotel. No prices and no free rooms."""
    words = command.query.strip()
    try:
        rows = await _rows(_server(), words or "hotel", command, 10, BOX_DEGREES if words else NEARBY_DEGREES)
    except (ProviderRefused, httpx.HTTPError, ValueError) as exc:
        log_operation_failure(logger, operation="hotel_search", error=exc, level=logging.WARNING)
        raise ApiContractException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, code="PLACE_SEARCH_UNAVAILABLE", message="The place search does not answer.", retryable=True
        ) from exc
    lodging = [row for row in rows if row.get("type") in LODGING]
    found = [hotel for row in (lodging or (rows if words else [])) if (hotel := _hotel(row))]
    return HotelResult(hotels=sorted(found, key=lambda hotel: distance_km(command, hotel.position)))


@router.post("/places/legs", response_model=LegsResult)
def legs(command: LegsInput) -> LegsResult:
    pairs = zip(command.points, command.points[1:])
    return LegsResult(legs=[ways(a, b, command.mode) if a.day == b.day else None for a, b in pairs])
