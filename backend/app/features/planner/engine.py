"""Every change a user can make to a plan. Pure: the same plan, edit and context always give the same result."""

from __future__ import annotations

from itertools import count
from uuid import NAMESPACE_URL, UUID, uuid5

from backend.app.features.planner import optimiser
from backend.app.features.planner.contracts import (
    DAY_MINUTES,
    Add,
    Day,
    Edit,
    Itinerary,
    Move,
    Place,
    PlanEdit,
    PlanError,
    PlanningContext,
    Preferences,
    Remove,
    Reorder,
    Replace,
    Replan,
    SetBudget,
    SetHotel,
    SetLock,
    SetPreferences,
    SetRest,
    Stop,
    StopChange,
)

DEFAULT_MINUTES = 60


def apply(itinerary: Itinerary, edit: PlanEdit, context: PlanningContext) -> Itinerary:
    match edit:
        case Add():
            return _add(itinerary, edit, context)
        case Remove():
            day, _ = _open(itinerary, edit.stop_id)
            return optimiser.retime(_without(itinerary, edit.stop_id), [day], context)
        case Replace():
            return _replace(itinerary, edit, context)
        case Move():
            day, stop = _open(itinerary, edit.stop_id)
            _day(itinerary, edit.day)
            if edit.start is not None:
                _ends_today(stop.model_copy(update={"start": edit.start}))
            moved = optimiser.place_stop(_without(itinerary, stop.id), edit.day, stop, context, start=edit.start)
            return optimiser.retime(moved, sorted({day, edit.day}), context)
        case Reorder():
            return _reorder(itinerary, edit, context)
        case Edit():
            return _edit(itinerary, edit, context)
        case SetLock():
            day, stop = _find(itinerary, edit.stop_id)
            return _with_stop(itinerary, day, stop.model_copy(update={"locked": edit.locked}))
        case SetRest():
            return _set_rest(itinerary, edit, context)
        case SetBudget():
            return itinerary.model_copy(update={"budget": edit.budget})
        case SetPreferences():
            return itinerary.model_copy(update={"preferences": edit.preferences})
        case SetHotel():
            return optimiser.from_hotel(itinerary.model_copy(update={"hotel": edit.hotel}), context)
        case Replan():
            for day in edit.days:
                _day(itinerary, day)
            if not context.places and _places_down(context):
                raise PlanError("place_unavailable")  # planning without candidates would only empty the days
            return optimiser.replan(_with_weather(itinerary, edit.days, context), sorted(set(edit.days)), context)
    raise TypeError("unsupported plan edit")


def changes(before: Itinerary, after: Itinerary) -> list[StopChange]:
    old = {stop.id: (day, stop) for day, item in enumerate(before.days) for stop in item.stops}
    new = {stop.id: (day, stop) for day, item in enumerate(after.days) for stop in item.stops}
    found = [StopChange(change="removed", stop_id=key, title=stop.title, from_day=day, from_start=stop.start) for key, (day, stop) in old.items() if key not in new]
    for key, (day, stop) in new.items():
        if key not in old:
            found.append(StopChange(change="added", stop_id=key, title=stop.title, to_day=day, to_start=stop.start))
            continue
        from_day, was = old[key]
        # Travel time follows from the neighbours; it is not a change of this stop.
        same = was.model_copy(update={"travel_before_minutes": stop.travel_before_minutes})
        if from_day == day and same.model_dump() == stop.model_dump():  # without `known`, which is not saved
            continue
        moved = same.model_copy(update={"start": stop.start}).model_dump() == stop.model_dump()
        found.append(StopChange(change="moved" if moved else "changed", stop_id=key, title=stop.title, from_day=from_day, to_day=day, from_start=was.start, to_start=stop.start))
    return found


