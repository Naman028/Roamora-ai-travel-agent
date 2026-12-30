"""Chooses, orders and times the stops of a plan. Pure functions: no network, no clock, no randomness.

Method: seed each day with a place from its own area, insert the best place that fits, then try swaps a fixed number of times.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from itertools import combinations, permutations
from math import log10
from typing import get_args
from uuid import NAMESPACE_URL, UUID, uuid5

from backend.app.features.planner.contracts import (
    DAY_MINUTES,
    MAX_STOPS_PER_DAY,
    Add,
    BudgetArea,
    BudgetLine,
    BudgetSummary,
    Day,
    Itinerary,
    Leg,
    Notice,
    NoticeCode,
    Place,
    PlanError,
    PlanningContext,
    Point,
    Reason,
    Remove,
    Replace,
    SetRest,
    Severity,
    Stop,
    Suggestion,
)
from backend.app.features.planner.data.travel import ways

LARGEST_ORDER = 6  # places whose order is tried out completely: 720 orders
UNKNOWN_TRAVEL = 30  # minutes kept free when the travel time is not known
STEP = 15  # planned starts are rounded up to a quarter of an hour
RAIN = 50  # percent, from which a day counts as rainy
CLOSE_BY = 15
NEIGHBOURHOOD = 10  # minutes; two days should not both start in the same one
USUAL_MUSEUM = (10 * 60, 17 * 60)  # when nothing is known: 9 of 10 museums on the map are open then, but only 3 of 10 at nine
MEAL_CHOICES = 15  # of the best restaurants that fit, the one with the shortest way is taken
PACE = {"relaxed": 2, "normal": 3, "full": 4}
SWAP_PASSES = 2
ONCE = {"travel_time_estimated", "simulated_data", "weather_unknown"}


@dataclass(frozen=True)
class _Meal:
    title: str
    earliest: int
    latest: int
    minutes: int
    window: tuple[int, int]  # a meal starting in here counts as this one


MEALS = (_Meal("Lunch", 12 * 60, 14 * 60, 60, (11 * 60 + 30, 15 * 60)), _Meal("Dinner", 18 * 60 + 30, 20 * 60, 75, (17 * 60 + 30, 21 * 60 + 30)))


@dataclass(slots=True)
class _Item:
    """A stop with the room it has. Pinned: keeps ``stop.start`` whatever happens around it."""

    stop: Stop
    pinned: bool = True
    low: int = 0
    latest: int = DAY_MINUTES
    high: int = DAY_MINUTES
    any_hours: bool = False


def _fixed(stop: Stop) -> bool:
    return stop.locked or stop.kind == "reservation"


def _is_food(stop: Stop) -> bool:
    return stop.kind == "meal" or stop.budget_area == "food" or (stop.place is not None and stop.place.category == "food")


def _is_gap(stop: Stop) -> bool:
    """A lunch or dinner gap the planner left itself and the user did not touch."""
    return stop.kind == "meal" and stop.place is None and stop.title in {meal.title for meal in MEALS} and not stop.locked and stop.note is None and stop.cost_cents is None


def _counts(stop: Stop) -> bool:
    return stop.kind in ("activity", "reservation") and not _is_food(stop)


def _nowhere(stop: Stop) -> bool:
    """A meal or free time without a place happens on the way, so it does not break the route."""
    return stop.place is None and stop.kind in ("meal", "free")


def _meal_of(stop: Stop) -> _Meal | None:
    # A booking without a place around noon is most likely the meal itself; a second lunch next to it would be wrong.
    if not _is_food(stop) and not (stop.kind == "reservation" and stop.place is None and stop.budget_area not in ("transport", "stay")):
        return None
    return next((meal for meal in MEALS if meal.window[0] <= stop.start < meal.window[1]), None)


def _hours(place: Place, weekday: int) -> list[tuple[int, int]] | None:
    return None if place.openings is None else sorted((hour.opens, hour.closes) for hour in place.openings if hour.weekday == weekday)


def _usual_hours(place: Place, weekday: int | None) -> list[tuple[int, int]] | None:
    """Probable hours where none are certain. Without a real date: those of most open days."""
    if place.likely is None:
        return [USUAL_MUSEUM] if place.category == "museum" else None
    week = place.model_copy(update={"openings": place.likely})
    if weekday is not None:
        return _hours(week, weekday)
    return list(max(Counter(tuple(hours) for day in range(7) if (hours := _hours(week, day))).items(), key=lambda entry: entry[1], default=((), 0))[0])


def _capacity(day: Day, pace: str) -> int:
    return {"none": PACE[pace], "half": PACE[pace] // 2, "full": 0}[day.rest]


class _Trip:
    """Working copy of one itinerary. ``items`` holds each day in time order."""

    def __init__(self, itinerary: Itinerary, context: PlanningContext) -> None:
        self.itinerary, self.context, self.prefs = itinerary, context, itinerary.preferences
        self.items = [[_Item(stop) for stop in sorted(day.stops, key=lambda stop: stop.start)] for day in itinerary.days]
        self.places = {place.id: place for place in reversed(context.places)}
        self.ids = {stop.id for day in itinerary.days for stop in day.stops}
        # model_construct: only carries the position, like _as_stop. None without a hotel.
        self.base = Stop.model_construct(id=None, kind="activity", place=itinerary.hotel) if itinerary.hotel else None
        self.legs: dict[tuple[float, float, float, float], int | None] = {}
        weather = [context.weather.get(day.date) or day.weather for day in itinerary.days]
        self.rainy = [None if known is None or known.rain_chance is None else known.rain_chance >= RAIN for known in weather]
        self.weekdays = [day.date.weekday() for day in itinerary.days]
        self.caps = [_capacity(day, self.prefs.pace) for day in itinerary.days]
        self.careful = False  # also respect probable hours: only for what the planner chooses itself
        self.dated = any(place.openings is not None for place in context.places)  # a trip without real dates comes without any hours
        self.usual: dict[tuple[str, int | None], list[tuple[int, int]] | None] = {}

    # --- Facts about the working copy ---

    def day(self, index: int) -> int:
        if not 0 <= index < len(self.items):
            raise PlanError("unknown_day")
        return index

    def find(self, stop_id: UUID) -> tuple[int, int]:
        for day, items in enumerate(self.items):
            for position, item in enumerate(items):
                if item.stop.id == stop_id:
                    return day, position
        raise PlanError("unknown_stop")

    def drop(self, ids: Collection[UUID]) -> None:
        self.items = [[item for item in items if item.stop.id not in ids] for items in self.items]

    def used(self) -> set[str]:
        return {item.stop.place.id for items in self.items for item in items if item.stop.place}

    def activities(self, day: int) -> int:
        return sum(_counts(item.stop) for item in self.items[day])

    def meals(self, day: int) -> set[str]:
        return {meal.title for item in self.items[day] if (meal := _meal_of(item.stop))}

    def travel(self, before: Stop | None, after: Stop) -> int | None:
        if before is None or before.place is None or after.place is None:
            return None
        a, b = before.place.position, after.place.position
        key = (a.latitude, a.longitude, b.latitude, b.longitude)
        if key not in self.legs:
            minutes = self.context.travel(a, b, self.prefs.mode)
            self.legs[key] = None if minutes is None else min(max(minutes, 0), DAY_MINUTES)
        return self.legs[key]

    def need(self, before: Stop | None, after: Stop) -> int:
        if before is None or _nowhere(after):
            return 0
        minutes = self.travel(before, after)
        return UNKNOWN_TRAVEL if minutes is None else minutes

    def hours(self, day: int, place: Place) -> list[tuple[int, int]] | None:
        known = _hours(place, self.weekdays[day])
        if known is not None or not self.careful:
            return known
        key = place.id, self.weekdays[day] if self.dated else None
        if key not in self.usual:
            self.usual[key] = _usual_hours(place, key[1])
        return self.usual[key]

    def cost(self, place: Place) -> int | None:
        return None if place.cost_cents is None else min(place.cost_cents * self.prefs.travellers, 100_000_000)

    def left(self, area: BudgetArea) -> int | None:
        """What this area may still cost: its own allowance, or its share of what the other allowances leave."""
        budget = self.itinerary.budget
        spent: Counter[str] = Counter()
        for items in self.items:
            for item in items:
                spent[item.stop.budget_area] += item.stop.cost_cents or 0
        limits = [] if budget.total_cents is None else [budget.total_cents - sum(spent.values())]
        if area in budget.areas:
            limits.append(budget.areas[area] - spent[area])
        elif budget.total_cents is not None:
            limits.append(budget.total_cents - sum(budget.areas.values()) - sum(value for key, value in spent.items() if key not in budget.areas))
        return min(limits, default=None)

    # --- Time ---

    def fit(self, day: int, items: Sequence[_Item]) -> tuple[list[int], int] | None:
        """Earliest start of every item in this order and the travel minutes, or None if a hard rule would break."""
        starts: list[int] = []
        end = travel = 0
        base = located = _Item(self.base) if self.base else None
        before_pinned = True
        for item in items:
            stop = item.stop
            need = self.need(located.stop if located else None, stop)
            arrive, travel = end + need, travel + need
            if item.pinned:
                start = stop.start
                # Two pinned stops may clash; that is the user's decision and check() reports it.
                if arrive > start and not (before_pinned and (located is None or located.pinned)):
                    return None
            else:
                start = item.low if arrive <= item.low else -(-arrive // STEP) * STEP
                if stop.place is not None and not item.any_hours and (hours := self.hours(day, stop.place)) is not None:
                    start = next((max(start, opens) for opens, closes in hours if max(start, opens) + stop.duration_minutes <= closes), DAY_MINUTES + 1)
                if start > item.latest or start + stop.duration_minutes > item.high:
                    return None
            starts.append(start)
            end = max(end, start + stop.duration_minutes)
            before_pinned = item.pinned
            if not _nowhere(stop):
                located = item
        if base and located and located is not base:
            travel += self.need(located.stop, base.stop)  # back to the hotel; it has no fixed hour
        return starts, travel

    def loose(self, stop: Stop, keep_from: bool) -> _Item:
        """An open stop that may move; ``keep_from`` lets it only move later."""
        if _fixed(stop):
            return _Item(stop)
        meal = _meal_of(stop)
        if keep_from:
            return _Item(stop, False, stop.start, max(meal.latest, stop.start) if meal else DAY_MINUTES, max(self.prefs.day_end, stop.end))
        if meal:
            return self.meal_item(stop, meal)
        return _Item(stop, False, self.prefs.day_start, DAY_MINUTES, self.prefs.day_end)

    def meal_item(self, stop: Stop, meal: _Meal) -> _Item:
        return _Item(stop, False, max(meal.earliest, self.prefs.day_start), meal.latest, self.prefs.day_end)

    def best_position(self, day: int, items: list[_Item], new: _Item, least_delay: bool = False) -> list[_Item] | None:
        """The order with the least travel or, with ``least_delay``, the one that pushes the other stops back the least."""
        best = None
        for position in range(len(items) + 1):
            order = [*items[:position], new, *items[position:]]
            if found := self.fit(day, order):
                starts, travel = found
                key = (sum(starts), travel, position) if least_delay else (travel, starts[position], position)
                if best is None or key < best[0]:
                    best = key, order
        return best[1] if best else None

    def settle(self, day: int, order: Sequence[_Item]) -> None:
        """Write the times of a fitting order and pin them."""
        found = self.fit(day, order)
        assert found is not None
        timed = [item if item.stop.start == start else _Item(item.stop.model_copy(update={"start": start})) for item, start in zip(order, found[0])]
        self.items[day] = [_Item(item.stop) for item in sorted(timed, key=lambda item: item.stop.start)]

    def insert(self, day: int, new: _Item, without: Collection[UUID] = ()) -> bool:
        """Disturb the day as little as possible: use a gap, else push open stops later, else time all open stops again."""
        stops = [item.stop for item in self.items[day] if item.stop.id not in without]
        for items, others_move in (
            ([_Item(stop) for stop in stops], False),
            ([self.loose(stop, True) for stop in stops], True),
            ([self.loose(stop, False) for stop in stops], True),
        ):
            if order := self.best_position(day, items, new, others_move):
                self.settle(day, order)
                return True
        return False

    def insert_anywhere(self, day: int, stop: Stop, *, any_time: bool) -> bool:
        """Food goes to the lunch or dinner time first and takes the place of a gap; ``any_time`` also allows other hours."""
        if _is_food(stop):
            for gap in [item.stop for item in self.items[day] if _is_gap(item.stop)] if stop.place else []:
                if (meal := _meal_of(gap)) and self.insert(day, self.meal_item(stop, meal), {gap.id}):
                    return True
            for meal in MEALS:
                if meal.title not in self.meals(day) and len(self.items[day]) < MAX_STOPS_PER_DAY and self.insert(day, self.meal_item(stop, meal)):
                    return True
            if not any_time:
                return False
        return len(self.items[day]) < MAX_STOPS_PER_DAY and self.insert(day, _Item(stop, False, self.prefs.day_start, DAY_MINUTES, self.prefs.day_end))

    # --- Choice ---

    def score(self, day: int, place: Place) -> float:
        """Higher is better. The same number orders new plans, alternatives and suggestions."""
        stops = [item.stop for item in self.items[day] if item.stop.place]
        points = (30.0 if place.category in self.prefs.interests else 0.0) + 14 * log10(1 + place.known)
        if self.rainy[day] is not None and place.indoor is not None:
            points += (15 if place.indoor else -40) if self.rainy[day] else (0 if place.indoor else 5)
        near = stops or ([self.base] if self.base else [])
        if near:
            candidate = _as_stop(place)
            points -= 0.5 * min(60, *(self.need(stop, candidate) for stop in near), 60)
        if stops:
            points += 6 * (place.area is not None and any(stop.place is not None and stop.place.area == place.area for stop in stops))
        points -= 6 * sum(stop.place is not None and stop.place.category == place.category for stop in stops)
        points -= 6 * any(item.stop.place and item.stop.place.category == place.category for item in (self.items[day - 1] if day else []))
        points -= 2 * (place.openings is None) + 2 * (place.cost_cents is None)
        return points

    def ranked(self, day: int, food: bool, candidates: Collection[Place] | None = None) -> list[Place]:
        """Unused, payable places, best first."""
        used, left = self.used(), self.left("food" if food else "activities")
        free = [place for place in (self.places.values() if candidates is None else candidates) if place.id not in used and (place.category == "food") == food]
        seed: Counter[str] = Counter()
        if not any(item.stop.place for item in self.items[day]):
            # The first place decides the area of the day: prefer one with more to see that no other day has.
            taken = {item.stop.place.area for items in self.items for item in items if item.stop.place}
            sizes = Counter(place.area for place in free if place.area)
            seed = Counter({area: 3 * min(size, 3) - 10 * (area in taken) for area, size in sizes.items()})
            # Most places come without an area, so nearness to another day counts the same.
            others = [item.stop for items in self.items for item in items if item.stop.place and _counts(item.stop)]
            for place in free if not food else []:
                candidate = _as_stop(place)
                if (place.area is None or place.area not in taken) and any(self.need(stop, candidate) <= NEIGHBOURHOOD for stop in others):
                    seed[place.id] -= 10
        scored = []
        for place in free:
            cost = self.cost(place)
            if left is not None and cost and cost > left:
                continue
            scored.append((-(self.score(day, place) + seed[place.area or ""] + seed[place.id] - (20 * cost / left if left and cost else 0)), place.id, place))
        return [place for _, _, place in sorted(scored, key=lambda entry: entry[:2])]

    def new_stop(self, place: Place, start: int = 0) -> Stop:
        food = place.category == "food"
        return Stop(
            id=self.new_id(place.id),
            kind="meal" if food else "activity",
            title=place.name,
            start=start,
            duration_minutes=place.duration_minutes,
            place=place,
            cost_cents=self.cost(place),
            budget_area="food" if food else "activities",
        )

    def new_id(self, name: str) -> UUID:
        """Derived from the content, so that the same input gives the same plan."""
        number = 0
        while (found := uuid5(NAMESPACE_URL, f"roamora:stop:{name}:{number}")) in self.ids:
            number += 1
        self.ids.add(found)
        return found

    def result(self, touched: Collection[int]) -> Itinerary:
        days = list(self.itinerary.days)
        for index in range(len(days)):
            stops = [item.stop for item in self.items[index]]
            if index in touched or len(stops) != len(days[index].stops):
                days[index] = days[index].model_copy(update={"stops": self.with_travel(stops)})
        return self.itinerary.model_copy(update={"days": days})

    def with_travel(self, stops: list[Stop]) -> list[Stop]:
        timed, before = [], self.base
        for stop in stops:
            minutes = self.travel(before, stop)
            timed.append(stop if stop.travel_before_minutes == minutes else stop.model_copy(update={"travel_before_minutes": minutes}))
            if not _nowhere(stop):
                before = stop
        return timed


def _as_stop(place: Place) -> Stop:
    # model_construct: only a carrier for the position inside the scoring loop, never part of a plan.
    return Stop.model_construct(kind="activity", place=place)


def _days(trip: _Trip, days: Collection[int]) -> list[int]:
    return sorted({trip.day(day) for day in days})


# --- Planning ---


def replan(itinerary: Itinerary, days: Collection[int], context: PlanningContext) -> Itinerary:
    """Fill or renew the open stops of these days. Fixed stops and the user's own entries without a place stay."""
    trip = _Trip(itinerary, context)
    scope = _days(trip, days)
    old: dict[str, Stop] = {}
    gaps: dict[tuple[int, str], UUID] = {}
    for day in scope:
        for item in trip.items[day]:
            if _is_gap(item.stop):
                gaps[day, item.stop.title] = item.stop.id
            elif not _fixed(item.stop) and item.stop.place:
                old[item.stop.place.id] = item.stop
        trip.items[day] = [item for item in trip.items[day] if _fixed(item.stop) or not (item.stop.place or _is_gap(item.stop))]
    # A place from the old plan stays a candidate even if the provider does not return it this time.
    for stop in old.values():
        if stop.place:
            trip.places.setdefault(stop.place.id, stop.place)

    def stop_for(place: Place) -> Stop:
        before = old.get(place.id)
        if before is None:
            return trip.new_stop(place)
        cost = trip.cost(place)
        return before.model_copy(update={"start": 0, "place": place, "cost_cents": before.cost_cents if cost is None else cost})

    trip.careful = True
    planned = [day for day in scope if trip.caps[day]]
    for day in planned:
        for meal in MEALS:
            if meal.title not in trip.meals(day) and len(trip.items[day]) < MAX_STOPS_PER_DAY:
                stop = Stop(
                    id=gaps.get((day, meal.title)) or trip.new_id(f"{itinerary.days[day].date}:{meal.title}"),
                    kind="meal",
                    title=meal.title,
                    start=meal.earliest,
                    duration_minutes=meal.minutes,
                    budget_area="food",
                )
                trip.items[day] = trip.best_position(day, trip.items[day], trip.meal_item(stop, meal)) or trip.items[day]

    def fill() -> None:
        # One place per day and round, so that few places are spread over all days.
        waiting = planned
        while waiting:
            waiting = [day for day in waiting if trip.activities(day) < trip.caps[day] and len(trip.items[day]) < MAX_STOPS_PER_DAY and add_best(day)]

    def add_best(day: int) -> bool:
        for place in trip.ranked(day, food=False):
            probe = _Item(old.get(place.id) or _probe(place), False, trip.prefs.day_start, DAY_MINUTES, trip.prefs.day_end)
            if trip.best_position(day, trip.items[day], probe):
                probe.stop = stop_for(place)
                trip.items[day] = trip.best_position(day, trip.items[day], probe) or trip.items[day]
                return True
        return False

    fill()
    if _swap(trip, planned):
        fill()
    for day in planned:
        trip.items[day] = _lunch_between(trip, day)
        for position, item in enumerate(trip.items[day]):
            wanted = next((known for known in MEALS if known.title == item.stop.title), None)
            if item.pinned or wanted is None or not _is_gap(item.stop):
                continue
            choices: list[tuple[int, int, Place, list[_Item]]] = []
            for place in trip.ranked(day, food=True):
                if wanted.title == "Dinner" and place.duration_minutes < 60:
                    continue  # a coffee is no dinner
                order = list(trip.items[day])
                order[position] = trip.meal_item(old.get(place.id) or _probe(place), wanted)
                if found := trip.fit(day, order):
                    choices.append((found[1], len(choices), place, order))
                    if len(choices) == MEAL_CHOICES:
                        break
            if choices:
                _, _, place, order = min(choices, key=lambda choice: choice[:2])
                order[position].stop = stop_for(place)
                trip.items[day] = order
        if all(_is_gap(item.stop) for item in trip.items[day]):
            trip.items[day] = []  # two empty meals are not a plan
        trip.settle(day, trip.items[day])
    return trip.result(scope)


