from __future__ import annotations

import random
import time
from datetime import date, timedelta
from itertools import count
from uuid import UUID

import pytest

from backend.app.features.planner import engine, optimiser
from backend.app.features.planner.contracts import (
    Add,
    Budget,
    Day,
    DayWeather,
    Destination,
    Itinerary,
    Notice,
    Opening,
    Place,
    PlanError,
    PlanningContext,
    Point,
    Preferences,
    Remove,
    Replace,
    SetRest,
    SourceRef,
    Stop,
)

MONDAY = date(2027, 5, 3)
USER = SourceRef(name="Test", origin="user")
numbers = count(1)


def daily(opens: int, closes: int) -> list[Opening]:
    return [Opening(weekday=weekday, opens=opens, closes=closes) for weekday in range(7)]


def place(name: str, category: str = "sight", *, at: tuple[float, float] = (0, 0), **values) -> Place:
    """``at`` is in kilometres; the test travel time is ten minutes per kilometre."""
    return Place(
        id=name,
        name=name,
        category=category,
        position=Point(latitude=at[0] / 100, longitude=at[1] / 100),
        source=USER,
        **{"duration_minutes": 90, "cost_cents": 0, "openings": daily(8 * 60, 22 * 60), **values},
    )


def travel(a: Point, b: Point, mode: str) -> int:
    return round((abs(a.latitude - b.latitude) + abs(a.longitude - b.longitude)) * 1000)


def stop(title: str, start: int, minutes: int = 60, **values) -> Stop:
    return Stop(id=UUID(int=next(numbers)), title=title, start=start, duration_minutes=minutes, **{"kind": "activity", "cost_cents": 0, **values})


def trip(days: int | list[Day] = 1, *, budget: Budget | None = None, **preferences) -> Itinerary:
    planned = (
        [Day(date=MONDAY + timedelta(days=index)) for index in range(days)]
        if isinstance(days, int)
        else [day.model_copy(update={"date": MONDAY + timedelta(days=index)}) for index, day in enumerate(days)]
    )
    return Itinerary(
        destination=Destination(name="Testville", country="PT", latitude=0, longitude=0), days=planned, budget=budget or Budget(), preferences=Preferences(**preferences)
    )


def day(*stops: Stop, rest: str = "none") -> Day:
    return Day(date=MONDAY, rest=rest, stops=list(stops))


def context(*places: Place, rain: dict[int, int] | None = None, travel_time=travel) -> PlanningContext:
    weather = {
        MONDAY + timedelta(days=index): DayWeather(date=MONDAY + timedelta(days=index), low=10, high=20, rain_chance=chance, summary="", source=USER)
        for index, chance in (rain or {}).items()
    }
    return PlanningContext(places=places, travel=travel_time, weather=weather)


def codes(itinerary: Itinerary, data: PlanningContext) -> list[str]:
    return [notice.code for notice in optimiser.check(itinerary, data)]


def titles(itinerary: Itinerary, index: int = 0) -> list[str]:
    return [item.title for item in itinerary.days[index].stops]


def activities(itinerary: Itinerary, index: int = 0) -> list[Stop]:
    return [item for item in itinerary.days[index].stops if item.kind == "activity"]


BROKEN = {"closed", "outside_day", "overlap", "too_little_travel_time", "over_budget", "too_many_stops", "locked_conflict"}


# --- replan ---


@pytest.mark.parametrize(("pace", "expected"), [("relaxed", 2), ("normal", 3), ("full", 4)])
def test_one_day_follows_the_pace_and_keeps_meal_gaps(pace, expected):
    data = context(*(place(f"p{index}", duration_minutes=60) for index in range(8)))
    planned = optimiser.replan(trip(pace=pace), [0], data)
    assert len(activities(planned)) == expected
    lunch, dinner = [item for item in planned.days[0].stops if item.kind == "meal"]
    assert (lunch.title, lunch.place, lunch.cost_cents, dinner.title) == ("Lunch", None, None, "Dinner")
    assert 12 * 60 <= lunch.start <= 14 * 60 and dinner.start >= 18 * 60
    assert not BROKEN & set(codes(planned, data))


