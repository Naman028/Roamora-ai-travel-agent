"""Places from OpenStreetMap through the public Overpass server. Off unless ROAMORA_PLACES_PROVIDER=osm.

Small, slow and cached on purpose: the public server is shared and not meant as the backend of a public app
(https://dev.overpass-api.de/overpass-doc/en/preface/commons.html). See docs/SETUP.md before release.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from backend.app.core.tls import tls_context
from backend.app.features.planner.contracts import DAY_MINUTES, Category, Destination, Opening, Place, Point, SourceRef

from .guard import Guard

URL = "https://overpass-api.de/api/interpreter"
CREDIT, LICENCE = "© OpenStreetMap contributors", "ODbL 1.0"
MAX_SIGHTS = 150
WEEK_SECONDS = 7 * 24 * 3600
guard = Guard(ttl=WEEK_SECONDS, timeout=30, size=200, monthly_limit=1000, gap=2, pause=300, limit_pause=60)

# Sights need a Wikidata entry and restaurants need opening hours. The server sorts by ID, so all sights are read and `parse` keeps the best known.
_QUERY = """[out:json][timeout:20][maxsize:33554432];
(nwr(around:4000,{at})[tourism~"^(museum|gallery|attraction|viewpoint|zoo|aquarium|theme_park)$"][name][wikidata];
nwr(around:4000,{at})[historic~"^(castle|monument)$"][name][wikidata];
nwr(around:4000,{at})[leisure~"^(park|garden)$"][name][wikidata];);
out center 600;
nwr(around:1500,{at})[amenity~"^(restaurant|cafe)$"][name][opening_hours];
out center 60;
nwr(around:2500,{at})[amenity=marketplace][name];
out center 10;"""

# value of the tag: category, usual minutes, indoor
_KINDS: dict[str, tuple[Category, int, bool | None]] = {
    "museum": ("museum", 120, True),
    "gallery": ("museum", 75, True),
    "viewpoint": ("view", 30, False),
    "zoo": ("nature", 180, None),
    "aquarium": ("nature", 120, True),
    "theme_park": ("relax", 240, None),
    "castle": ("sight", 90, None),
    "monument": ("sight", 30, None),
    "park": ("nature", 60, False),
    "garden": ("nature", 60, None),
    "restaurant": ("food", 75, None),
    "cafe": ("food", 45, None),
    "marketplace": ("shopping", 60, None),
    "attraction": ("sight", 60, None),
}

_DAYS = ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")
_DAY = f"(?:{'|'.join(_DAYS)})"
_SPAN = rf"{_DAY}(?:-{_DAY})?"
_TIME = r"\d\d:\d\d-\d\d:\d\d"
_RULE = re.compile(rf"(?:(?P<days>{_SPAN}(?:, ?{_SPAN})*) )?(?:(?P<times>{_TIME}(?:, ?{_TIME})*)|(?P<off>off|closed))")

_EXCEPTION = re.compile(r"PH|SH|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec")


def opening_hours(text: str | None) -> list[Opening] | None:
    """Only weekdays with plain times. Anything else, such as holidays, seasons or "by appointment", is ``None``: not known."""
    if not text:
        return None
    if text.strip() == "24/7":
        text = "00:00-24:00"
    week: list[list[tuple[int, int]]] = [[] for _ in _DAYS]
    for part in text.strip().removesuffix(";").split(";"):
        rule = _RULE.fullmatch(part.strip())
        if rule is None:
            return None
        spans = [_span(item) for item in re.findall(_TIME, rule["times"] or "")]
        if None in spans:
            return None
        for day in _weekdays(rule["days"]):
            week[day] = [span for span in spans if span]  # a later rule replaces an earlier one
    found: list[tuple[int, int, int]] = []
    for day, day_spans in enumerate(week):
        for opens, closes in day_spans:
            found.append((day, opens, min(closes, DAY_MINUTES)))
            if closes > DAY_MINUTES:  # past midnight: the rest belongs to the next day
                found.append(((day + 1) % 7, 0, closes - DAY_MINUTES))
    return [Opening(weekday=day, opens=opens, closes=closes) for day, opens, closes in sorted(found)] if len(found) <= 28 else None


def likely_hours(text: str) -> list[Opening] | None:
    """The hours of an ordinary week: rules for holidays, dates and seasons are left out. Not certain enough to be shown."""
    parts = [re.sub(r"\b(?:PH|SH), ?|, ?(?:PH|SH)\b", "", part.strip()) for part in text.split(";")]
    return opening_hours(";".join(part for part in parts if not _EXCEPTION.match(part)))


def _span(text: str) -> tuple[int, int] | None:
    hour, minute, end_hour, end_minute = (int(number) for number in re.findall(r"\d\d", text))
    opens, closes = hour * 60 + minute, end_hour * 60 + end_minute
    if minute > 59 or end_minute > 59 or opens >= DAY_MINUTES or closes > DAY_MINUTES or opens == closes:
        return None
    return opens, closes if closes > opens else closes + DAY_MINUTES


def _weekdays(text: str | None) -> list[int]:
    if not text:
        return list(range(7))
    days = []
    for item in re.findall(_SPAN, text):
        first, _, last = item.partition("-")
        start = _DAYS.index(first)
        days += [(start + step) % 7 for step in range((_DAYS.index(last or first) - start) % 7 + 1)]
    return days


def _website(text: str | None) -> str | None:
    if not text or not text.startswith("https://") or len(text) > 500 or re.search(r"[\s<>\"'\\]", text):
        return None
    try:
        address = urlsplit(text)
        return text if address.hostname and "." in address.hostname and address.username is None else None
    except ValueError:
        return None


def parse(answer: dict[str, Any], retrieved_at: datetime) -> list[Place]:
    places: dict[tuple[str, bool], Place] = {}
    subjects: set[str] = set()
    for item in answer["elements"]:
        tags, at = item.get("tags") or {}, item.get("center") or item
        # A castle that is also a museum is a museum.
        kind = next((_KINDS[tags[key]] for key in ("tourism", "historic", "leisure", "amenity") if tags.get(key) in _KINDS), None)
        name = tags.get("name:en") or tags.get("name")
        if kind is None or not name or tags.get("access") in ("private", "no"):
            continue
        category, minutes, indoor = kind
        subject, hours = tags.get("wikidata"), tags.get("opening_hours")
        openings = opening_hours(hours)
        # Never open, a branch of a chain, or a sight that is already there under another name.
        if openings == [] or category == "food" and "brand" in tags or category != "food" and subject in subjects:
            continue
        try:
            place = Place(
                id=f"osm:{item['type']}/{item['id']}",
                name=name[:160],
                category=category,
                position=Point(latitude=at["lat"], longitude=at["lon"]),
                area=(tags.get("addr:suburb") or "")[:80] or None,
                indoor=indoor,
                duration_minutes=minutes,
                cost_cents=0 if tags.get("fee") == "no" else None,
                openings=openings,
                likely=likely_hours(hours) if hours and openings is None else openings,
                link=_website(tags.get("website") or tags.get("contact:website")),
                source=SourceRef(name=CREDIT, origin="live", url=f"https://www.openstreetmap.org/{item['type']}/{item['id']}", licence=LICENCE, retrieved_at=retrieved_at),
                known=min(sum(key.startswith("name:") for key in tags), 200),
            )
        except (KeyError, ValidationError):
            continue
        places.setdefault((name.casefold(), category == "food"), place)  # often mapped twice, as a point and as a building
        if subject and category != "food":
            subjects.add(subject)
    ranked = sorted((place for place in places.values() if place.category not in ("food", "shopping")), key=lambda place: -place.known)
    return [*ranked[:MAX_SIGHTS], *(place for place in places.values() if place.category in ("food", "shopping"))]


async def osm_places(destination: Destination) -> list[Place]:
    at = f"{destination.latitude:.3f},{destination.longitude:.3f}"

    async def fetch() -> list[Place]:
        async with httpx.AsyncClient(timeout=25, verify=tls_context(), headers={"User-Agent": "travel-planner/1.0"}) as client:
            response = await client.post(URL, data={"data": _QUERY.format(at=at)})
        response.raise_for_status()
        answer = response.json()
        if "error" in str(answer.get("remark", "")):  # sent with status 200 and an incomplete list
            raise ValueError("overpass_incomplete")
        return parse(answer, datetime.now(UTC))

    return await guard.call(at, fetch)