def _lunch_between(trip: _Trip, day: int) -> list[_Item]:
    """An open lunch has no place yet, so it can stand anywhere in the order: by one o'clock if possible, with something to do before and after."""
    items = trip.items[day]
    lunch = next((item for item in items if not item.pinned and _is_gap(item.stop) and item.stop.title == MEALS[0].title), None)
    if lunch is None:
        return items
    others, options = [item for item in items if item is not lunch], []
    for position in range(len(others) + 1):
        order = [*others[:position], lunch, *others[position:]]
        if found := trip.fit(day, order):
            before, after = (sum(_counts(item.stop) for item in part) for part in (others[:position], others[position:]))
            options.append((max(found[0][position], 13 * 60), -min(before, after), -position, order))
    return min(options, key=lambda option: option[:3])[3] if options else items


def _probe(place: Place) -> Stop:
    """To test whether a place fits, before it gets an ID."""
    return Stop.model_construct(
        id=None,
        kind="meal" if place.category == "food" else "activity",
        title=place.name,
        start=0,
        duration_minutes=place.duration_minutes,
        place=place,
        locked=False,
        cost_cents=None,
        budget_area="food" if place.category == "food" else "activities",
        note=None,
    )


def _swap(trip: _Trip, days: Sequence[int]) -> bool:
    """Exchange two planned places when both days still fit and the score rises. Bounded by SWAP_PASSES."""

    def value(day: int, travel: int) -> float:
        items, points = trip.items[day], 0.0
        for position, item in enumerate(items):
            if item.stop.place and not item.pinned:
                trip.items[day] = items[:position] + items[position + 1 :]
                points += trip.score(day, item.stop.place)
        trip.items[day] = items
        return points - 0.5 * travel

    changed = False
    current = {day: value(day, found[1]) for day in days if (found := trip.fit(day, trip.items[day]))}
    for _ in range(SWAP_PASSES):
        improved = False
        slots = [(day, position) for day in days for position, item in enumerate(trip.items[day]) if not item.pinned and item.stop.place]
        for (day_a, a), (day_b, b) in combinations(slots, 2):
            before = trip.items[day_a], trip.items[day_b]
            after_a, after_b = list(before[0]), list(before[1])
            if day_a == day_b:
                after_b = after_a
            after_a[a], after_b[b] = before[1][b], before[0][a]
            if not (fit_a := trip.fit(day_a, after_a)) or not (fit_b := trip.fit(day_b, after_b)):
                continue
            trip.items[day_a], trip.items[day_b] = after_a, after_b
            values = {day_a: value(day_a, fit_a[1]), day_b: value(day_b, fit_b[1])}
            if sum(values.values()) > sum(current[day] for day in values) + 1e-6:
                current.update(values)
                improved = changed = True
            else:
                trip.items[day_a], trip.items[day_b] = before
        if not improved:
            break
    return changed