def test_locked_stop_in_the_middle_and_lunch_reservation_stay():
    locked = stop("Tour", 15 * 60, 90, locked=True, place=place("tour", at=(1, 0)))
    booked = stop("Table for two", 12 * 60 + 30, 75, kind="reservation")
    data = context(*(place(f"p{index}", duration_minutes=60) for index in range(6)))
    planned = optimiser.replan(trip([day(booked, locked)], pace="full"), [0], data)
    by_id = {item.id: item for item in planned.days[0].stops}
    for original in (locked, booked):
        assert by_id[original.id].model_copy(update={"travel_before_minutes": None}) == original
    assert [item.kind for item in planned.days[0].stops].count("meal") == 1  # dinner only
    assert not BROKEN & set(codes(planned, data))


def test_everything_closed_or_no_candidates_leaves_the_day_empty():
    closed = context(place("a", openings=[]), place("b", openings=[Opening(weekday=3, opens=600, closes=900)]))
    for data in (closed, context()):
        planned = optimiser.replan(trip(), [0], data)
        assert planned.days[0].stops == []
        assert "no_candidates" in codes(planned, data)


def test_short_opening_hours_decide_the_time():
    data = context(place("evening", openings=daily(16 * 60, 17 * 60 + 30)), place("other"))
    planned = optimiser.replan(trip(), [0], data)
    assert next(item for item in planned.days[0].stops if item.title == "evening").start == 16 * 60


def test_budget_limits_and_unknown_costs():
    data = context(place("dear", "view", cost_cents=5000), place("cheap", cost_cents=1000), place("unknown", cost_cents=None))
    planned = optimiser.replan(trip(budget=Budget(total_cents=2500), interests=["view"], travellers=2), [0], data)
    assert {item.title: item.cost_cents for item in activities(planned)} == {"cheap": 2000, "unknown": None}
    assert "over_budget" not in codes(planned, data)
    capped = optimiser.replan(trip(budget=Budget(total_cents=2500, areas={"stay": 2000})), [0], data)
    assert "cheap" not in titles(capped)  # what is meant for the hotel is not spent on tickets


def test_rain_moves_outdoor_places_to_the_dry_day():
    data = context(
        *(place(f"park{index}", "nature", indoor=False) for index in range(2)), *(place(f"museum{index}", "museum", indoor=True) for index in range(2)), rain={0: 90, 1: 0}
    )
    planned = optimiser.replan(trip(2, pace="relaxed"), [0, 1], data)
    assert {item.place.category for item in activities(planned, 0)} == {"museum"}
    assert {item.place.category for item in activities(planned, 1)} == {"nature"}


def test_days_stay_in_one_area():
    data = context(*(place(f"{area}{index}", at=(0, km), area=area) for area, km in (("east", 0), ("west", 5)) for index in range(3)))
    planned = optimiser.replan(trip(2), [0, 1], data)
    assert [len({item.place.area for item in activities(planned, index)}) for index in (0, 1)] == [1, 1]


def test_food_candidates_fill_the_meals_and_few_places_are_spread():
    data = context(place("bistro", "food", openings=daily(18 * 60, 22 * 60)), place("cafe", "food", openings=daily(8 * 60, 15 * 60)), place("a"), place("b"))
    planned = optimiser.replan(trip(2), [0, 1], data)
    assert [len(activities(planned, index)) for index in (0, 1)] == [1, 1]
    meals = {item.title: item for item in planned.days[0].stops if item.kind == "meal"}
    assert set(meals) == {"cafe", "bistro"} and meals["bistro"].budget_area == "food"


def test_probable_hours_decide_the_time_but_stay_unknown():
    evening = place("evening", openings=None, likely=daily(16 * 60, 17 * 60 + 30))
    museum = place("museum", "museum", openings=None)
    undated = context(evening, museum)
    planned = optimiser.replan(trip(), [0], undated)
    starts = {item.title: item.start for item in activities(planned)}
    assert starts["evening"] == 16 * 60 and starts["museum"] >= 10 * 60
    assert codes(planned, undated).count("hours_unknown") == 2
    monday_off = place("monday off", openings=None, likely=daily(9 * 60, 18 * 60)[1:])
    dated = optimiser.replan(trip(2), [0, 1], context(monday_off, place("open")))
    assert "monday off" not in titles(dated) and "monday off" in titles(dated, 1)
    assert "monday off" in titles(optimiser.replan(trip(), [0], context(monday_off)))  # without real dates no weekday counts


def test_lunch_lies_between_the_visits():
    data = context(*(place(f"p{index}", duration_minutes=60) for index in range(4)))
    kinds = [item.kind for item in optimiser.replan(trip(), [0], data).days[0].stops]
    assert kinds == ["activity", "activity", "meal", "activity", "meal"]


