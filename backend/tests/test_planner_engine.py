from __future__ import annotations

from datetime import date, timedelta
from uuid import uuid4

import pytest

from backend.app.features.planner import engine
from backend.app.features.planner.contracts import (
    Add, Budget, Day, DayWeather, Destination, Edit, Itinerary, Move, Notice, Place, PlanError, PlanningContext, Point, Preferences, Remove, Reorder,
    Replace, Replan, SetBudget, SetLock, SetPreferences, SetRest, SourceRef, Stop)

START = date(2027, 5, 3)
SOURCE = SourceRef(name="Test", origin="simulated")


def place(number: int, **values: object) -> Place:
    return Place(**{"id": f"p{number}", "name": f"Sample museum {number}", "category": "museum", "position": Point(latitude=48.1 + number / 1000, longitude=11.5),
                    "duration_minutes": 60, "cost_cents": 1000, "source": SOURCE, **values})


def stop(number: int, start: int, **values: object) -> Stop:
    found = place(number)
    return Stop(**{"kind": "activity", "title": found.name, "start": start, "duration_minutes": 60, "place": found, "cost_cents": 2000, **values})


CONTEXT = PlanningContext(places=tuple(place(number) for number in range(1, 13)), travel=lambda a, b, mode: 10,
                          weather={START: DayWeather(date=START, low=8, high=17, rain_chance=20, summary="Cloudy", source=SOURCE)})
NOTHING = PlanningContext(places=(), travel=lambda a, b, mode: None, notices=(Notice(code="provider_unavailable", severity="warning"),))


def plan(*days: list[Stop]) -> Itinerary:
    return Itinerary(destination=Destination(name="Munich", country="DE", latitude=48.1, longitude=11.5), preferences=Preferences(travellers=2),
                     days=[Day(date=START + timedelta(days=index), stops=stops) for index, stops in enumerate(days)])


def ids(itinerary: Itinerary, day: int = 0) -> list[object]:
    return [item.id for item in itinerary.days[day].stops]


def refused(code: str, itinerary: Itinerary, edit: object, context: PlanningContext = CONTEXT) -> None:
    with pytest.raises(PlanError) as error:
        engine.apply(itinerary, edit, context)
    assert error.value.code == code


def test_add_place_costs_for_everybody_and_unknown_stays_unknown() -> None:
    before = plan([stop(1, 600)])
    after = engine.apply(before, Add(day=0, place_id="p2"), CONTEXT)
    added = next(item for item in after.days[0].stops if item.id != before.days[0].stops[0].id)
    assert (added.title, added.cost_cents, added.duration_minutes) == ("Sample museum 2", 2000, 60)
    free = PlanningContext(places=(place(20, cost_cents=None),), travel=CONTEXT.travel)
    assert engine.apply(plan([]), Add(day=0, place_id="p20"), free).days[0].stops[0].cost_cents is None
    assert ids(before) == [before.days[0].stops[0].id], "the plan before is not changed"


def test_add_reservation_keeps_its_time_and_works_without_providers() -> None:
    after = engine.apply(plan([]), Add(day=0, title="Dinner", kind="reservation", start=1170, budget_area="food", locked=True), NOTHING)
    only = after.days[0].stops[0]
    assert (only.start, only.kind, only.locked, only.budget_area) == (1170, "reservation", True, "food")


def test_a_booking_pushes_planned_places_aside() -> None:
    before = plan([stop(1, 1110, duration_minutes=75), stop(2, 600)], [stop(3, 600)])
    after = engine.apply(before, Add(day=0, title="Opera", kind="reservation", start=1140, duration_minutes=60), CONTEXT)
    booked = next(item for item in after.days[0].stops if item.kind == "reservation")
    assert booked.start == 1140
    assert not any(item.id != booked.id and item.start < booked.end and booked.start < item.end for item in after.days[0].stops)
    assert before.days[0].stops[0].id in {item.id for day in after.days for item in day.stops}, "it still fits elsewhere"
    near, fixed = stop(4, 1080), stop(5, 1170, locked=True)
    beside = engine.apply(plan([near, fixed]), Add(day=0, title="Opera", kind="reservation", start=1140), CONTEXT)
    assert {item.id: item.start for item in beside.days[0].stops}.items() >= {near.id: 1080, fixed.id: 1170}.items(), "one only touches it, the other is locked"


