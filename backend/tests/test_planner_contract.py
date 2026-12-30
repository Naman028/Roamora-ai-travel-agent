"""The example the frontend tests use must be something this backend could really send."""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.app.features.planner.contracts import Add, Budget, Itinerary, PlanDetail
from backend.tests.test_planner_engine import plan, stop

FIXTURE = Path(__file__).resolve().parents[2] / "frontend/__tests__/fixtures/plan-detail.json"


def test_the_frontend_example_matches_the_contract() -> None:
    example = json.loads(FIXTURE.read_text(encoding="utf-8"))
    detail = PlanDetail.model_validate(example)
    assert detail.model_dump(mode="json").keys() == example.keys()
    simulated = any(stop.place and stop.place.source.origin == "simulated" for day in detail.itinerary.days for stop in day.stops)
    assert simulated <= any(notice.code == "simulated_data" for notice in detail.notices)


def test_impossible_plans_are_refused() -> None:
    twice, days = stop(1, 600), plan([], []).model_dump()
    days["days"][1]["date"] += timedelta(days=1)
    for reason, build in {
            "a reservation needs a time": lambda: Add(day=0, title="Opera", kind="reservation"),
            "the areas add up to more than the total": lambda: Budget(total_cents=1000, areas={"stay": 600, "food": 401}),
            "days must follow each other": lambda: Itinerary.model_validate(days),
            "a stop may appear only once": lambda: plan([twice], [twice])}.items():
        with pytest.raises(ValidationError, match=reason):
            build()