def test_dinner_is_no_coffee_and_lies_on_the_way():
    data = context(
        place("a"), place("far", "food", at=(3, 0), known=30), place("near", "food", at=(0.5, 0)), *(place(name, "food", duration_minutes=45) for name in ("coffee", "tea"))
    )
    planned = optimiser.replan(trip(), [0], data)
    lunch, dinner = [item.title for item in planned.days[0].stops if item.kind == "meal"]
    assert (lunch, dinner) == ("coffee", "near")


def test_each_day_begins_in_another_neighbourhood():
    famous = [place(f"famous{index}", at=(0, index / 10), known=30) for index in range(4)]
    other = [place(f"other{index}", at=(0, 5 + index / 10), known=10) for index in range(4)]
    planned = optimiser.replan(trip(2), [0, 1], context(*famous, *other))
    assert [{item.title[:5] for item in activities(planned, index)} for index in (0, 1)] == [{"famou"}, {"other"}]


def test_replan_is_stable_and_keeps_ids_own_entries_and_other_days():
    data = context(*(place(f"p{index}") for index in range(9)))
    plan = trip([day(stop("Buy a SIM card", 10 * 60, 30)), day()])
    first = optimiser.replan(plan, [0, 1], data)
    assert first == optimiser.replan(plan, [0, 1], data)
    again = optimiser.replan(first, [0], data)
    assert again.days[1] == first.days[1]
    assert "Buy a SIM card" in titles(again)
    before = {item.place.id: item.id for item in activities(first) if item.place}
    after = {item.place.id: item.id for item in activities(again) if item.place}
    assert before.keys() & after.keys() and all(before[key] == after[key] for key in before.keys() & after.keys())


def test_new_id_never_collides_with_a_replaced_stop():
    planned = optimiser.replan(trip(pace="relaxed"), [0], context(place("a")))
    taken = next(item for item in planned.days[0].stops if item.place)
    held = taken.model_copy(update={"place": place("b"), "title": "b", "locked": True})
    result = optimiser.replan(trip([day(held)], pace="relaxed"), [0], context(place("a"), place("b")))
    Itinerary.model_validate(result.model_dump())
    assert {"a", "b"} <= set(titles(result))


# --- place_stop, arrange, redistribute, retime ---


def test_place_stop_uses_a_gap_and_moves_others_only_when_needed():
    # Same position, so only the length of the stops matters.
    here = place("here")
    morning, late, new = stop("Morning", 540, 120, place=here), stop("Late", 840, place=here), stop("New", 0, place=here)
    result = optimiser.place_stop(trip([day(morning, late)]), 0, new, context())
    assert {item.title: item.start for item in result.days[0].stops} == {"Morning": 540, "New": 660, "Late": 840}
    pushed = optimiser.place_stop(trip([day(morning, late)]), 0, new, context(), start=840)
    assert {item.title: item.start for item in pushed.days[0].stops} == {"Morning": 540, "New": 840, "Late": 900}


def refused(*arguments, **options) -> str:
    with pytest.raises(PlanError) as error:
        optimiser.place_stop(*arguments, **options)
    return error.value.code


def test_place_stop_errors_and_bookings():
    data, new = context(), stop("New", 0, 15)
    blocked = trip([day(stop("All day", 9 * 60, 12 * 60, locked=True))])
    assert refused(blocked, 0, new, data) == "no_time_left"
    assert refused(blocked, 0, new, data, start=10 * 60) == "no_time_left"
    booked = optimiser.place_stop(blocked, 0, stop("Boat", 600, kind="reservation"), data, start=10 * 60)
    assert "overlap" in codes(booked, data)
    assert refused(trip([day(rest="full")]), 0, new, data) == "day_full"
    assert refused(trip([day(*(stop(str(index), 540 + 15 * index, 15) for index in range(12)))]), 0, new, data) == "day_full"
    assert refused(trip([day(*(stop(str(index), 540 + 15 * index, 15) for index in range(12)))]), 0, new, data, start=20 * 60) == "day_full"
    assert refused(trip(), 3, new, data) == "unknown_day"