def place_stop(itinerary: Itinerary, day: int, stop: Stop, context: PlanningContext, start: int | None = None) -> Itinerary:
    """Put one stop on a day the user chose. The pace is not a limit here; check() reports it.

    A given start is kept, also outside opening hours; check() reports that too.
    """
    trip = _Trip(itinerary, context)
    trip.day(day)
    trip.drop({stop.id})
    if start is None:
        if itinerary.days[day].rest == "full":
            raise PlanError("day_full")
        if not trip.insert_anywhere(day, stop, any_time=True):
            raise PlanError("day_full" if len(trip.items[day]) >= MAX_STOPS_PER_DAY else "no_time_left")
        return trip.result({day})

    if not 0 <= start <= DAY_MINUTES - stop.duration_minutes:
        raise PlanError("invalid_time")
    stop = stop.model_copy(update={"start": start})
    gaps = [item.stop for item in trip.items[day] if _is_gap(item.stop)]
    same_meal = {gap.id for gap in gaps if not _is_gap(stop) and (meal := _meal_of(stop)) and _meal_of(gap) == meal}
    if len(trip.items[day]) - len(same_meal) >= MAX_STOPS_PER_DAY:
        raise PlanError("day_full")
    new = _Item(stop, False, start, start, DAY_MINUTES, any_hours=True)
    if not trip.insert(day, new, same_meal) and not trip.insert(day, new, {gap.id for gap in gaps}):
        if not _fixed(stop):
            raise PlanError("no_time_left")
        # A booking is a fact, so it goes in; check() shows the clash.
        trip.items[day] = sorted([item for item in trip.items[day] if item.stop.id not in same_meal] + [_Item(stop)], key=lambda item: item.stop.start)
    return trip.result({day})


