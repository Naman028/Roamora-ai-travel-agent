"""The chat with an invented model and invented places, so every right answer is known."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from backend.app.core.request_controls import generation_request_controller
from backend.app.features.chat import turn
from backend.app.features.chat.turn import ChatState, Reply, Step, take_turn
from backend.app.features.chat.wording import bare_number, only_a_length, stated_budget, trip_days
from backend.app.features.planner import talks
from backend.app.features.planner.contracts import PlanError
from backend.app.features.safety.second_look import model_client
from backend.app.main import app
from backend.app.models.chat_models import WeatherInfo
from backend.fine_tuning.v2.engine_client import ModelUnavailable
from backend.fine_tuning.v2.topic_model import Recognition
from backend.tests.test_planner_optimiser import context, place
from backend.app.services.location_service import Resolution
from backend.fine_tuning.v2.plan_model import options
from backend.tests.test_v2_live import Services, hotel, plan, somewhere

COLD = WeatherInfo(location="Oslo", temperature=-1, description="mist", humidity=50, wind_speed=2)
SOON = datetime.now(UTC).date() + timedelta(days=2)
STAY = {"check_in": SOON.isoformat(), "check_out": (SOON + timedelta(days=1)).isoformat()}
PLACES = context(
    *(place(f"Sight {number}", at=(number % 5 / 10, number // 5 / 10), known=number, openings=None) for number in range(20)),
    *(place(f"Cafe {number}", "food", at=(number % 3 / 10, 0.2), duration_minutes=60) for number in range(8)),
)


class Data:
    def __init__(self, found: Any = PLACES) -> None:
        self.found = found

    async def context(self, *_: Any) -> Any:
        if isinstance(self.found, Exception):
            raise self.found
        return self.found


class Model:
    """Reads the city after "in" or "to"; ``commands`` are what it picks for changes."""

    def __init__(self, commands: list[str] | None = None, *, labels: list[str] | None = None, visits: list[str] | None = None, language: str = "en", **fields: Any) -> None:
        self.commands, self.fields, self.calls = commands or [], fields, 0
        self.labels, self.visits, self.language = labels or [], visits or [], language

    def cities(self, message: str) -> list[str]:
        return self.visits

    def avoids(self, topic: str, message: str) -> bool:
        return "dislike" in message

    def asks_detail(self, message: str) -> bool:
        return "free" in message

    def english_name(self, place: str) -> str:
        return ""

    def recognise(self, message: str) -> Recognition:
        self.calls += 1
        return Recognition(topics=[], others=self.labels, language="hi" if message == "Undo" else self.language, source="model")

    def generate(self, task: Any, payload: str, grammar: Any) -> tuple[str, Any]:
        words = json.loads(payload)["user_message"].replace(",", "").split()
        city = next((words[index + 1] for index, word in enumerate(words[:-1]) if word in ("in", "to")), None)
        wanted = {"extracted_constraints": {"destination": city} if city else {}} | self.fields
        if "extracted_constraints" in self.fields:
            wanted["extracted_constraints"] = {"destination": city, **self.fields["extracted_constraints"]}
        return json.dumps(plan("places", intent="plan_itinerary", place_search={"category": "attraction"}) | wanted), "complete"

    def read_command(self, listing: str, message: str, allowed: list[str]) -> str:
        command = self.commands.pop(0) if self.commands else "question"
        assert command in allowed
        return command

    def find_danger(self, message: str) -> str | None:
        return "medical" if "grey" in message else None


def say(message: str, state: ChatState | None = None, model: Model | None = None, data: Any = None, services: Any = None) -> list[Any]:
    async def collect() -> list[Any]:
        return [part async for part in take_turn(message, state or ChatState(), model or Model(), services or Services(), data or Data())]

    return asyncio.run(collect())


def days(reply: Reply) -> dict[int, list[str]]:
    found: dict[int, list[str]] = {}
    for item in reply.payload.itinerary:
        found.setdefault(item.day, []).append(item.activity)
    return found


def test_a_trip_arrives_in_checked_parts() -> None:
    parts = say("Plan 3 days in Lisbon")
    assert [part.name if isinstance(part, Step) else part.last for part in parts] == ["reading", False, "places", True]
    early, done = parts[1], parts[3]
    assert early.payload.trip_summary.destination == "Lisbon" and not early.payload.itinerary and early.message == "", "no success before there is a plan"
    assert sorted(days(done)) == [1, 2, 3] and all(len(stops) >= 3 for stops in days(done).values())
    assert all(item.location for item in done.payload.itinerary) and len(done.payload.map_data.markers) == len(done.payload.itinerary)
    assert done.payload.itinerary_source == "day_planner"
    assert done.payload.weather is None and "No dates given" in " ".join(done.payload.api_grounding.warnings), "a plan without dates claims nothing about a day"


def test_changes_undo_and_a_new_length_keep_the_trip() -> None:
    first = say("Plan 2 days in Lisbon")[-1]
    rest = say("Make day 2 a rest day", first.state, Model(["rest 2"]))[-1]
    assert days(rest)[1] == days(first)[1] and len(days(rest).get(2, [])) < len(days(first)[2])
    gone = set(days(first)[2]) - set(days(rest).get(2, []))
    assert "Removed" in rest.message and all(name in rest.message for name in gone), "the text names what really changed"
    undone = say("Undo", rest.state, Model(["undo"]))[-1]
    assert days(undone) == days(first) and undone.payload.language == "en", "a wrong language label does not switch the chat"
    longer = say("Make it 4 days", undone.state, Model(intent="modify_itinerary", edit={"operation": "add", "days": [4]}))[-1]
    assert sorted(days(longer)) == [1, 2, 3, 4] and longer.payload.trip_summary.destination == "Lisbon"


def test_nothing_to_undo_is_no_success() -> None:
    first = say("Plan 2 days in Lisbon")[-1]
    reply = say("Undo", first.state, Model(["undo"]))[-1]
    assert "changes nothing" in reply.message and days(reply) == days(first)


def test_a_replaced_place_is_named() -> None:
    first = say("Plan 1 day in Lisbon")[-1]
    reply = say("Swap the first stop", first.state, Model(["replace s1"]))[-1]
    old, new = set(days(first)[1]) - set(days(reply)[1]), set(days(reply)[1]) - set(days(first)[1])
    assert len(old) == len(new) == 1 and f"Removed: {old.pop()}" in reply.message and f"Added: {new.pop()}" in reply.message


def test_missing_days_and_city_are_asked_and_the_request_is_not_lost() -> None:
    asked = say("Plan a trip to Lisbon with museums")[-1]
    assert asked.payload.intent == "clarification" and "How many days" in asked.message and not asked.payload.itinerary
    model = Model()
    assert sorted(days(say("two", asked.state, model)[-1])) == [1, 2] and model.calls == 1
    city = say("Plan a 3 day trip for me")[-1]
    assert not city.payload.itinerary and city.state.draft
    assert say("to Lisbon", city.state)[-1].payload.trip_summary.duration_days == 3
    assert "1 to 14" in say("Plan 40 days in Lisbon")[-1].message


@pytest.mark.parametrize("found", [PlanError("PLACE_UNAVAILABLE"), TimeoutError(), context()], ids=["failed", "slow", "empty"])
def test_without_places_there_is_no_plan(found: Any) -> None:
    reply = say("Plan 2 days in Lisbon", data=Data(found))[-1]
    assert reply.last and not reply.payload.itinerary and "can't reach the place search" in reply.message and reply.state.trip is None


def test_a_failed_change_leaves_the_plan_alone() -> None:
    first = say("Plan 2 days in Lisbon")[-1]
    reply = say("Make day 2 a rest day", first.state, Model(["rest 2"]), Data(TimeoutError()))[-1]
    assert reply.state.trip == first.state.trip and "Done" not in reply.message


def test_hotels_come_after_the_plan_and_only_from_the_provider() -> None:
    model = Model(requested_resources=["places", "hotels"], extracted_constraints=STAY)
    parts = say("Plan 2 days in Lisbon with a hotel", model=model, services=Services(hotels=[hotel("Middle Manor", 200, 8.0)]))
    assert [part.name if isinstance(part, Step) else len(part.payload.hotels.data) for part in parts] == ["reading", 0, "places", 0, "lookup", 1]
    missing = say("Plan 2 days in Lisbon with a hotel", model=model, services=Services(hotels=None))[-1]
    assert missing.last and missing.payload.itinerary and not missing.payload.hotels.data


def test_known_places_come_from_the_map_with_the_best_known_first() -> None:
    model = Model(intent="resource_lookup")
    reply = say("What can I see in Lisbon", model=model)[-1]
    assert reply.payload.intent == "places_search" and [marker.label for marker in reply.payload.map_data.markers][:2] == ["Sight 19", "Sight 18"]


def test_an_emergency_is_answered_before_and_despite_the_model() -> None:
    class Down(Model):
        def find_danger(self, message: str) -> str | None:
            raise ModelUnavailable("down")

        recognise = generate = read_command = find_danger  # type: ignore[assignment]

    assert [type(part) for part in say("Help, my friend is not breathing", model=Down())] == [Reply]
    noticed = say("Her lips are grey", say("Plan 2 days in Lisbon")[-1].state)
    assert len(noticed) == 2 and not noticed[-1].payload.itinerary and noticed[-1].state.trip


@pytest.mark.parametrize(
    ("text", "length"),
    [
        ("Plan 3 days in Rome", 3),
        ("drei Tage Rom", 3),
        ("un week-end à Lyon", 2),
        ("due settimane in Italia", 14),
        ("a week in Oslo", 7),
        ("3 noches en Madrid", 4),
        ("3 दिन की जयपुर यात्रा", 3),
        ("เที่ยวเกียวโต 5 วัน", 5),
        ("What about day 2?", None),
        ("Rome in May", None),
        ("1.5 days", None),
    ],
)
def test_the_length_of_a_trip_is_read_in_every_language(text: str, length: int | None) -> None:
    assert trip_days(text) == length


def test_days_are_no_travellers() -> None:
    assert only_a_length("4 Tage in Wien", 4) and only_a_length("three days in Rome", 3)
    assert not only_a_length("3 days for three people", 3) and not only_a_length("3 days for 2", 2) and not only_a_length("2 people", 2)
    reply = say("Plan 4 days in Lisbon", model=Model(extracted_constraints={"travellers": 4, "budget_amount": 0, "budget_currency": "USD"}))[-1]
    assert reply.payload.trip_summary.travelers is None or reply.payload.trip_summary.travelers == 1
    assert reply.payload.trip_summary.budget is None, "nobody said a budget of nothing"


def test_an_ignored_budget_and_empty_days_are_named() -> None:
    reply = say("Plan 2 days in Lisbon", model=Model(extracted_constraints={"budget_amount": 900, "budget_currency": "USD"}))[-1]
    assert "USD" in reply.payload.api_grounding.warnings[0] and reply.state.trip.budget.total_cents is None
    trip = reply.state.trip
    bare = trip.model_copy(update={"days": [trip.days[0], trip.days[1].model_copy(update={"stops": []})]})
    context = turn.PlanningContext(places=(), travel=lambda *_: None)
    assert "day 2" in turn._trip_payload(bare, False, context, "en")["api_grounding"].warnings[0]
    rest = bare.model_copy(update={"days": [trip.days[0], bare.days[1].model_copy(update={"rest": "full"})]})
    assert not any("day 2" in text for text in turn._trip_payload(rest, False, context, "en")["api_grounding"].warnings)


@pytest.mark.parametrize(("message", "kept"), [("Hotels in Lisbon for 2 nights", False), ("A hotel in Lisbon tonight", True)])
def test_a_stay_from_today_must_have_been_said(message: str, kept: bool) -> None:
    today = datetime.now(UTC).date()
    stay = {"check_in": today.isoformat(), "check_out": (today + timedelta(days=1)).isoformat()}
    model = Model(intent="resource_lookup", requested_resources=["hotels"], place_search=None, extracted_constraints=stay)
    reply = say(message, model=model, services=Services(hotels=[hotel("Middle Manor", 200, 8.0)]))[-1]
    assert bool(reply.payload.hotels.data) is kept and (kept or reply.payload.intent == "clarification")


def test_more_museums_changes_the_wish_and_not_only_the_day() -> None:
    first = say("Plan 2 days in Lisbon")[-1]
    reply = say("Mehr Museen am ersten Tag", first.state, Model(["replan 1"]))[-1]
    assert reply.state.trip.preferences.interests == ["museum"]


# --- what one request must not do to another ---


def shown(reply: Reply) -> tuple[Any, ...]:
    summary = reply.payload.trip_summary
    return summary.destination, summary.duration_days, summary.budget, summary.currency


@pytest.mark.parametrize("before", [False, True])
@pytest.mark.parametrize("answer", ["1", "2"])
def test_the_budget_survives_the_question_for_the_days(before: bool, answer: str) -> None:
    state = say("Plan 5 days in Lisbon for €1,340")[-1].state if before else None
    asked = say("Plan a trip to Vienna for €1,200.", state)[-1]
    done = say(answer, asked.state)[-1]
    assert shown(done) == ("Vienna", int(answer), 1200, "EUR") and done.state.trip.budget.total_cents == 120_000


def test_a_new_trip_takes_neither_budget_nor_language_of_the_last_one() -> None:
    first = say("Planifica un viaje de tres días to Seville con un presupuesto de 700 euros", model=Model(language="es"))[-1]
    assert first.payload.language == "es" and shown(first) == ("Seville", 3, 700, "EUR")
    second = say("Prépare un voyage de trois jours to Lisbon avec un budget de 500 euros.", first.state, Model(language="fr"))[-1]
    assert second.payload.language == "fr" and shown(second) == ("Lisbon", 3, 500, "EUR")
    # The model repeats the old amount; nobody said it for this trip.
    third = say("Plan 2 days in Porto", second.state, Model(extracted_constraints={"budget_amount": 500, "budget_currency": "EUR"}))[-1]
    assert shown(third) == ("Porto", 2, None, None) and third.state.trip.budget.total_cents is None


def test_rupees_stay_rupees_and_are_not_counted_as_euros() -> None:
    first = say("Plan 3 days in Porto for €400")[-1]
    reply = say("Plan 3 days in Jaipur for 20,000 rupees", first.state)[-1]
    assert shown(reply) == ("Jaipur", 3, 20000, "INR") and reply.state.trip.budget.total_cents is None
    assert "INR" in reply.payload.api_grounding.warnings[0]
    kept = say("We have 700 dollars", reply.state, Model(["budget 700"]))[-1]
    assert kept.state.trip == reply.state.trip and "USD" in kept.message
    assert shown(say("Make day 2 calmer", kept.state, Model(["lighter 2"]))[-1])[2:] == (700, "USD")


@pytest.mark.parametrize(
    ("text", "money"),
    [
        ("€1,200", (1200, "EUR")),
        ("1.200 Euro", (1200, "EUR")),
        ("1 200,50 €", (1200, "EUR")),
        ("$700", (700, "USD")),
        ("बजट 20,000 रुपये", (20000, "INR")),
        ("งบ 10,000 บาท", (10000, "THB")),
        ("£50 or £80", None),
        ("€100 per day", None),
        ("3 days", None),
    ],
)
def test_an_amount_is_read_with_its_currency(text: str, money: Any) -> None:
    assert stated_budget(text) == money


def test_an_open_request_waits_while_something_else_is_asked() -> None:
    services = Services(places={"Italy": Resolution(status="country", country="IT")}, now=COLD)
    asked = say("Plan a 14-day trip across Italy with €2,000", services=services)[-1]
    assert "one city at a time" in asked.message and "Italy" in asked.message
    again = say("Across all of Italy", asked.state, services=services)[-1]
    assert "still need one city" in again.message
    weather = say("What is the weather in Stuttgart?", again.state, Model(**plan("weather") | {"weather_scope": "current"}, place_search=None), services=services)[-1]
    assert weather.payload.intent == "weather_query" and "Italy is still open" in weather.message
    resumed = say("continue the trip", weather.state)[-1]
    done = say("Rome", resumed.state, services=Services(places={"Rome": Resolution(status="resolved", place=somewhere("Rome", "IT"), known=50)}))[-1]
    assert shown(done) == ("Rome", 14, 2000, "EUR")


def test_several_cities_are_not_dropped_silently() -> None:
    model = Model(visits=["Rome", "Florence", "Venice"], labels=["trip_plan"])
    asked = say("Plan 7 days in Rome, Florence and Venice", model=model)[-1]
    assert not asked.payload.itinerary and "one city at a time" in asked.message and "Florence" in asked.message
    assert shown(say("Florence, 3 days", asked.state)[-1])[:2] == ("Florence", 3)
    assert "How many days" in say("Florence", asked.state)[-1].message, "seven days were meant for all three"


def test_another_city_instead_is_offered_with_what_is_kept() -> None:
    first = say("Plan 5 days in Barcelona for €600")[-1]
    offer = say("Change to Lisbon", first.state, Model(["city"]))[-1]
    assert offer.state.trip == first.state.trip and all(word in offer.message for word in ("Lisbon", "Barcelona", "5 days", "600"))
    assert shown(say("yes", offer.state)[-1]) == ("Lisbon", 5, 600, "EUR")
    assert shown(say("3 days", offer.state)[-1]) == ("Lisbon", 3, 600, "EUR")
    refused = say("no", offer.state)[-1]
    assert refused.state.trip == first.state.trip and refused.state.draft is None


def test_a_word_about_the_app_changes_nothing() -> None:
    first = say("Plan 2 days in Lisbon")[-1]
    reply = say("Switch between itinerary day tabs.", first.state, Model(["app"]))[-1]
    assert reply.state.trip == first.state.trip and "nothing was changed" in reply.message
    asked = say("Do I need an umbrella?", first.state, Model(["app"], labels=["weather"], intent="resource_lookup"))[-1]
    assert "nothing was changed" not in asked.message, "a clear question is not about the app"
    allowed = options(first.state.trip, "Press the plan again button")
    assert not any(command.startswith(("replan", "rest", "lighter")) for command in allowed), "no day was named"
    assert "replan 2" in options(first.state.trip, "Plan day 2 again")


def test_the_trip_on_screen_is_meant_after_a_question_about_another_city() -> None:
    first = say("Plan 3 days in Barcelona for €600")[-1]
    cheaper = say("We only have 500 euros", first.state, Model(["budget 500"]))[-1]
    weather = say("Weather in Oslo", cheaper.state, Model(**plan("weather") | {"weather_scope": "current"}, place_search=None), services=Services(now=COLD))[-1]
    longer = say("Make it 5 days instead", weather.state, Model(intent="modify_itinerary", edit={"operation": "add", "days": [5]}))[-1]
    assert shown(longer) == ("Barcelona", 5, 500, "EUR")


def test_a_follow_up_to_a_question_is_no_wish_for_another_trip() -> None:
    first = say("Plan 3 days in Barcelona")[-1]
    forecast = Model(**plan("weather"), place_search=None)  # no dates: the next days are meant
    forecast.recognise = lambda text: Recognition(topics=[], place="Oslo", language="en", source="model")  # type: ignore[method-assign]
    weather = say("How will the weather be in Oslo?", first.state, forecast, services=Services(now=COLD))[-1]
    assert weather.payload.intent == "weather_query" and weather.state.aside
    paris = Model(["city"], **plan("weather") | {"weather_scope": "current"}, place_search=None)
    assert "Should I plan" not in say("And in Paris?", weather.state, paris, services=Services(now=COLD))[-1].message


def test_what_someone_dislikes_is_kept_off_the_plan() -> None:
    first = say("Plan 2 days in Lisbon. I dislike museums.")[-1]
    assert first.state.trip.preferences.avoid == ["museum"] and first.state.trip.preferences.interests == []
    later = say("I dislike shopping", first.state, Model(["question"]))[-1]
    assert later.state.trip.preferences.avoid == ["museum", "shopping"]


def test_a_question_about_one_sight_is_no_list_of_sights() -> None:
    first = say("Plan 2 days in Lisbon")[-1]
    for message, labels in (("Is the tower in Lisbon free tomorrow?", ["sights_food"]), ("Is the tower open now?", ["opening_hours"])):
        reply = say(message, first.state, Model(["remove s1"] if "open" in message else None, labels=labels, intent="resource_lookup"))[-1]
        assert "can't check current opening times" in reply.message and reply.state.trip == first.state.trip
    calmer = say("Make day 2 calmer", first.state, Model(["lighter 2"], labels=["price"]))[-1]
    assert calmer.state.trip != first.state.trip, "a wrong label does not stop a clear change"


def test_a_sight_named_like_a_village_abroad_means_the_city_of_the_trip() -> None:
    first = say("Plan 3 days in Rome", services=Services(places={"Rome": Resolution(status="resolved", place=somewhere("Rome", "IT"), known=50)}))[-1]
    sight = Model(**plan("weather") | {"weather_scope": "current"}, place_search=None)
    for name, known, city in (("Colosseum", 0, "Rome"), ("Oslo", 50, "Oslo")):
        found = {name: Resolution(status="resolved", place=somewhere(name, "AU"), known=known)}
        reply = say(f"How is the weather in {name} now?", first.state, sight, services=Services(now=COLD, places=found))[-1]
        assert reply.state.talk.place.name == city


def test_the_plan_can_be_shown_again_without_a_change() -> None:
    first = say("Plan 3 days in Barcelona")[-1]
    shown = say("Show me the final itinerary and budget breakdown", first.state, Model(["show"], labels=["trip_plan"]))[-1]
    assert shown.state.trip == first.state.trip and shown.payload.intent == "itinerary_generation" and shown.payload.itinerary


def test_a_day_without_rest_cannot_end_its_rest_and_a_meal_is_no_activity() -> None:
    trip = say("Plan 3 days in Barcelona")[-1].state.trip
    allowed = options(trip, "Make the second day a rest day")
    assert "rest 2" in allowed and "norest 2" not in allowed and not any(item.startswith("unlock") for item in allowed)
    resting = trip.model_copy(update={"days": [trip.days[0], trip.days[1].model_copy(update={"rest": "full"}), trip.days[2]]})
    assert "norest 2" in options(resting, "day 2 is no rest day any more")
    stops = [stop for day in trip.days for stop in day.stops]
    meals = {f"replace s{number}" for number, stop in enumerate(stops, 1) if stop.place and stop.place.category == "food"}
    assert meals and not meals & set(options(trip, "Replace the afternoon activity on day two")) and meals <= set(options(trip, "Replace the cafe on day two"))


def test_which_stop_costs_most_is_not_guessed() -> None:
    first = say("Plan 3 days in Barcelona")[-1]
    reply = say("Replace the most expensive activity with a free alternative", first.state, Model(["replace s2"]))[-1]
    assert reply.state.trip == first.state.trip and "won't guess" in reply.message


def test_a_new_budget_goes_into_the_request_that_is_waiting() -> None:
    waiting = say("Plan a trip to Barcelona for 800 euros")[-1]
    assert waiting.state.draft and "How many days" in waiting.message
    asked = say("How will the weather be in Oslo?", waiting.state, Model(**plan("weather") | {"weather_scope": "current"}, place_search=None), services=Services(now=COLD))[-1]
    more = say("Increase my budget: 1000 euros", asked.state, Model(labels=["trip_plan"]))[-1]
    assert "How many days" in more.message and more.payload.trip_summary.budget == 1000 and more.payload.trip_summary.destination == "Barcelona"


def test_advice_that_is_the_same_everywhere_needs_no_place() -> None:
    first = say("Plan 3 days in Barcelona")[-1]
    for text, part in (("Give me a tip for finding cheap restaurants.", "main meal at lunch"), ("I lost my passport in Paris.", "embassy")):
        reply = say(text, first.state, Model(["replace s1"], labels=["price"]))[-1]
        assert part in reply.message and reply.state.trip == first.state.trip


def test_another_length_is_about_the_trip_on_screen_however_the_model_reads_it() -> None:
    first = say("Plan 3 days in Barcelona for 600 euros")[-1]
    for reading in (
        Model(labels=["trip_plan"]),
        Model(labels=["unclear"], intent="general_travel_question", requested_resources=[], place_search=None, assistant_message="Which city?"),
    ):
        longer = say("Make it 5 days instead.", first.state, reading)[-1]
        assert longer.state.trip.destination.name == "Barcelona" and len(longer.state.trip.days) == 5 and longer.state.trip.budget.total_cents == 60000


def test_a_trip_somewhere_else_does_not_change_the_budget_on_screen() -> None:
    first = say("Plan 3 days in Rome")[-1]
    vienna = Model(["budget 1200"], labels=["trip_plan"])
    vienna.recognise = lambda text: Recognition(topics=[], others=["trip_plan"], place="Vienna", language="en", source="model")  # type: ignore[method-assign]
    asked = say("Plan a trip to Vienna for 1,200 euros", first.state, vienna)[-1]
    assert "Vienna" in asked.message and asked.state.trip == first.state.trip and asked.payload.trip_summary.budget == 1200


def test_an_order_to_book_a_flight_is_no_trip_plan() -> None:
    model = Model(labels=["trip_plan"], intent="general_travel_question", requested_resources=[], place_search=None, assistant_message="Sure.")
    assert "How many days" not in say("Book the cheapest flight to Lisbon now", model=model)[-1].message


def test_a_free_day_is_shown_as_one() -> None:
    first = say("Plan 2 days in Lisbon")[-1]
    reply = say("Make day 2 a rest day", first.state, Model(["rest 2"]))[-1]
    assert days(reply)[2] == ["Free day"] and all(marker.label != "Free day" for marker in reply.payload.map_data.markers)
    assert days(say("Undo", reply.state, Model(["undo"]))[-1]) == days(first)


def test_a_bare_number_answers_our_question() -> None:
    assert [bare_number(text) for text in ("4", "Three.", "vier", "4 people")] == [4, 3, 4, None]


# --- over HTTP ---


@pytest.fixture
def web(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr("backend.app.features.planner.assistant.travel_services", lambda: Services())
    monkeypatch.setattr("backend.app.features.planner.data.planning_data", lambda: Data())
    generation_request_controller.reset()
    talks._talks.clear()
    yield app
    app.dependency_overrides.clear()
    generation_request_controller.reset()
    talks._talks.clear()


def post(app: Any, message: str, visitor: str = "a" * 32, chat: str | None = "chat-1", parts: bool = True) -> httpx.Response:
    async def send() -> httpx.Response:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
            return await client.post(
                "/chat",
                json={"message": message} | ({"session_id": chat} if chat else {}),
                headers={"X-Visitor": visitor, "Accept": "application/x-ndjson" if parts else "application/json"},
            )

    return asyncio.run(send())


def test_the_stream_ends_with_the_whole_answer(web: Any) -> None:
    web.dependency_overrides[model_client] = lambda: Model()
    response = post(web, "Plan 2 days in Lisbon")
    lines = [json.loads(line) for line in response.text.splitlines()]
    assert response.headers["content-type"].startswith("application/x-ndjson") and [line["type"] for line in lines] == ["step", "part", "step", "done"]
    assert lines[-1]["value"] == post(web, "Plan 2 days in Lisbon", parts=False).json() | {"session_id": "chat-1"}


def test_a_chat_belongs_to_one_visitor(web: Any) -> None:
    model = Model(["rest 2"])
    web.dependency_overrides[model_client] = lambda: model
    post(web, "Plan 2 days in Lisbon")
    post(web, "Make day 2 a rest day", visitor="b" * 32)
    post(web, "Make day 2 a rest day", chat=None)
    assert model.commands == ["rest 2"], "somebody else and an unnamed chat have no trip to change"
    assert "Removed" in post(web, "Make day 2 a rest day", parts=False).json()["assistant_message"]


def test_a_failure_in_the_middle_is_an_error_and_shows_nothing_internal(web: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    class Down(Model):
        def generate(self, *_: Any) -> Any:
            raise ModelUnavailable("secret detail")

    web.dependency_overrides[model_client] = lambda: Down()
    last = json.loads(post(web, "Plan 2 days in Lisbon").text.splitlines()[-1])
    assert (last["type"], last["status"], last["value"]["code"], last["value"]["retryable"]) == ("error", 503, "MODEL_UNAVAILABLE", True)
    assert "secret" not in json.dumps(last)
    whole = post(web, "Plan 2 days in Lisbon", parts=False)
    assert whole.status_code == 503 and whole.json()["error"]["code"] == "MODEL_UNAVAILABLE"
    monkeypatch.setattr(turn, "engine", SimpleNamespace(apply=lambda *_: 1 / 0))
    web.dependency_overrides[model_client] = lambda: Model()
    assert json.loads(post(web, "Plan 2 days in Lisbon").text.splitlines()[-1])["value"]["code"] == "GENERATION_FAILED"


def test_a_reader_who_leaves_stops_the_work_and_frees_the_place(web: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    planned: list[int] = []
    looking, stopped = asyncio.Event(), asyncio.Event()

    class Slow(Data):
        async def context(self, *_: Any) -> Any:
            looking.set()
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                stopped.set()
                raise
            planned.append(1)

    monkeypatch.setattr("backend.app.features.planner.data.planning_data", lambda: Slow())
    web.dependency_overrides[model_client] = lambda: Model()
    body = json.dumps({"message": "Plan 2 days in Lisbon", "session_id": "chat-1"}).encode()
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/chat",
        "raw_path": b"/chat",
        "query_string": b"",
        "root_path": "",
        "client": ("127.0.0.1", 1),
        "server": ("test", 80),
        "headers": [(b"content-type", b"application/json"), (b"accept", b"application/x-ndjson"), (b"content-length", str(len(body)).encode())],
    }

    async def leave() -> None:
        sent = False

        async def receive() -> Any:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            await looking.wait()
            assert generation_request_controller._active, "the place is taken as long as the answer runs"
            return {"type": "http.disconnect"}

        async def send(_: Any) -> None:
            return None

        await asyncio.wait_for(web(scope, receive, send), 10)

    asyncio.run(leave())
    assert stopped.is_set() and not planned and not generation_request_controller._active
    assert talks._talks == {}, "a half-finished turn is not remembered"