def test_stop_close_to_midnight():
    data, walk = context(), stop("Night walk", 0, 60)
    result = optimiser.place_stop(trip(), 0, walk, data, start=23 * 60)
    assert result.days[0].stops[0].end == 24 * 60 and codes(result, data).count("outside_day") == 1
    assert titles(optimiser.replan(result, [0], context(place("a"))))[-1] == "Night walk"
    assert refused(trip(), 0, walk, data, start=23 * 60 + 30) == "invalid_time"


def test_a_restaurant_takes_the_lunch_gap():
    data = context(place("a"), place("cafe", "food"))
    planned = optimiser.replan(trip(), [0], context(place("a")))
    cafe = stop("cafe", 0, 60, kind="meal", place=place("cafe", "food"), budget_area="food")
    for start in (None, 12 * 60 + 30):
        result = optimiser.place_stop(planned, 0, cafe, data, start=start)
        assert "Lunch" not in titles(result) and {"Dinner", "cafe"} <= set(titles(result))


def test_arrange_changes_the_order_around_a_locked_stop():
    a, fixed, b = stop("A", 9 * 60, place=place("a")), stop("Fixed", 13 * 60, locked=True, place=place("f", at=(3, 0))), stop("B", 16 * 60, place=place("b"))
    data, plan = context(), trip([day(a, fixed, b)])
    result = optimiser.arrange(plan, 0, [b.id, fixed.id, a.id], data)
    assert [(item.title, item.start, item.travel_before_minutes) for item in result.days[0].stops] == [("B", 540, None), ("Fixed", 780, 30), ("A", 870, 30)]
    with pytest.raises(PlanError) as error:
        optimiser.arrange(plan, 0, [a.id, b.id], data)
    assert error.value.code == "invalid_order"
    early, later = (stop(name, start, kind="reservation") for name, start in (("Early", 600), ("Later", 900)))
    with pytest.raises(PlanError) as error:
        optimiser.arrange(trip([day(early, later)]), 0, [later.id, early.id], data)
    assert error.value.code == "invalid_order"


def test_rest_day_spreads_stops_and_returns_what_does_not_fit():
    stops = [stop(name, 540 + 120 * index, 60) for index, name in enumerate("XYZ")]
    plan = trip([day(stop("A", 540)), day(*stops, rest="full"), day(stop("B", 540))], pace="relaxed")
    result, left = optimiser.redistribute(plan, stops, [0, 2], context())
    assert [len(item.stops) for item in result.days] == [2, 0, 2]
    assert [item.title for item in left] == ["Z"]
    assert {item.id for index in (0, 2) for item in result.days[index].stops} >= {stops[0].id, stops[1].id}


def test_retime_changes_only_travel_and_looks_through_a_meal_gap():
    a, lunch, b = stop("A", 540, place=place("a")), stop("Lunch", 720, kind="meal", budget_area="food"), stop("B", 840, place=place("b", at=(2, 0)))
    result = optimiser.retime(trip([day(a, lunch, b)]), [0], context())
    assert [(item.start, item.travel_before_minutes) for item in result.days[0].stops] == [(540, None), (720, None), (840, 20)]


# --- check and budget ---


def test_check_reports_each_broken_or_unknown_rule_without_floods():
    unknown = place("u", openings=None, cost_cents=None, indoor=False)
    simulated = unknown.model_copy(update={"id": "s", "source": SourceRef(name="Sample", origin="simulated")})
    plan = trip(
        [
            day(stop("A", 540, 120, place=unknown, cost_cents=None), stop("B", 600, place=simulated), stop("C", 1200, 90, place=simulated)),
            day(stop("D", 540, place=place("shut", openings=[])), stop("E", 600, place=place("far", at=(9, 0)))),
        ]
    )
    data = PlanningContext(places=(unknown,), travel=lambda a, b, mode: None, weather=context(rain={0: 80}).weather, notices=(Notice(code="simulated_data", severity="info"),))
    found = codes(plan, data)
    assert {code: found.count(code) for code in set(found)} == {
        "overlap": 1,
        "outside_day": 1,
        "hours_unknown": 3,
        "cost_unknown": 1,
        "rain_outdoors": 3,
        "simulated_data": 1,
        "travel_time_estimated": 1,
        "weather_unknown": 1,
        "closed": 1,
    }
    assert "too_little_travel_time" in codes(plan, context())


