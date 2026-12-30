"""Travel times without a routing service.

A routing service replaces ``estimate`` by any other ``TravelTime``. The planner calls it without waiting,
so such a service has to fetch its times before planning, for example as a matrix.
"""

from __future__ import annotations

import math

from backend.app.features.planner.contracts import Mode, Point, Travel, TravelOption

DETOUR = 1.3  # streets are longer than the straight line
WALK_KMH, TRANSIT_KMH, TRANSIT_WAIT_MINUTES = 4.5, 18, 8
BIKE_KMH, BIKE_MINUTES = 14, 3  # to unlock and park
CAR_KMH, CAR_MINUTES = 25, 6  # in a city, with waiting for a taxi or parking
LONGEST_WALK, LONGEST_RIDE = 60, 60
FARTHEST_KM = 60  # beyond a city and its surroundings an estimate says nothing


def distance_km(a: Point, b: Point) -> float:
    first, second = math.radians(a.latitude), math.radians(b.latitude)
    half = math.sin((first - second) / 2) ** 2 + math.cos(first) * math.cos(second) * math.sin(math.radians(a.longitude - b.longitude) / 2) ** 2
    return 12742 * math.asin(math.sqrt(min(half, 1)))


def estimate(a: Point, b: Point, mode: Mode) -> int | None:
    straight = distance_km(a, b)
    if straight > FARTHEST_KM:
        return None
    minutes = straight * DETOUR / WALK_KMH * 60
    if mode == "transit":
        minutes = min(minutes, straight * DETOUR / TRANSIT_KMH * 60 + TRANSIT_WAIT_MINUTES)
    return _rounded(minutes)


def _rounded(minutes: float) -> int:
    return math.ceil(round(minutes, 3) / 5) * 5


def ways(a: Point, b: Point, preferred: Mode) -> Travel | None:
    """Every sensible way to get there. ``mode`` is the one whose time ``estimate`` gives to the planner."""
    straight = distance_km(a, b)
    if straight > FARTHEST_KM:
        return None
    street = straight * DETOUR
    walk, transit = _rounded(street / WALK_KMH * 60), _rounded(street / TRANSIT_KMH * 60 + TRANSIT_WAIT_MINUTES)
    bike, car = _rounded(street / BIKE_KMH * 60 + BIKE_MINUTES), _rounded(street / CAR_KMH * 60 + CAR_MINUTES)
    mode: Mode = "walk" if preferred == "walk" or walk <= transit else "transit"
    options = [TravelOption(mode="walk", minutes=walk)] if mode == "walk" or walk <= LONGEST_WALK else []
    if bike < walk and bike <= LONGEST_RIDE:
        options.append(TravelOption(mode="bike", minutes=bike))
    if transit < walk:
        options.append(TravelOption(mode="transit", minutes=transit))
    if car < walk:
        options.append(TravelOption(mode="car", minutes=car))
    return Travel(distance_meters=round(street * 100) * 10, mode=mode, options=options)