def arrange(itinerary: Itinerary, day: int, order: Sequence[UUID], context: PlanningContext) -> Itinerary:
    """New order, new times. Locked stops keep their time."""
    trip = _Trip(itinerary, context)
    stops = {item.stop.id: item.stop for item in trip.items[trip.day(day)]}
    if len(order) != len(stops) or set(order) != set(stops):
        raise PlanError("invalid_order")
    if not stops:
        return itinerary
    ordered = [stops[stop_id] for stop_id in order]
    pinned = [stop.start for stop in ordered if _fixed(stop)]
    if pinned != sorted(pinned):
        raise PlanError("invalid_order")
    first = min(stop.start for stop in ordered)
    # Prefer the usual meal times and the hour the day began; the order the user asked for matters more than either.
    for meals in (True, False):
        for begin in dict.fromkeys((max(first, trip.prefs.day_start), trip.prefs.day_start)):
            items = [trip.loose(stop, False) if _fixed(stop) or (meals and _meal_of(stop)) else _Item(stop, False, begin, DAY_MINUTES, trip.prefs.day_end) for stop in ordered]
            if trip.fit(day, items):
                trip.settle(day, items)
                return trip.result({day})
    raise PlanError("no_time_left")


def redistribute(itinerary: Itinerary, stops: Sequence[Stop], days: Collection[int], context: PlanningContext) -> tuple[Itinerary, list[Stop]]:
    """Spread stops over these days within the pace. The second value is what fits nowhere; it is no longer in the plan."""
    trip = _Trip(itinerary, context)
    scope = [day for day in _days(trip, days) if trip.caps[day]]
    present = {item.stop.id for items in trip.items for item in items}
    moving = [stop for stop in stops if not _fixed(stop)]
    left_over = [stop for stop in stops if _fixed(stop) and stop.id not in present]
    trip.drop({stop.id for stop in moving})
    touched = set()
    for stop in moving:
        if _is_gap(stop):
            left_over.append(stop)
            continue
        options = [day for day in scope if not _counts(stop) or trip.activities(day) < trip.caps[day]]
        options.sort(key=lambda day: (3 * trip.activities(day) - (trip.score(day, stop.place) if stop.place else 0), day))
        for day in options:
            if trip.insert_anywhere(day, stop, any_time=False):
                touched.add(day)
                break
        else:
            left_over.append(stop)
    return trip.result(touched), left_over