def test_budget_summary():
    plan = trip(
        [day(stop("A", 540, cost_cents=700), stop("B", 700, cost_cents=None), stop("Hotel", 900, cost_cents=600, budget_area="stay"))],
        budget=Budget(total_cents=1000, areas={"stay": 500}),
    )
    summary = optimiser.budget_summary(plan)
    assert (summary.planned_cents, summary.remaining_cents) == (1300, -300)
    lines = {line.area: (line.planned_cents, line.allowed_cents, line.unknown_costs) for line in summary.lines}
    assert lines == {"stay": (600, 500, 0), "food": (0, None, 0), "transport": (0, None, 0), "activities": (700, None, 1), "other": (0, None, 0)}
    assert [notice.detail for notice in optimiser.check(plan, context()) if notice.code == "over_budget"] == [None, "stay"]


def test_a_limit_that_is_just_reached_is_kept():
    park, hall = stop("Park", 540, place=place("park", indoor=False)), stop("Hall", 660, place=place("hall", indoor=None))
    wet = [notice.stop_id for notice in optimiser.check(trip([day(park, hall)]), context(rain={0: 50})) if notice.code == "rain_outdoors"]
    assert wet == [park.id]  # "unknown" is not "outdoors"
    assert "closed" in codes(trip([day(stop("Late", 600, place=place("late", openings=daily(540, 630))))]), context())
    assert "over_budget" not in codes(trip([day(stop("Hotel", 900, cost_cents=500, budget_area="stay"))], budget=Budget(total_cents=900, areas={"stay": 500})), context())
    assert "dear" in titles(optimiser.replan(trip(budget=Budget(total_cents=1000)), [0], context(place("dear", cost_cents=1000))))


def test_half_a_rest_day_takes_half_the_pace():
    planned = optimiser.replan(trip([day(rest="half")], pace="full"), [0], context(*(place(f"p{index}", duration_minutes=60) for index in range(8))))
    assert len(activities(planned)) == 2


def test_an_unknown_way_keeps_half_an_hour_free():
    first, new = stop("A", 540, place=place("a")), stop("New", 0, place=place("b"))
    result = optimiser.place_stop(trip([day(first)]), 0, new, context(travel_time=lambda a, b, mode: None))
    assert [(item.title, item.start) for item in result.days[0].stops] == [("A", 540), ("New", 630)]


# --- Options ---


def test_alternatives_fit_the_slot_and_explain_themselves():
    before, chosen, after = (
        stop("A", 540, 60, place=place("a")),
        stop("Old", 660, 60, place=place("old", at=(2, 0), cost_cents=900), cost_cents=900),
        stop("Z", 780, 60, place=place("z")),
    )
    data = context(
        place("good", "view", duration_minutes=60, cost_cents=500),
        place("long", duration_minutes=180),
        place("shut", openings=[]),
        place("far", at=(9, 0), duration_minutes=60),
        place("vague", duration_minutes=60, cost_cents=None, openings=None),
        place("a"),
        place("cafe", "food"),
    )
    plan = trip([day(before, chosen, after)], interests=["view"])
    options = optimiser.alternatives(plan, chosen.id, data)
    assert [option.place.id for option in options] == ["good", "vague"]
    assert [option.recommended for option in options] == [True, False]
    assert (options[0].cost_change_cents, options[0].travel_change_minutes) == (-400, -40)
    assert set(options[0].reasons) == {"matches_interest", "close_by", "cheaper", "less_travel", "open"}
    assert options[1].cost_change_cents is None and "hours_unknown" in options[1].reasons
    changed = engine.apply(plan, options[0].operation, data)
    assert [(item.id, item.start) for item in changed.days[0].stops] == [(item.id, item.start) for item in plan.days[0].stops]
    locked = trip([day(chosen.model_copy(update={"locked": True}))])
    assert optimiser.alternatives(locked, chosen.id, data) == []


def test_suggestions_cover_money_rain_rest_and_free_time():
    dear = stop("Dear", 540, 90, place=place("dear", cost_cents=5000), cost_cents=5000)
    park = stop("Park", 540, 90, place=place("park", "nature", indoor=False))
    busy = [day(*(stop(f"{index}{hour}", hour * 60) for hour in (9, 11, 14))) for index in range(3)]
    data = context(place("free"), place("museum", "museum", indoor=True), rain={0: 90})
    cases = [
        (trip([day(dear)], budget=Budget(total_cents=1000)), ["cheaper_place", "drop_stop"], (Replace, Remove)),
        (trip([day(park)]), ["swap_for_rain", "fill_free_time"], (Replace, Add)),
        (trip(busy), ["add_rest_day"], (SetRest,)),
    ]
    for plan, expected, operations in cases:
        found = optimiser.suggestions(plan, data)
        assert [item.code for item in found][: len(expected)] == expected
        assert [item.recommended for item in found] == [index == 0 for index in range(len(found))]
        for item, operation in zip(found, operations):
            assert isinstance(item.operation, operation)
            assert engine.apply(plan, item.operation, data) != plan
    assert "add_rest_day" not in [item.code for item in optimiser.suggestions(trip(busy[:2]), data)]


