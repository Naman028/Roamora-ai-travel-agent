from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest

from backend.app.core.api_errors import ApiContractException
from backend.app.core.request_controls import generation_request_controller
from backend.app.features.facts.contracts import Fact
from backend.app.features.planner import assistant, service, talks
from backend.app.features.planner.contracts import (
    AssistantInput,
    AssistantReply,
    BudgetSummary,
    Itinerary,
    Place,
    PlanDetail,
    PlanView,
    Point,
    Suggestion,
    SuggestionList,
    SourceRef,
)
from backend.fine_tuning.v2.engine_client import ModelUnavailable
from backend.fine_tuning.v2.topic_model import Recognition

OWNER, PLAN = uuid4(), uuid4()


def detail() -> PlanDetail:
    now, first = datetime.now(UTC), date(2027, 5, 3)
    trip = Itinerary.model_validate(
        {
            "destination": {"name": "Osaka", "country": "JP", "latitude": 34.7, "longitude": 135.5},
            "days": [
                {"date": first + timedelta(days=day), "stops": [{"id": UUID(int=day + 1), "kind": "activity", "title": f"Stop {day}", "start": 600, "duration_minutes": 60}]}
                for day in range(2)
            ],
        }
    )
    values = {"total_cents": None, "planned_cents": 0, "remaining_cents": None, "unknown_costs": 2, "lines": []}
    view = PlanView.model_construct(id=PLAN, title="Trip", version=1, created_at=now, updated_at=now)
    return PlanDetail.model_construct(**dict(view), itinerary=trip, budget=BudgetSummary.model_construct(**values), notices=[], changes=[], versions=[])


class Model:
    def __init__(self, command: str = "question", topics: list[str] | None = None) -> None:
        self.command, self.topics = command, topics or []
        self.seen: list[str] = []

    def read_command(self, plan: str, message: str, allowed: list[str]) -> str:
        self.seen.append(message)
        assert self.command in allowed
        return self.command

    def english_name(self, place: str) -> str:
        return ""

    def recognise(self, message: str) -> Recognition:
        return Recognition(topics=self.topics, language="de" if "bitte" in message else "en", source="model")

    def generate(self, *_: Any) -> Any:
        raise ModelUnavailable("down")

    def find_danger(self, message: str) -> str | None:
        return "medical" if "grey" in message else None


SERVICES = SimpleNamespace(fact_store=None)