def from_hotel(itinerary: Itinerary, context: PlanningContext) -> Itinerary:
    """The same places on the same days, in the order with the shortest way from and back to the hotel."""
    trip = _Trip(itinerary, context)
    for day, items in enumerate(trip.items if trip.base else []):
        slots = [position for position, item in enumerate(items) if item.stop.place and not _fixed(item.stop) and not _is_food(item.stop)]
        now = trip.fit(day, items)
        if now is None or not 2 <= len(slots) <= LARGEST_ORDER:
            continue
        best, shortest = None, now[1]
        for places in permutations(slots):
            order = [trip.loose(item.stop, False) for item in items]
            for slot, position in zip(slots, places):
                order[slot] = trip.loose(items[position].stop, False)
            if (found := trip.fit(day, order)) and found[1] < shortest:
                best, shortest = order, found[1]
        if best:
            trip.settle(day, best)
    return trip.result(range(len(trip.items)))


def legs(itinerary: Itinerary) -> list[Leg]:
    """How to get from place to place on every day. The hotel, if there is one, is the first and the last place."""
    found: list[Leg] = []

    def add(day: int, before: tuple[UUID | None, Point] | None, after: tuple[UUID | None, Point]) -> None:
        if before and (way := ways(before[1], after[1], itinerary.preferences.mode)):
            found.append(Leg(**way.model_dump(), day=day, from_stop=before[0], to_stop=after[0]))

    hotel: tuple[UUID | None, Point] | None = (None, itinerary.hotel.position) if itinerary.hotel else None
    for day, item in enumerate(itinerary.days):
        before = hotel
        for stop in item.stops:
            if stop.place:
                add(day, before, (stop.id, stop.place.position))
                before = stop.id, stop.place.position
            elif not _nowhere(stop):
                before = None
        if hotel and before and before is not hotel:
            add(day, before, hotel)
    return found