# --- Generated plans ---


def generated(seed: int) -> tuple[Itinerary, PlanningContext]:
    rng = random.Random(seed)
    places = [
        place(
            f"p{index:03}",
            rng.choice(["sight", "museum", "food", "nature", "view", "shopping"]),
            at=(rng.randint(0, 6), rng.randint(0, 6)),
            area=rng.choice(["north", "south", None]),
            indoor=rng.choice([True, False, None]),
            duration_minutes=rng.choice([30, 60, 90, 120, 200]),
            cost_cents=rng.choice([None, 0, 500, 2500]),
            openings=rng.choice([None, [], daily(600, 1020), daily(540, 1200), [Opening(weekday=rng.randint(0, 6), opens=600, closes=1100)]]),
        )
        for index in range(rng.randint(0, 60))
    ]
    days = []
    for _ in range(rng.randint(1, 7)):
        fixed = [stop("Fixed", rng.choice([600, 750, 900, 1320]), rng.choice([45, 90]), **rng.choice([{"locked": True}, {"kind": "reservation"}]))] if rng.random() < 0.4 else []
        days.append(day(*fixed, rest=rng.choice(["none", "none", "none", "half", "full"])))
    plan = trip(
        days,
        budget=Budget(total_cents=rng.choice([None, 0, 6000, 40000])),
        travellers=rng.randint(1, 3),
        pace=rng.choice(["relaxed", "normal", "full"]),
        interests=rng.sample(["museum", "nature", "view"], 2),
    )
    unknown_routes = rng.random() < 0.3
    return plan, context(*places, rain={index: rng.choice([0, 90]) for index in range(3)}, travel_time=(lambda a, b, mode: None) if unknown_routes else travel)


@pytest.mark.parametrize("seed", range(40))
def test_generated_plans_break_no_rule_and_every_option_works(seed):
    plan, data = generated(seed)
    fixed = {item.id: (index, item.start, item.duration_minutes) for index, planned in enumerate(plan.days) for item in planned.stops}
    everything = range(len(plan.days))
    result = optimiser.replan(plan, everything, data)

    def assert_sound(itinerary: Itinerary) -> None:
        Itinerary.model_validate(itinerary.model_dump())
        for notice in optimiser.check(itinerary, data):
            assert notice.code not in BROKEN or notice.stop_id in fixed, notice
        used = [item.place.id for planned in itinerary.days for item in planned.stops if item.place]
        assert len(used) == len(set(used))
        assert all(before.end <= after.start for planned in itinerary.days for before, after in zip(planned.stops, planned.stops[1:]))
        assert {item.id: (index, item.start, item.duration_minutes) for index, planned in enumerate(itinerary.days) for item in planned.stops if item.id in fixed} == fixed

    assert_sound(result)
    assert result == optimiser.replan(plan, everything, data)
    options = optimiser.suggestions(result, data)
    for item in (item for planned in result.days[:2] for item in planned.stops):
        options += optimiser.alternatives(result, item.id, data)
    for option in options:
        changed = engine.apply(result, option.operation, data)
        assert changed != result
        assert_sound(changed)


def test_largest_plan_is_fast():
    rng = random.Random(1)
    places = [
        place(
            f"p{index:03}",
            rng.choice(["sight", "museum", "food", "nature"]),
            at=(rng.randint(0, 9), rng.randint(0, 9)),
            area=str(index % 9),
            duration_minutes=60,
            openings=daily(540, 1260),
        )
        for index in range(120)
    ]
    data, plan = context(*places), trip(14, pace="full")
    begin = time.process_time()  # of this process alone, so that other work on the computer does not fail the test
    result = optimiser.replan(plan, range(14), data)
    optimiser.suggestions(result, data)
    optimiser.check(result, data)
    assert time.process_time() - begin < 2
