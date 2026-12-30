from __future__ import annotations

from datetime import date, timedelta
from uuid import UUID

import pytest

from backend.app.features.planner.contracts import Itinerary
from backend.fine_tuning.v2.plan_model import APP, CITY, NOTHING, SHOW, CopyGrammar, OptionGrammar, amounts, listing, options, to_operation


def plan() -> Itinerary:
    first = date(2027, 5, 1)
    return Itinerary.model_validate(
        {
            "destination": {"name": "Lisbon", "country": "PT", "latitude": 38.7, "longitude": -9.1},
            "budget": {"total_cents": 60000, "areas": {"food": 40000}},
            "days": [
                {"date": first + timedelta(days=day), "stops": [{"id": UUID(int=day + 1), "kind": "activity", "title": f"Stop\n{day}", "start": 600, "duration_minutes": 60}]}
                for day in range(3)
            ],
        }
    )


def test_every_command_the_model_may_write_becomes_a_valid_operation() -> None:
    trip = plan()
    allowed = options(trip, "only 450 euros, not 1.200")
    for command in allowed:
        operation = to_operation(command, trip, lambda _: "place")
        assert (operation is None) == (command in (NOTHING, APP, CITY, SHOW)), command
    assert "budget 450" in allowed and "budget 1200" in allowed
    assert "remove s4" not in allowed and "rest 4" not in allowed and "move s1 1" not in allowed


def test_the_model_cannot_write_anything_else() -> None:
    grammar = OptionGrammar(options(plan(), "hello"))
    assert grammar.check("move s1 2\n") == "complete" and grammar.check("move s1") == "partial"
    assert {grammar.check(text) for text in ("budget 5", "remove s9\n", "hello", "undo undo")} == {"invalid"}


def test_details_of_the_operations() -> None:
    trip = plan()
    calmer = to_operation("lighter 2", trip, lambda _: None)
    assert calmer and calmer.model_dump() == {"op": "set_rest", "day": 1, "rest": "half"}
    smaller = to_operation("budget 200", trip, lambda _: None)
    assert smaller and smaller.model_dump()["budget"] == {"total_cents": 20000, "areas": {"food": 20000}}
    assert to_operation("replace s2", trip, lambda _: None) is None, "no fitting place: nothing is proposed"
    assert listing(trip).splitlines()[1] == "day 2: s2 Stop 1 (morning activity)"


@pytest.mark.parametrize(("message", "found"), [("1.200 €", [1200]), ("1,200 or 900", [1200, 900]), ("day 2", []), ("450", [450])])
def test_amounts(message: str, found: list[int]) -> None:
    assert amounts(message) == found


def test_a_city_is_copied_as_a_whole_word() -> None:
    grammar = CopyGrammar("I want to travel to Italy. เที่ยวเชียงใหม่ 3 วัน")
    assert grammar.check("rav") == "invalid" and grammar.check("Ital\n") == "invalid" and grammar.check("Ital") == "partial"
    assert grammar.check("Italy\n") == "complete" and grammar.check("เชียงใหม่\n") == "complete"


def test_a_time_of_day_leaves_only_the_stops_of_that_time() -> None:
    trip = plan()
    allowed = [item for item in options(trip, "Replace the evening stop") if item.startswith("replace")]
    everything = [item for item in options(trip, "Replace a stop") if item.startswith("replace")]
    evening = [stop for day in trip.days for stop in day.stops if stop.start is not None and stop.start >= 18 * 60]
    assert len(allowed) == len(evening) + sum(stop.start is None for day in trip.days for stop in day.stops) < len(everything)