def retime(itinerary: Itinerary, days: Collection[int], context: PlanningContext) -> Itinerary:
    trip = _Trip(itinerary, context)
    return trip.result(_days(trip, days))


# --- Rules and money ---


def check(itinerary: Itinerary, context: PlanningContext) -> list[Notice]:
    """Every rule broken or unknown, together with the notices of the providers."""
    trip = _Trip(itinerary, context)
    found: dict[tuple, Notice] = {}

    def add(code: NoticeCode, severity: Severity, day: int | None = None, stop: Stop | None = None, detail: str | None = None) -> None:
        note = Notice(code=code, severity=severity, day=day, stop_id=stop.id if stop else None, detail=detail)
        found.setdefault((code,) if code in ONCE else (code, day, note.stop_id, None if stop else detail), note)

    for note in context.notices:
        found.setdefault((note.code,) if note.code in ONCE else (note.code, note.day, note.stop_id, note.detail), note)
    budget = budget_summary(itinerary)
    if budget.remaining_cents is not None and budget.remaining_cents < 0:
        add("over_budget", "warning")
    for line in budget.lines:
        if line.allowed_cents is not None and line.planned_cents > line.allowed_cents:
            add("over_budget", "warning", detail=line.area)
    if not context.places:
        add("no_candidates", "warning")

    for index, day in enumerate(itinerary.days):
        weather = context.weather.get(day.date) or day.weather
        if trip.rainy[index] is None:
            add("weather_unknown", "info")
        if weather and weather.source.origin == "simulated":
            add("simulated_data", "info")
        fixed = [item.stop for item in trip.items[index] if _counts(item.stop) and _fixed(item.stop)]
        if day.rest == "full":
            for stop in fixed:
                add("locked_conflict", "warning", index, stop)
        if trip.activities(index) > (trip.caps[index] if day.rest != "full" else len(fixed)):
            add("too_many_stops", "warning", index)
        if context.places and not day.stops and trip.caps[index] and not _additions(trip, index):
            add("no_candidates", "info", index)
        last: Stop | None = None  # the stop that ends last so far
        located: Stop | None = None
        for stop in (item.stop for item in trip.items[index]):
            if stop.start < trip.prefs.day_start or stop.end > trip.prefs.day_end:
                add("outside_day", "warning", index, stop)
            if last and stop.start < last.end:
                add("overlap", "error", index, stop)
            elif last and located and not _nowhere(stop):
                minutes = trip.travel(located, stop)
                if minutes is not None and max(last.end, located.end) + minutes > stop.start:
                    add("too_little_travel_time", "warning", index, stop)
            if located and not _nowhere(stop) and trip.travel(located, stop) is None:
                add("travel_time_estimated", "info")
            if stop.cost_cents is None and stop.kind != "free" and not _is_gap(stop):
                add("cost_unknown", "info", index, stop)
            if stop.place:
                hours = _hours(stop.place, trip.weekdays[index])
                if hours is None:
                    add("hours_unknown", "info", index, stop)
                elif not any(opens <= stop.start and stop.end <= closes for opens, closes in hours):
                    add("closed", "error", index, stop)
                if trip.rainy[index] and stop.place.indoor is False:
                    add("rain_outdoors", "warning", index, stop)
                if stop.place.source.origin == "simulated":
                    add("simulated_data", "info")
            if last is None or stop.end > last.end:
                last = stop
            if not _nowhere(stop):
                located = stop
    return list(found.values())


