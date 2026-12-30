"""Invented places, always marked as such. The same destination always gets the same ones."""

from __future__ import annotations

import math
from random import Random

from backend.app.features.planner.contracts import Category, Destination, Opening, Place, Point, SourceRef

AREAS = ("Old area", "North area", "River area", "Garden area", "Station area")
SOURCE = SourceRef(name="Sample data", origin="simulated")
_H = 60
# category: word, how many, minutes, indoor, possible costs in cents, possible (opens, closes), weekday closed
_KINDS: dict[Category, tuple[str, int, int, bool, tuple[int, ...], tuple[tuple[int, int], ...], int | None]] = {
    "sight": ("sight", 8, 60, False, (0, 0, 800, 1200), ((9 * _H, 18 * _H), (0, 24 * _H)), None),
    "museum": ("museum", 6, 120, True, (0, 900, 1400, 1800), ((10 * _H, 18 * _H), (9 * _H, 17 * _H)), 0),
    "food": ("restaurant", 10, 75, True, (1200, 1800, 2500, 3500), ((11 * _H, 22 * _H), (12 * _H, 23 * _H)), None),
    "nature": ("park", 5, 90, False, (0,), ((7 * _H, 21 * _H), (0, 24 * _H)), None),
    "view": ("viewpoint", 3, 45, False, (0, 600), ((9 * _H, 21 * _H),), None),
    "shopping": ("market", 3, 60, True, (0,), ((9 * _H, 19 * _H),), 6),
    "relax": ("spa", 3, 120, True, (2000, 3000), ((10 * _H, 21 * _H),), None),
    "other": ("workshop", 2, 90, True, (1500, 2500), ((10 * _H, 17 * _H),), 6),
}


def near(center: Point, north_km: float, east_km: float) -> Point:
    latitude = max(-89.9, min(89.9, center.latitude + north_km / 111.2))
    longitude = center.longitude + east_km / (111.2 * math.cos(math.radians(latitude)))
    return Point(latitude=round(latitude, 5), longitude=round((longitude + 180) % 360 - 180, 5))


def sample_places(destination: Destination) -> list[Place]:
    seed = f"{destination.latitude:.2f},{destination.longitude:.2f}"
    random = Random(seed)
    centers = [near(destination, 0, 0)]
    for index in range(len(AREAS) - 1):
        angle, distance = math.tau * index / (len(AREAS) - 1) + random.uniform(-0.4, 0.4), random.uniform(1.5, 3)
        centers.append(near(destination, distance * math.cos(angle), distance * math.sin(angle)))
    found = []
    for category, (word, count, minutes, indoor, costs, hours, closed) in _KINDS.items():
        offset = random.randrange(len(AREAS))
        for number in range(1, count + 1):
            area = (number + offset) % len(AREAS)
            opens, closes = random.choice(hours)
            cost, hours_known, cost_known = random.choice(costs), random.random() > 0.15, random.random() > 0.15
            found.append(
                Place(
                    id=f"sample:{seed}:{word}-{number}",
                    name=f"Sample {word} {number} ({AREAS[area]})",
                    category=category,
                    position=near(centers[area], random.uniform(-0.5, 0.5), random.uniform(-0.5, 0.5)),
                    area=AREAS[area],
                    indoor=indoor,
                    duration_minutes=minutes,
                    cost_cents=cost if cost_known else None,
                    openings=[Opening(weekday=day, opens=opens, closes=closes) for day in range(7) if day != closed] if hours_known else None,
                    source=SOURCE,
                )
            )
    return found
