"""One plan through many changes, over the real engine, optimiser and sample places. No network.

The first test needs no database. The second sends the same steps through the service and undoes them all; it needs
ROAMORA_TEST_DATABASE_URL, see test_persistence_postgresql.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import date, timedelta
from uuid import uuid4

import pytest

from backend.app.features.planner import engine, optimiser
from backend.app.features.planner.contracts import (
    Add,
    Budget,
    Day,
    Destination,
    Itinerary,
    Notice,
    OperationInput,
    PlanEdit,
    PlanError,
    PlanInput,
    PlanningContext,
    Preferences,
    Replace,
    Replan,
    SetBudget,
    SetLock,
    SetRest,
    Stop,
    Undo,
)
from backend.app.features.planner.data.simulated import sample_places
from backend.app.features.planner.data.travel import estimate
from backend.tests.test_planner_postgresql import admin  # noqa: F401  (a fixture)

START = date(2027, 5, 3)
CITIES = {"Munich": (48.137, 11.575), "Osaka": (34.694, 135.502), "Quito": (-0.18, -78.468), "Suva": (-18.14, 178.44)}
BUDGET = Budget(total_cents=60_000, areas={"food": 25_000})


def destination(name: str) -> Destination:
    latitude, longitude = CITIES[name]
    return Destination(name=name, country="DE", latitude=latitude, longitude=longitude)


def context_of(place: Destination) -> PlanningContext:
    return PlanningContext(places=tuple(sample_places(place)), travel=estimate, notices=(Notice(code="simulated_data", severity="warning", detail="places"),))


def first_open(itinerary: Itinerary, day: int) -> Stop:
    return next(stop for stop in itinerary.days[day].stops if stop.place and not stop.locked and stop.kind == "activity")


def replacement(itinerary: Itinerary, context: PlanningContext) -> PlanEdit:
    # A full day may leave a stop without an alternative at exactly its time.
    return next(options[0].operation for stop in itinerary.days[0].stops if (options := optimiser.alternatives(itinerary, stop.id, context)))


# What the user does, and the days that may change. None: stops of the rest day may move to any day.
Step = tuple[str, Callable[[Itinerary, PlanningContext], PlanEdit], set[int] | None]
STEPS: tuple[Step, ...] = (
    ("add a booking", lambda plan, _: Add(day=1, title="Booked dinner", kind="reservation", start=19 * 60, duration_minutes=90, cost_cents=8000, budget_area="food"), {1}),
    # A booking never moves an open stop out of the plan. It is entered, the clash is shown, and planning the day again solves it.
    ("plan day 2 again", lambda plan, _: Replan(days=[1]), {1}),
    ("lock the booking", lambda plan, _: SetLock(stop_id=next(stop.id for stop in plan.days[1].stops if stop.kind == "reservation"), locked=True), {1}),
    ("lock a sight", lambda plan, _: SetLock(stop_id=first_open(plan, 2).id, locked=True), {2}),
    ("rest on day 2", lambda plan, _: SetRest(day=1, rest="full"), None),
    ("replace a stop", replacement, {0}),
    ("lower the budget", lambda plan, _: SetBudget(budget=Budget(total_cents=15_000)), set()),
    ("plan day 3 again", lambda plan, _: Replan(days=[2]), {2}),
)


def stops_of(itinerary: Itinerary) -> dict[object, tuple[int, Stop]]:
    return {stop.id: (day, stop) for day, item in enumerate(itinerary.days) for stop in item.stops}


def content(stop: Stop) -> Stop:
    return stop.model_copy(update={"travel_before_minutes": None})  # follows from the neighbours


def check_plan(plan: Itinerary, context: PlanningContext, edit: PlanEdit | None = None) -> None:
    Itinerary.model_validate(plan.model_dump())
    notices = optimiser.check(plan, context)
    codes = {notice.code for notice in notices}
    just_booked = isinstance(edit, Add) and edit.kind == "reservation"
    assert "closed" not in codes and (just_booked or not codes & {"overlap", "too_little_travel_time"})
    assert any(notice.code == "simulated_data" for notice in notices)
    known = {place.id: place for place in context.places}
    for day in plan.days:
        for before, after in zip(day.stops, day.stops[1:]):
            assert before.end <= after.start or just_booked and "reservation" in (before.kind, after.kind) and "overlap" in codes
        for stop in day.stops:
            unknown = {notice.code for notice in notices if notice.stop_id == stop.id}
            if stop.place:
                assert stop.place == known[stop.place.id]  # nothing was filled in or lost on the way
                assert stop.place.source.origin == "simulated" and stop.place.name.startswith("Sample ") and stop.place.link is stop.place.picture is None
                assert stop.cost_cents == (None if stop.place.cost_cents is None else stop.place.cost_cents * plan.preferences.travellers)
                assert (stop.place.openings is None) == ("hours_unknown" in unknown)
                assert (stop.cost_cents is None) == ("cost_unknown" in unknown)
    unpriced = sum(stop.cost_cents is None for day in plan.days for stop in day.stops)
    assert sum(line.unknown_costs for line in optimiser.budget_summary(plan).lines) == unpriced


def check_step(before: Itinerary, after: Itinerary, edit: PlanEdit, allowed: set[int] | None) -> None:
    old, new = stops_of(before), stops_of(after)
    for key, (day, stop) in old.items():
        if stop.locked:
            assert new[key][0] == day and content(new[key][1]) == content(stop)
        # A place that is still planned kept its stop ID.
        if stop.place and (same := next((other for _, other in new.values() if other.place and other.place.id == stop.place.id), None)):
            assert same.id == key
    if allowed is not None:
        assert all(before.days[day] == after.days[day] for day in range(len(before.days)) if day not in allowed)
    else:
        # Making room for the moved stops never throws anything of the other days out, except an empty meal.
        assert all(key in new for key, (day, stop) in old.items() if day != edit.day and stop.place)
    if isinstance(edit, Replace):
        assert new[edit.stop_id][1].place.id == edit.place_id
    if isinstance(edit, SetRest):
        assert after.days[edit.day].rest == "full" and not any(stop.kind == "activity" for stop in after.days[edit.day].stops)
    if isinstance(edit, SetBudget):
        assert after.budget == edit.budget
    if isinstance(edit, Replan):
        assert optimiser.budget_summary(after).planned_cents <= max(after.budget.total_cents or 0, optimiser.budget_summary(before).planned_cents)


@pytest.mark.parametrize("pace", ["relaxed", "full"])
@pytest.mark.parametrize("city", CITIES)
def test_every_step_keeps_what_the_user_fixed(city: str, pace: str) -> None:
    context = context_of(destination(city))
    empty = Itinerary(
        destination=destination(city),
        days=[Day(date=START + timedelta(days=index)) for index in range(4)],
        budget=BUDGET,
        preferences=Preferences(travellers=2, pace=pace, interests=["museum"]),
    )
    plan = engine.apply(empty, Replan(days=[0, 1, 2, 3]), context)
    assert all(day.stops for day in plan.days) and optimiser.budget_summary(plan).planned_cents <= 60_000
    check_plan(plan, context)
    for name, make, allowed in STEPS:
        edit = make(plan, context)
        after = engine.apply(plan, edit, context)
        assert engine.apply(plan, edit, context) == after, name
        check_plan(after, context, edit)
        check_step(plan, after, edit, allowed)
        plan = after


class Sample:
    async def destination(self, name: str, country: str | None) -> Destination:
        return destination(name)

    async def context(self, place: Destination, start: date, days: int, preferences: Preferences) -> PlanningContext:
        return context_of(place)


def test_undo_goes_back_step_by_step_to_the_first_plan(admin: object) -> None:  # noqa: F811
    owner, data, context = uuid4(), Sample(), context_of(destination("Osaka"))
    from backend.app.features.planner import service

    saved = asyncio.run(
        service.create_plan(owner, PlanInput(title="Trip", destination="Osaka", start_date=START, days=4, budget=BUDGET, preferences=Preferences(travellers=2)), data)
    )

    def send(operation: object) -> None:
        nonlocal saved
        saved = asyncio.run(service.change_plan(owner, saved.id, OperationInput(operation_id=uuid4(), expected_version=saved.version, operation=operation), data))

    seen = [saved.itinerary]
    for _, make, allowed in STEPS:
        edit = make(saved.itinerary, context)
        send(edit)
        check_plan(saved.itinerary, context, edit)
        check_step(seen[-1], saved.itinerary, edit, allowed)
        seen.append(saved.itinerary)
    for earlier in reversed(seen[:-1]):
        assert saved.can_undo
        send(Undo())
        assert saved.itinerary == earlier
    assert not saved.can_undo and saved.version == 1 + 2 * len(STEPS)
    with pytest.raises(PlanError, match="nothing_to_undo"):
        send(Undo())