def budget_summary(itinerary: Itinerary) -> BudgetSummary:
    planned: Counter[str] = Counter()
    unknown: Counter[str] = Counter()
    for stop in (stop for day in itinerary.days for stop in day.stops):
        planned[stop.budget_area] += stop.cost_cents or 0
        unknown[stop.budget_area] += stop.cost_cents is None
    total, spent = itinerary.budget.total_cents, sum(planned.values())
    return BudgetSummary(
        total_cents=total,
        planned_cents=spent,
        remaining_cents=None if total is None else total - spent,
        lines=[BudgetLine(area=area, planned_cents=planned[area], allowed_cents=itinerary.budget.areas.get(area), unknown_costs=unknown[area]) for area in get_args(BudgetArea)],
    )


# --- Options ---


def _options(trip: _Trip, stop_id: UUID) -> list[Suggestion]:
    """Other places that fit exactly into the time of this stop, best first."""
    day, position = trip.find(stop_id)
    items = trip.items[day]
    stop = items[position].stop
    if _fixed(stop):
        return []
    others = [*items[:position], *items[position + 1 :]]

    def route(order: Sequence[_Item]) -> int | None:
        timed = trip.with_travel([item.stop for item in order])
        placed = [entry for entry in timed if not _nowhere(entry)]
        legs = [entry.travel_before_minutes for entry in (placed if trip.base else placed[1:])]
        return None if None in legs else sum(minutes or 0 for minutes in legs)

    before, used, options = route(items), trip.used(), []
    trip.items[day] = others
    left = trip.left(stop.budget_area)
    for place in trip.places.values():
        if place.id in used or (place.category == "food") != _is_food(stop):
            continue
        cost = trip.cost(place)
        if left is not None and cost and cost > left and (stop.cost_cents is None or cost > stop.cost_cents):
            continue
        new = _Item(_probe(place), False, stop.start, stop.start, max(trip.prefs.day_end, stop.end))
        order = [*others[:position], new, *others[position:]]
        if not trip.fit(day, order):
            continue
        after = route(order)
        change = None if before is None or after is None else after - before
        saved = None if cost is None or stop.cost_cents is None else cost - stop.cost_cents
        near = [trip.travel(item.stop, new.stop) for item in others if item.stop.place]
        facts: dict[Reason, bool] = {
            "matches_interest": place.category in trip.prefs.interests,
            "close_by": any(minutes is not None and minutes <= CLOSE_BY for minutes in near),
            "cheaper": saved is not None and saved < 0,
            "indoor": bool(trip.rainy[day] and place.indoor),
            "less_travel": change is not None and change < 0,
            "open": place.openings is not None,
            "hours_unknown": place.openings is None,
        }
        points = trip.score(day, place) - (20 * cost / left if left and left > 0 and cost else 0)
        options.append(
            (
                -points,
                place.id,
                Suggestion(
                    code="alternative_place",
                    operation=Replace(stop_id=stop_id, place_id=place.id),
                    place=place,
                    cost_change_cents=saved,
                    travel_change_minutes=change,
                    reasons=[reason for reason, true in facts.items() if true],
                ),
            )
        )
    trip.items[day] = items
    return [option for _, _, option in sorted(options, key=lambda entry: entry[:2])]