def _add(itinerary: Itinerary, edit: Add, context: PlanningContext) -> Itinerary:
    _day(itinerary, edit.day)
    place = _candidate(itinerary, edit.place_id, context) if edit.place_id is not None else None
    kind = "meal" if place and place.category == "food" and "kind" not in edit.model_fields_set else edit.kind
    taken = {item.id for day in itinerary.days for item in day.stops}
    # Derived from the content, so that a preview and the saved change give the same plan.
    identifier = next(found for number in count() if (found := uuid5(NAMESPACE_URL, f"roamora:add:{edit.model_dump_json()}:{number}")) not in taken)
    stop = Stop(
        id=identifier,
        kind=kind,
        title=place.name if place else str(edit.title),
        place=place,
        locked=edit.locked,
        start=0,
        duration_minutes=edit.duration_minutes or (place.duration_minutes if place else DEFAULT_MINUTES),
        cost_cents=edit.cost_cents if edit.cost_cents is not None or place is None else _cost(place, itinerary.preferences),
        budget_area="food" if kind == "meal" and "budget_area" not in edit.model_fields_set else edit.budget_area,
    )
    if edit.start is not None:
        stop = stop.model_copy(update={"start": edit.start})
        _ends_today(stop)
    if edit.start is None or not (stop.locked or kind == "reservation"):
        return optimiser.place_stop(itinerary, edit.day, stop, context, start=edit.start)
    # A booking is a fact: places that were only planned for that time make room for it.
    clashing = [
        item for item in itinerary.days[edit.day].stops if item.place and not item.locked and item.kind != "reservation" and item.start < stop.end and stop.start < item.end
    ]
    for item in clashing:
        itinerary = _without(itinerary, item.id)
    result = optimiser.place_stop(itinerary, edit.day, stop, context, start=edit.start)
    # Only this day changes. What no longer fits leaves the plan and is listed in the changes.
    return optimiser.redistribute(result, clashing, [edit.day], context)[0] if clashing else result


def _replace(itinerary: Itinerary, edit: Replace, context: PlanningContext) -> Itinerary:
    day, stop = _open(itinerary, edit.stop_id)
    place = _candidate(itinerary, edit.place_id, context, stop.id)
    update = {"place": place, "title": place.name, "duration_minutes": place.duration_minutes, "cost_cents": _cost(place, itinerary.preferences)}
    kind = "meal" if place.category == "food" else "activity"
    if stop.kind not in ("reservation", kind):
        update |= {"kind": kind, "budget_area": "food" if kind == "meal" else "activities"}
    changed, without = stop.model_copy(update=update), _without(itinerary, stop.id)
    if changed.end <= DAY_MINUTES:
        try:
            return optimiser.place_stop(without, day, changed, context, start=stop.start)
        except PlanError as exc:
            if exc.code != "no_time_left":
                raise
    # The new visit is longer than the old one: any other time of the day will do.
    return optimiser.place_stop(without, day, changed.model_copy(update={"start": 0}), context)


def _reorder(itinerary: Itinerary, edit: Reorder, context: PlanningContext) -> Itinerary:
    stops = _day(itinerary, edit.day).stops
    if sorted(edit.stop_ids) != sorted(stop.id for stop in stops):
        raise PlanError("invalid_order")
    locked = [stop.id for stop in stops if stop.locked]
    if [key for key in edit.stop_ids if key in locked] != locked:
        raise PlanError("stop_locked")
    return optimiser.arrange(itinerary, edit.day, edit.stop_ids, context)


def _edit(itinerary: Itinerary, edit: Edit, context: PlanningContext) -> Itinerary:
    day, stop = _find(itinerary, edit.stop_id)
    # An explicit null clears a note or a cost; a title and the times cannot be empty.
    given = {key: getattr(edit, key) for key in edit.model_fields_set - {"op", "stop_id"}}
    changed = stop.model_copy(update={key: value for key, value in given.items() if value is not None or key in {"note", "cost_cents"}})
    _ends_today(changed)
    result = _with_stop(itinerary, day, changed)
    if (changed.start, changed.duration_minutes) == (stop.start, stop.duration_minutes):
        return result
    return optimiser.retime(result, [day], context)