def test_add_errors() -> None:
    assert engine.apply(plan([]), Add(day=0, title="Night train", start=1380, duration_minutes=60), CONTEXT).days[0].stops[0].end == 1440
    refused("unknown_day", plan([]), Add(day=3, place_id="p1"))
    refused("unknown_place", plan([]), Add(day=0, place_id="nope"))
    refused("place_unavailable", plan([]), Add(day=0, place_id="p1"), NOTHING)
    refused("invalid_time", plan([]), Add(day=0, title="Late", start=1430, duration_minutes=60))


def test_a_place_can_be_in_the_plan_only_once() -> None:
    first, second = stop(1, 600), stop(2, 600)
    before = plan([first], [second])
    refused("place_already_planned", before, Add(day=1, place_id="p1"))
    refused("place_already_planned", before, Replace(stop_id=first.id, place_id="p2"))
    assert ids(engine.apply(before, Replace(stop_id=first.id, place_id="p1"), CONTEXT)) == [first.id]


def test_remove_replace_and_move_keep_ids() -> None:
    first, second = stop(1, 600), stop(2, 720, note="Bring the tickets")
    before = plan([first, second], [])
    assert ids(engine.apply(before, Remove(stop_id=first.id), NOTHING)) == [second.id]
    replaced = engine.apply(before, Replace(stop_id=second.id, place_id="p5"), CONTEXT).days[0].stops[1]
    assert (replaced.id, replaced.title, replaced.note) == (second.id, "Sample museum 5", "Bring the tickets")
    moved = engine.apply(before, Move(stop_id=first.id, day=1), CONTEXT)
    assert (ids(moved), ids(moved, 1)) == ([second.id], [first.id])
    assert engine.apply(before, Move(stop_id=first.id, day=1, start=900), CONTEXT).days[1].stops[0].start == 900
    refused("unknown_stop", before, Remove(stop_id=uuid4()))
    refused("invalid_time", before, Move(stop_id=first.id, day=1, start=1430))


def test_food_becomes_a_meal_and_a_long_visit_finds_another_time() -> None:
    first, second = stop(1, 600), stop(2, 720, locked=True)
    context = PlanningContext(places=(place(30, category="food"), place(31, duration_minutes=240)), travel=CONTEXT.travel)
    added = engine.apply(plan([]), Add(day=0, place_id="p30"), context).days[0].stops[0]
    eaten = engine.apply(plan([first, second]), Replace(stop_id=first.id, place_id="p30"), context).days[0].stops[0]
    assert {(item.kind, item.budget_area) for item in (added, eaten)} == {("meal", "food")}
    longer = engine.apply(plan([first, second]), Replace(stop_id=first.id, place_id="p31"), context).days[0].stops
    assert [item.id for item in longer] == [second.id, first.id] and longer[1].start >= second.end


def test_adding_twice_gives_two_stops_and_the_same_input_the_same_result() -> None:
    edit = Add(day=0, title="Coffee")
    once = engine.apply(plan([]), edit, CONTEXT)
    assert once == engine.apply(plan([]), edit, CONTEXT)
    assert len(set(ids(engine.apply(once, edit, CONTEXT)))) == 2


def test_locked_stop_only_takes_edit_and_lock() -> None:
    locked, other = stop(1, 600, locked=True), stop(2, 720, locked=True)
    before = plan([locked, other], [])
    for edit in (Remove(stop_id=locked.id), Replace(stop_id=locked.id, place_id="p5"), Move(stop_id=locked.id, day=1), Reorder(day=0, stop_ids=[other.id, locked.id])):
        refused("stop_locked", before, edit)
    assert engine.apply(before, Edit(stop_id=locked.id, start=615), CONTEXT).days[0].stops[0].start == 615
    assert not engine.apply(before, SetLock(stop_id=locked.id, locked=False), NOTHING).days[0].stops[0].locked