def _recommend_first(options: list[Suggestion]) -> list[Suggestion]:
    return [option.model_copy(update={"recommended": index == 0}) for index, option in enumerate(options)]


def alternatives(itinerary: Itinerary, stop_id: UUID, context: PlanningContext, limit: int = 3) -> list[Suggestion]:
    return _recommend_first(_options(_Trip(itinerary, context), stop_id)[:limit])


def _additions(trip: _Trip, day: int, skip: Collection[str] = ()) -> Suggestion | None:
    """The best place for free time on this day that moves nothing else."""
    if trip.activities(day) >= trip.caps[day] or len(trip.items[day]) >= MAX_STOPS_PER_DAY:
        return None
    for place in trip.ranked(day, food=False, candidates=[place for place in trip.places.values() if place.id not in skip]):
        new = _Item(_probe(place), False, trip.prefs.day_start, DAY_MINUTES, trip.prefs.day_end)
        order = trip.best_position(day, trip.items[day], new)
        if order and (found := trip.fit(day, order)):
            facts: dict[Reason, bool] = {
                "matches_interest": place.category in trip.prefs.interests,
                "indoor": bool(trip.rainy[day] and place.indoor),
                "open": place.openings is not None,
                "hours_unknown": place.openings is None,
            }
            return Suggestion(
                code="fill_free_time",
                operation=Add(day=day, place_id=place.id, start=found[0][order.index(new)]),
                place=place,
                cost_change_cents=trip.cost(place),
                reasons=[reason for reason, true in facts.items() if true],
            )
    return None


def suggestions(itinerary: Itinerary, context: PlanningContext, limit: int = 5) -> list[Suggestion]:
    """Useful changes only, most pressing first: money, rain, rest, free time."""
    trip = _Trip(itinerary, context)
    found = [*_save_money(trip), *_avoid_rain(trip), *_rest(trip)]
    skip = {option.place.id for option in found if option.place}
    free: list[Suggestion] = []
    for day in sorted(range(len(trip.items)), key=lambda day: (trip.activities(day), day)):
        if len(free) < 2 and (option := _additions(trip, day, skip)):
            free.append(option)
            if option.place:
                skip.add(option.place.id)
    return _recommend_first([*found, *free][:limit])


def _save_money(trip: _Trip) -> list[Suggestion]:
    summary = budget_summary(trip.itinerary)
    over = {line.area: line.planned_cents - line.allowed_cents for line in summary.lines if line.allowed_cents is not None and line.planned_cents > line.allowed_cents}
    if summary.remaining_cents is not None and summary.remaining_cents < 0:
        over = {line.area: max(-summary.remaining_cents, over.get(line.area, 0)) for line in summary.lines}
    stops = [item.stop for items in trip.items for item in items if not _fixed(item.stop) and item.stop.cost_cents and item.stop.budget_area in over]
    if not stops:
        return []
    cheaper: list[tuple[int, str, Suggestion]] = []
    for stop in stops:
        options = [option for option in _options(trip, stop.id) if "cheaper" in option.reasons]
        if options:
            cheaper.append((options[0].cost_change_cents or 0, str(stop.id), options[0].model_copy(update={"code": "cheaper_place"})))
    cheaper.sort(key=lambda option: option[:2])
    # The cheapest stop that solves it alone, or else the most expensive one.
    priced = [(stop.cost_cents or 0, str(stop.id), stop) for stop in stops]
    enough = [item for item in priced if item[0] >= over[item[2].budget_area]]
    cost, _, drop = min(enough, key=lambda item: item[:2]) if enough else max(priced, key=lambda item: item[:2])
    return [
        *(option for _, _, option in cheaper[:1]),
        Suggestion(code="drop_stop", operation=Remove(stop_id=drop.id), place=drop.place, cost_change_cents=-cost, reasons=["saves_money"]),
    ]


def _avoid_rain(trip: _Trip) -> list[Suggestion]:
    found: list[Suggestion] = []
    taken: set[str] = set()
    for day, items in enumerate(trip.items):
        for stop in [item.stop for item in items] if trip.rainy[day] else []:
            if stop.place and stop.place.indoor is False and len(found) < 2:
                option = next((option for option in _options(trip, stop.id) if option.place and option.place.indoor and option.place.id not in taken), None)
                if option and option.place:
                    taken.add(option.place.id)
                    found.append(option.model_copy(update={"code": "swap_for_rain"}))
    return found


def _rest(trip: _Trip) -> list[Suggestion]:
    full_days = 0
    for day, planned in enumerate(trip.itinerary.days):
        busy = planned.rest == "none" and trip.activities(day) >= PACE[trip.prefs.pace]
        if full_days >= 2 and busy and any(_counts(stop) and not _fixed(stop) for stop in planned.stops):
            return [Suggestion(code="add_rest_day", operation=SetRest(day=day, rest="half"), reasons=["lighter_day"])]
        full_days = full_days + 1 if busy else 0
    return []