def _set_rest(itinerary: Itinerary, edit: SetRest, context: PlanningContext) -> Itinerary:
    day = _day(itinerary, edit.day)
    movable = [stop for stop in day.stops if not stop.locked and stop.kind in {"activity", "free"}]
    # Meals nobody booked go too: a free day with two restaurants on it is no free day.
    kept = [stop for stop in day.stops if edit.rest != "full" or stop.locked or stop.kind != "meal"]
    result = _with_day(itinerary, edit.day, day.model_copy(update={"rest": edit.rest, "stops": kept}))
    leaving: list[Stop] = []
    while movable and (edit.rest == "full" or edit.rest == "half" and _too_full(result, edit.day, context)):
        leaving.insert(0, movable.pop())
        result = _without(result, leaving[0].id)
    if not leaving:
        return result
    others = [index for index, item in enumerate(result.days) if index != edit.day and item.rest != "full"]
    if others:
        result, _ = optimiser.redistribute(result, leaving, others, context)
    return optimiser.retime(result, [edit.day], context)


def _too_full(itinerary: Itinerary, day: int, context: PlanningContext) -> bool:
    return any(notice.day == day and notice.code == "too_many_stops" for notice in optimiser.check(itinerary, context))


def _day(itinerary: Itinerary, day: int) -> Day:
    if day >= len(itinerary.days):
        raise PlanError("unknown_day")
    return itinerary.days[day]


def _find(itinerary: Itinerary, stop_id: UUID) -> tuple[int, Stop]:
    for index, day in enumerate(itinerary.days):
        for stop in day.stops:
            if stop.id == stop_id:
                return index, stop
    raise PlanError("unknown_stop")


def _open(itinerary: Itinerary, stop_id: UUID) -> tuple[int, Stop]:
    day, stop = _find(itinerary, stop_id)
    if stop.locked:
        raise PlanError("stop_locked")
    return day, stop


def _places_down(context: PlanningContext) -> bool:
    return any(notice.code == "provider_unavailable" for notice in context.notices)


def _candidate(itinerary: Itinerary, place_id: str, context: PlanningContext, replaced: UUID | None = None) -> Place:
    if any(stop.place and stop.place.id == place_id and stop.id != replaced for day in itinerary.days for stop in day.stops):
        raise PlanError("place_already_planned")
    place = next((item for item in context.places if item.id == place_id), None)
    if place is None:
        raise PlanError("place_unavailable" if not context.places and _places_down(context) else "unknown_place")
    return place


def _cost(place: Place, preferences: Preferences) -> int | None:
    return None if place.cost_cents is None else min(place.cost_cents * preferences.travellers, 100_000_000)


def _ends_today(stop: Stop) -> None:
    if stop.end > DAY_MINUTES:
        raise PlanError("invalid_time")


def _with_day(itinerary: Itinerary, index: int, day: Day) -> Itinerary:
    return itinerary.model_copy(update={"days": [day if number == index else item for number, item in enumerate(itinerary.days)]})


def _with_stop(itinerary: Itinerary, index: int, stop: Stop) -> Itinerary:
    day = itinerary.days[index]
    stops = sorted((stop if item.id == stop.id else item for item in day.stops), key=lambda item: item.start)
    return _with_day(itinerary, index, day.model_copy(update={"stops": stops}))


def _without(itinerary: Itinerary, stop_id: UUID) -> Itinerary:
    return itinerary.model_copy(update={"days": [day.model_copy(update={"stops": [stop for stop in day.stops if stop.id != stop_id]}) for day in itinerary.days]})


def _with_weather(itinerary: Itinerary, days: list[int], context: PlanningContext) -> Itinerary:
    return itinerary.model_copy(
        update={"days": [day.model_copy(update={"weather": context.weather.get(day.date, day.weather)}) if index in days else day for index, day in enumerate(itinerary.days)]}
    )