def test_reorder_needs_every_stop_once() -> None:
    stops = [stop(1, 600), stop(2, 720), stop(3, 840)]
    before = plan(stops)
    wanted = [stops[2].id, stops[0].id, stops[1].id]
    assert ids(engine.apply(before, Reorder(day=0, stop_ids=wanted), CONTEXT)) == wanted
    refused("invalid_order", before, Reorder(day=0, stop_ids=wanted[:2]))
    refused("invalid_order", before, Reorder(day=0, stop_ids=[wanted[0], *wanted[:2]]))


def test_edit_changes_only_what_is_given_and_null_clears() -> None:
    first, second = stop(1, 600, note="Old"), stop(2, 720)
    before = plan([first, second])
    noted = engine.apply(before, Edit(stop_id=second.id, note="New"), NOTHING)
    assert noted.days[0].stops[1] == second.model_copy(update={"note": "New"})
    cleared = engine.apply(before, Edit(stop_id=first.id, note=None, title=None, cost_cents=None), NOTHING).days[0].stops[0]
    assert (cleared.note, cleared.title, cleared.cost_cents) == (None, first.title, None)
    assert ids(engine.apply(before, Edit(stop_id=first.id, start=900), CONTEXT)) == [second.id, first.id]
    refused("invalid_time", before, Edit(stop_id=first.id, start=1430))


def test_full_rest_keeps_fixed_stops_and_meals_and_spreads_the_rest() -> None:
    stay = [stop(1, 540, locked=True), stop(3, 750, kind="meal"), stop(4, 1140, kind="reservation")]
    away = stop(2, 660)
    before = plan([stay[0], away, *stay[1:]], [])
    after = engine.apply(before, SetRest(day=0, rest="full"), CONTEXT)
    assert after.days[0].rest == "full" and ids(after) == [item.id for item in stay]
    assert ids(after, 1) == [away.id]
    alone = engine.apply(plan([away]), SetRest(day=0, rest="full"), CONTEXT)
    assert [(item.change, item.stop_id) for item in engine.changes(plan([away]), alone)] == [("removed", away.id)]


def test_half_rest_moves_only_what_is_too_much() -> None:
    light = plan([stop(1, 600)], [])
    assert engine.apply(light, SetRest(day=0, rest="half"), CONTEXT).days[0].stops == light.days[0].stops
    busy = plan([stop(number, 540 + 90 * number) for number in range(1, 6)], [], [])
    after = engine.apply(busy, SetRest(day=0, rest="half"), CONTEXT)
    assert 0 < len(ids(after)) < 5 and ids(after) == ids(busy)[:len(ids(after))]
    assert set(ids(after) + ids(after, 1) + ids(after, 2)) == set(ids(busy))


def test_settings_change_nothing_else() -> None:
    before = plan([stop(1, 600)])
    assert engine.apply(before, SetBudget(budget=Budget(total_cents=5000)), NOTHING).days == before.days
    assert engine.apply(before, SetPreferences(preferences=Preferences(pace="full")), NOTHING).days == before.days


def test_replan_writes_weather_and_leaves_locked_stops_and_other_days() -> None:
    locked, other = stop(1, 600, locked=True), stop(2, 600)
    before = plan([locked], [other])
    after = engine.apply(before, Replan(days=[0, 0]), CONTEXT)
    assert after.days[0].weather == CONTEXT.weather[START]
    assert locked in [item.model_copy(update={"travel_before_minutes": None}) for item in after.days[0].stops] and len(ids(after)) > 1
    assert after.days[1] == before.days[1]
    refused("place_unavailable", before, Replan(days=[0]), NOTHING)
    refused("unknown_day", before, Replan(days=[2]))


def test_changes_name_every_kind_once() -> None:
    gone, moved, edited, same = stop(1, 540), stop(2, 660), stop(3, 780), stop(4, 900)
    new = stop(5, 600)
    before = plan([gone, moved, edited, same], [])
    after = plan([edited.model_copy(update={"title": "Other"}), same.model_copy(update={"travel_before_minutes": 25})], [moved, new.model_copy(update={"start": 900})])
    found = {item.stop_id: item for item in engine.changes(before, after)}
    assert {key: item.change for key, item in found.items()} == {gone.id: "removed", moved.id: "moved", edited.id: "changed", new.id: "added"}
    assert (found[moved.id].from_day, found[moved.id].to_day) == (0, 1)
    assert engine.changes(before, before) == []