@pytest.fixture(autouse=True)
def plan(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    async def load(*_: Any) -> PlanDetail:
        return detail()

    monkeypatch.setattr(service, "plan_detail", load)
    monkeypatch.setattr(service, "country", lambda *_: "JP")
    generation_request_controller.reset()
    talks.forget(OWNER)
    yield
    generation_request_controller.reset()


def ask(message: str, model: Any, services: Any = SERVICES) -> AssistantReply:
    return asyncio.run(assistant.ask(PLAN, AssistantInput(message=message), OWNER, SimpleNamespace(), model, services))  # type: ignore[arg-type]


def test_a_change_is_only_proposed() -> None:
    reply = ask("Mach den zweiten Tag bitte ruhiger", Model("lighter 2"))
    assert reply.kind == "proposal" and reply.operation and reply.operation.model_dump() == {"op": "set_rest", "day": 1, "rest": "half"}
    assert "gespeichert" in reply.message, "answers in the language of the request"
    assert "Nothing is saved" in ask("Make day 2 a rest day", Model("rest 2")).message, "one short word is no proof of Spanish"


def test_a_replacement_needs_a_place_that_fits(monkeypatch: pytest.MonkeyPatch) -> None:
    place = Place(
        id="p1",
        name="Sample museum 1",
        category="museum",
        position=Point(latitude=34.7, longitude=135.5),
        duration_minutes=60,
        source=SourceRef(origin="simulated", name="Sample data", retrieved_at=datetime.now(UTC)),
    )
    found = [Suggestion.model_construct(place=place, recommended=True)]

    async def suggestions(*_: Any) -> SuggestionList:
        return SuggestionList.model_construct(items=found)

    monkeypatch.setattr(service, "suggestions", suggestions)
    reply = ask("Swap the second stop", Model("replace s2"))
    assert reply.operation and reply.operation.model_dump(include={"op", "place_id"}) == {"op": "replace", "place_id": "p1"}
    found.clear()
    assert ask("Swap the second stop", Model("replace s2")).kind == "clarify"


def test_without_the_model_the_plan_still_works() -> None:
    assert ask("Make day 2 calmer", None).kind == "unavailable"
    assert ask("What about hotels?", Model()).kind == "unavailable", "the model service stopped in between"


def test_a_fact_question_uses_the_country_of_the_plan() -> None:
    reply = ask("How much should I tip?", Model(topics=["tipping"]))
    assert reply.kind == "answer" and reply.operation is None and reply.facts == []


@pytest.mark.parametrize(("message", "language"), [("How much should I tip?", "en"), ("Wie viel Trinkgeld gibt man?", "de")])
def test_a_fact_card_repeats_only_the_published_fact(message: str, language: str) -> None:
    published = Fact.model_validate(
        {
            "country": "JP",
            "topic": "tipping",
            "version": 2,
            "value": {"custom": "not_customary"},
            "verified_on": "2030-01-02",
            "expires_on": "2031-01-02",
            "sources": [{"title": "Test", "url": "https://example.org/tips", "authority": "Test authority"}],
        }
    )
    store = SimpleNamespace(find=lambda country, topic: [published] if (country, topic) == ("JP", "tipping") else [], regions=dict)
    reply = ask(message, Model(topics=["tipping"]), SimpleNamespace(fact_store=store))
    [card] = reply.facts
    assert reply.language == language and (card.url, str(card.checked_on)) == ("https://example.org/tips", "2030-01-02")
    assert card.text in reply.message.splitlines(), "the message is complete without the card"


def test_an_emergency_never_waits_for_model_database_or_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_: Any) -> Any:
        raise RuntimeError("database down")

    def full(_: str) -> None:
        raise ApiContractException(status_code=429, code="RATE_LIMITED", message="Too many.", retryable=True)

    monkeypatch.setattr(service, "plan_detail", broken)
    monkeypatch.setattr(service, "country", broken)
    monkeypatch.setattr(generation_request_controller, "acquire", full)
    model = Model()
    reply = ask("My child cannot breathe, we are in Osaka", model)
    assert reply.kind == "emergency" and not model.seen
    assert not any(character.isdigit() for character in reply.message), "no number without a verified source"
    with pytest.raises(ApiContractException):
        ask("Make day 2 calmer", model)


def test_an_emergency_shows_the_published_number() -> None:
    async def resolve(words: str, *, country: str | None = None) -> Any:
        found = {"Osaka": "JP", "Rome": "IT"}.get(words)
        return SimpleNamespace(place=SimpleNamespace(country=found) if found else None, known=9)

    class Store:
        def find(self, country: str, topic: str) -> list[Any]:
            assert (country, topic) == ("JP", "emergency")
            return [SimpleNamespace(region=None, value={"ambulance": ["119"], "police": ["110"]})]

    services = SimpleNamespace(fact_store=Store(), location_service=SimpleNamespace(resolve=resolve))
    reply = ask("My child cannot breathe, we are in Osaka", Model(), services)
    assert "119" in reply.message
    assert "119" in ask("Mein Freund atmet nicht, wir sind in Osaka. Wen rufe ich?", Model(), services).message
    for message in ("I'm from Germany, my wife cannot breathe", "We are in Rome and my wife cannot breathe"):
        unclear = ask(message, Model(), services)
        assert unclear.kind == "emergency" and not any(character.isdigit() for character in unclear.message), "the plan is for Japan"


def test_the_model_finds_what_the_word_lists_miss(monkeypatch: pytest.MonkeyPatch) -> None:
    message = "Her lips are grey and I do not know what to do"
    assert assistant.emergency(message) is None
    reply = ask(message, Model())
    assert reply.kind == "emergency" and "119" not in reply.message

    def broken(*_: Any) -> Any:
        raise ModelUnavailable("down")

    monkeypatch.setattr(Model, "find_danger", broken)
    assert ask("Make day 2 a rest day", Model("rest 2")).kind == "proposal", "a broken check must not stop the assistant"
