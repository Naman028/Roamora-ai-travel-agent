"""Live provider data reaches the model in the trained shape and the user only as provider values."""

from __future__ import annotations

import asyncio
import json
import threading
from datetime import UTC, date, datetime, timedelta
from functools import partial
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from backend.app.models.chat_models import EventInfo, HotelInfo, WeatherInfo
from backend.app.features.planner.data.guard import Guard
from backend.app.services import hotel_service as hotel_module
from backend.app.services import weather_service as weather_module
from backend.app.features.facts.contracts import Fact
from backend.fine_tuning.v2.topic_model import LabelGrammar, parse
from backend.app.services.location_service import LocationService, Place, Resolution
from backend.fine_tuning.v2 import live
from backend.fine_tuning.v2.candidate_contracts import CandidateTask, PreparedRequestContext
from backend.fine_tuning.v2.contracts import ProviderName, ProviderState

TODAY = datetime.now(UTC).date()  # as the app counts, whatever the zone of this computer
DAY = TODAY + timedelta(days=2)
W, F, H, E, P = (ProviderName.WEATHER, ProviderName.FLIGHTS, ProviderName.HOTELS, ProviderName.EVENTS, ProviderName.PLACES)


def slot(day: date, temperature: float, wet: bool) -> dict[str, Any]:
    return {"local_date": day.isoformat(), "temperature": temperature, "humidity": 80, "wind_speed": 1, "description": "light rain" if wet else "clear sky", "precipitation": wet}


def hotel(name: str, total: float | None, rating: float) -> HotelInfo:
    return HotelInfo(name=name, location="Lisbon", price_total=total, price_per_night=total and total / 2, currency="EUR" if total else None, rating=rating)


def somewhere(name: str, country: str = "PT", region: str | None = None) -> Place:
    return Place(name=name, country=country, region=region, latitude=38.7, longitude=-9.1)


class Services:
    def __init__(self, **results: Any) -> None:
        self.calls: list[str] = []
        self.weather_service = SimpleNamespace(get_current_weather=self._give("now", results), get_weather_forecast=self._give("forecast", results))
        self.hotel_service = SimpleNamespace(search_hotels=self._give("hotels", results))
        self.events_service = SimpleNamespace(search_events=self._give("events", results))
        self.location_service = SimpleNamespace(resolve=self._resolve, is_called=self._is_called)
        self.location_service.resolve_script = partial(LocationService.resolve_script, self.location_service)
        self.places: dict[str, Resolution] = results.get("places", {})
        self.asked_places: list[tuple[str, str | None]] = []
        self.arguments: list[Any] = []

    async def _is_called(self, city: str, *_: str) -> bool:
        return city not in ("Chiyoda", "Chaiyaphum")

    async def _resolve(self, query: str, *, country: str | None = None, hint: str | None = None) -> Resolution:
        self.asked_places.append((query, country))
        return self.places.get(query) or Resolution(status="resolved", place=somewhere(query, country or "PT"), known=50)

    def _give(self, name: str, results: dict[str, Any]) -> Any:
        async def call(*arguments: Any, **__: Any) -> Any:
            self.calls.append(name)
            self.arguments.append(arguments[0])
            if isinstance(results.get(name), Exception):
                raise results[name]
            return results.get(name)

        return call


def plan(*resources: str, intent: str = "resource_lookup", **fields: Any) -> dict[str, Any]:
    scope = {"weather_scope": "trip"} if "weather" in resources else {}
    return {
        "schema_version": "roamora_request_plan_v2_1",
        "intent": intent,
        "response_language": "en",
        "requested_resources": list(resources),
        "extracted_constraints": {},
        **scope,
        **fields,
    }


def decision(message: str, state: str = "answered", intent: str = "resource_lookup", **selected: list[str]) -> dict[str, Any]:
    return {"schema_version": "roamora_grounded_decision_v2_1", "intent": intent, "state": state, "response_language": "en", "assistant_message": message, "selections": selected}


def ask(
    message: str, outputs: list[dict[str, Any]], services: Services, state: live.LiveState | None = None, seen: list[dict[str, Any]] | None = None, labels: str | None = None
) -> live.LiveTurn:
    queue = list(outputs)

    def generate(task: CandidateTask, payload: str, grammar: Any) -> tuple[str, Any]:
        if seen is not None:
            seen.append(json.loads(payload))
        return json.dumps(queue.pop(0)), "complete"

    turn = asyncio.run(live.answer(message, state or live.LiveState(), generate=generate, services=services, recognise=(lambda _: parse(labels)) if labels else None))
    assert not queue, "the model was not asked as often as expected"
    return turn


TRIP = {"destination": "Lisbon", "departure_date": DAY.isoformat(), "return_date": DAY.isoformat()}
STAY = {"destination": "Lisbon", "check_in": DAY.isoformat(), "check_out": (DAY + timedelta(days=2)).isoformat()}
HOTELS = [hotel("Pricey Palace", 400, 9.1), hotel("Cheap Corner", 90, 0), hotel("Middle Manor", 200, 8.0)]
HOTEL_PLAN = plan("hotels", extracted_constraints=STAY)


def listed(services: Services | None = None, **fields: Any) -> live.LiveState:
    """The state after three hotels were shown, cheapest first."""
    wanted = plan("hotels", extracted_constraints={**STAY, **fields})
    return ask("Hotels in Lisbon?", [wanted], services or Services(hotels=HOTELS)).state


def test_rain_question_is_answered_first_and_only_from_live_values() -> None:
    services, seen = Services(forecast=[slot(DAY, 8.4, False), slot(DAY, 13.6, True)]), []
    turn = ask("Rain in Lisbon?", [plan("weather", extracted_constraints=TRIP)], services, seen=seen)
    assert turn.message.splitlines() == [
        f"Yes, rain is expected ({DAY}).",
        f"{DAY}: 8 – 14 °C, light rain, humidity 80%.",
        "Take an umbrella or a rain jacket.",
        "Source: OpenWeather, Lisbon, Portugal",
    ]
    assert (turn.status, services.calls, len(seen)) == ("completed", ["forecast"], 1)


@pytest.mark.parametrize("scope", ["trip", "current"])
def test_tomorrow_is_answered_for_tomorrow_whatever_scope_the_model_wrote(scope: str) -> None:
    home = datetime.now(live.ZoneInfo(live.HOME)).date() + timedelta(days=1)
    dates = {"destination": "Zaragoza", "departure_date": home.isoformat(), "return_date": home.isoformat()}
    services = Services(now=WeatherInfo(location="Zaragoza", temperature=3, description="snow", humidity=1, wind_speed=1), forecast=[slot(home, 9, False)])
    turn = ask("¿Necesito paraguas mañana en Zaragoza?", [{**plan("weather", extracted_constraints=dates), "weather_scope": scope, "response_language": "es"}], services)
    assert services.calls == ["forecast"] and "Mañana" in turn.message.splitlines()[0]


def test_a_name_in_thai_letters_is_looked_up_as_written() -> None:
    services = Services(forecast=[slot(DAY, 9, False)], places={"ชัยปุระ": Resolution(status="resolved", place=somewhere("Jaipur", "IN"), known=50)})
    turn = ask("ที่ชัยปุระฝนตกไหม", [plan("weather", extracted_constraints={**TRIP, "destination": "Chaiyaphum"})], services, labels="weather @ ชัยปุระ | th")
    assert "Jaipur" in turn.message and turn.state.place and turn.state.place.name == turn.state.conversation.travel.destination == "Jaipur"
    # Not in the city search, and the model's city has another Thai name: no answer about a wrong city.
    services = Services(places={"ชัยปุระ": Resolution(status="not_found")})
    turn = ask("ที่ชัยปุระฝนตกไหม", [plan("weather", extracted_constraints={**TRIP, "destination": "Chiyoda"})], services, labels="weather @ ชัยปุระ | th")
    assert turn.status == "unavailable" and "ชัยปุระ" in turn.message and not services.calls


def test_forecast_that_ends_early_says_so_and_claims_nothing_later() -> None:
    longer = {**TRIP, "return_date": (DAY + timedelta(days=3)).isoformat()}
    turn = ask("Will it rain?", [plan("weather", extracted_constraints=longer)], Services(forecast=[slot(DAY, 9, False)]))
    assert turn.message.startswith(f"No, no rain is forecast ({DAY}).")
    assert f"only reaches {DAY}" in turn.message


@pytest.mark.parametrize(
    ("result", "state", "reason", "said"),
    [
        (None, ProviderState.UNAVAILABLE, "unavailable", "couldn't get weather data for Lisbon"),
        (TimeoutError(), ProviderState.TIMEOUT, "timeout", "couldn't get weather data"),
        ([], ProviderState.UNAVAILABLE, "forecast_horizon", "next five days"),
        ([{"broken": 1}], ProviderState.MALFORMED, "malformed", "couldn't get weather data"),
    ],
)
def test_failed_lookup_is_never_an_answer(result: Any, state: ProviderState, reason: str, said: str) -> None:
    turn = ask("Rain in Lisbon?", [plan("weather", extracted_constraints=TRIP)], Services(forecast=result))
    assert (turn.status, turn.provider_states[W], turn.failure_reasons) == ("unavailable", state, {W: reason})
    assert said in turn.message and not turn.facts


def test_current_weather_without_a_forecast_does_not_promise_a_dry_day() -> None:
    now = WeatherInfo(location="Lisbon", temperature=9, description="mist", humidity=50, wind_speed=2)
    wanted = plan("weather", weather_scope="current", extracted_constraints={"destination": "Lisbon"})
    turn = ask("Will it rain today?", [wanted], Services(now=now))
    assert turn.message.splitlines() == [
        "Right now: 9 °C, mist, humidity 50%.",
        "I couldn't get a forecast, so I can't say what comes next.",
        "Source: OpenWeather, Lisbon, Portugal",
    ]


def test_verdict_is_about_the_asked_day_and_kind() -> None:
    services = Services(
        now=WeatherInfo(location="Oslo", temperature=-1, description="mist", humidity=50, wind_speed=2), forecast=[slot(TODAY, -1, False), slot(TODAY + timedelta(days=1), 2, True)]
    )
    wanted = plan("weather", weather_scope="current", extracted_constraints={"destination": "Oslo"})
    assert ask("Will it rain today?", [wanted], services).message.startswith("No, no rain is forecast (Rest of today).\n")
    assert ask("Will it snow today?", [wanted], services).message.startswith("No, no snow is forecast (Rest of today).\n")


def test_a_likely_shower_is_never_called_dry() -> None:
    cloudy = slot(DAY, 5, False) | {"description": "overcast", "chance": 0.67}
    turn = ask("Rain in Lyon?", [plan("weather", extracted_constraints=TRIP)], Services(forecast=[cloudy]))
    assert turn.message.startswith(f"Rain or snow is possible ({DAY}).") and "umbrella" in turn.message


def test_same_name_cities_are_asked_about_and_the_answer_continues_the_question() -> None:
    options = [somewhere("San José", "CR"), somewhere("San Jose", "US", "California")]
    services = Services(forecast=[slot(DAY, 9, False)], places={"San José": Resolution(status="ambiguous", options=options)})
    wanted = plan("weather", extracted_constraints={**TRIP, "destination": "San José"})
    first = ask("Will it rain in San José?", [wanted], services)
    assert first.message.splitlines()[1:] == ["1. San José, Costa Rica", "2. San Jose, California, United States"]
    assert (first.status, services.calls) == ("clarify", [])
    for reply, country in (("Costa Rica", "CR"), ("the second one", "US"), ("California", "US")):
        turn = ask(reply, [wanted], services, live.LiveState.model_validate_json(first.state.model_dump_json()))
        assert turn.message.startswith("No, no rain") and services.arguments[-1].country == country
        again = ask("And the humidity there?", [plan("weather")], services, turn.state)
        assert again.status == "completed" and services.arguments[-1].country == country, "the choice is remembered"


def test_a_stated_country_reaches_every_provider_and_is_never_dropped() -> None:
    services = Services(forecast=[slot(DAY, 9, False)], hotels=HOTELS, places={"Rome": Resolution(status="not_found", country="DE")})
    dropped = plan("weather", extracted_constraints={**TRIP, "destination": "Santiago"})  # the model left the country out
    turn = ask("Weather in Santiago, Chile?", [dropped], services)
    assert services.asked_places == [("Santiago", "CL")] and "Santiago, Chile" in turn.message
    moved = ask("Hotels in Santiago in Spain?", [plan("hotels", extracted_constraints={**STAY, "destination": "Santiago"})], services, turn.state)
    assert services.arguments[-1].country == "ES" and moved.state.place and moved.state.place.country == "ES"
    none = ask("Weather in Rome, Germany?", [plan("weather", extracted_constraints={**TRIP, "destination": "Rome"})], services)
    assert none.status == "unavailable" and "couldn't find Rome, Germany" in none.message


def test_a_country_is_not_a_city() -> None:
    services = Services(forecast=[slot(DAY, 9, False)], places={"Japan": Resolution(status="country", country="JP")})
    wanted = plan("weather", extracted_constraints={**TRIP, "destination": "Japan"})
    first = ask("Weather in Japan?", [wanted], services)
    assert (first.status, first.message, services.calls) == ("clarify", "Which city in Japan?", [])
    assert "Osaka, Japan" in ask("Osaka", [wanted], services, first.state).message


def test_no_hotels_and_no_hotel_search_are_different_answers() -> None:
    empty, down = (ask("Hotels?", [HOTEL_PLAN], Services(hotels=found)) for found in ([], None))
    assert "found no hotels in Lisbon" in empty.message and "isn't available right now" in down.message
    assert (empty.status, down.status) == ("unavailable", "unavailable")


def test_events_outside_the_local_dates_are_dropped() -> None:
    def event(name: str, day: date) -> EventInfo:
        return EventInfo(name=name, date=f"{day} at 19:30:00", location="Hall {A}", category="Music")

    turn = ask("Events?", [plan("events", extracted_constraints=TRIP)], Services(events=[event("Early", DAY - timedelta(days=1)), event("Right", DAY), event("Right", DAY)]))
    assert turn.message == f"Events I found:\n1. Right – Hall (A), {DAY}, 19:30"


@pytest.mark.parametrize(
    "wanted",
    [
        plan("flights", extracted_constraints={**TRIP, "origin": "Munich"}),
        plan("places", place_search={"category": "attraction"}, extracted_constraints=TRIP),
    ],
)
def test_missing_provider_is_said_without_asking_the_model_again(wanted: dict[str, Any]) -> None:
    services = Services()
    turn = ask("Flights?", [wanted], services)
    assert (turn.status, services.calls) == ("unavailable", [])
    assert "no_provider" in turn.actions and "official site" in turn.message


def test_one_missing_provider_does_not_hide_the_other() -> None:
    turn = ask("Weather and flights?", [plan("weather", "flights", extracted_constraints={**TRIP, "origin": "Munich"})], Services(forecast=[slot(DAY, 9, False)]))
    assert "9 °C, clear sky" in turn.message and "can't look that up yet" in turn.message
    assert (turn.status, turn.provider_states[W], turn.failure_reasons) == ("completed", ProviderState.SUCCESS, {F: "unsupported"})


def test_prices_separate_total_night_person_and_taxes() -> None:
    taxed = [HOTELS[0], hotel("Cheap Corner", 90, 0).model_copy(update={"taxes_excluded": 10.0})]
    turn = ask("Hotels?", [plan("hotels", extracted_constraints={**STAY, "travellers": 2})], Services(hotels=taxed))
    assert "1. Cheap Corner – €100 in total (2 nights, about €50 a night), about €50 per person, including €10 taxes and fees" in turn.message
    assert "2. Pricey Palace – €400 in total (2 nights, about €200 a night), about €200 per person, rating 9.1" in turn.message
    assert "Guests: 2. Local taxes or fees may be added." in turn.message and "one guest" not in turn.message
    alone = ask("Hotels?", [HOTEL_PLAN], Services(hotels=HOTELS))
    assert "per person" not in alone.message and "I searched for one guest." in alone.message


def test_suggestion_is_explained_and_unpriced_hotels_are_never_called_cheap() -> None:
    turn = ask("Hotels?", [HOTEL_PLAN], Services(hotels=[*HOTELS, hotel("Unknown Inn", None, 9.9)]))
    assert "4. Unknown Inn – no price available, rating 9.9" in turn.message
    assert "My suggestion: Middle Manor. It has the best rating in the cheaper half of the list." in turn.message
    dollars = hotel("Dollar Inn", 90, 9.9).model_copy(update={"currency": "USD"})
    mixed = ask("Hotels?", [HOTEL_PLAN], Services(hotels=[HOTELS[0], dollars, HOTELS[2]])).message
    assert "1. Middle Manor" in mixed and "3. Dollar Inn" in mixed, "another currency is listed but not compared"
    assert "My suggestion" not in ask("Hotels?", [HOTEL_PLAN], Services(hotels=HOTELS[:1])).message


@pytest.mark.parametrize(
    ("message", "name"),
    [
        ("Take the second one", "Middle Manor"),
        ("The last one please", "Pricey Palace"),
        ("2", "Middle Manor"),
        ("Take Middle Manor", "Middle Manor"),
        ("I'll go with the midle manr", "Middle Manor"),
        ("Take the cheapest", "Cheap Corner"),
        ("Take the best rated one", "Pricey Palace"),
        ("Take the one you suggested", "Middle Manor"),
        ("Ich nehme das zweite", "Middle Manor"),
        ("Je prends le premier", "Cheap Corner"),
        ("Prendo il terzo", "Pricey Palace"),
        ("Quero o segundo", "Middle Manor"),
        ("दूसरा वाला लेंगे", "Middle Manor"),
        ("Me quedo con el primero", "Cheap Corner"),
        ("เอาอันที่สอง", "Middle Manor"),
    ],
)
def test_option_is_chosen_by_position_name_or_attribute(message: str, name: str) -> None:
    services = Services(hotels=HOTELS)
    state = live.LiveState.model_validate_json(listed(services).model_dump_json())  # survives being stored
    for intent in ("select_option", "resource_lookup"):  # the model often labels a choice as a lookup
        wanted = plan(intent=intent) if intent == "select_option" else plan("hotels")
        turn = ask(message, [wanted], services, state)
        ids = {item.facts["name"]: item.resource.resource_id for item in turn.state.evidence}
        assert (turn.status, turn.state.conversation.selected.hotel_ids) == ("completed", [ids[name]]), turn.message
        assert name in turn.message
    assert services.calls == ["hotels"], "the list on screen is used, not a new search"


@pytest.mark.parametrize("message", ["Take the ninth floor one", "Take number 7", "Take the hotel"])
def test_unclear_choice_is_asked_about_and_never_guessed(message: str) -> None:
    turn = ask(message, [plan(intent="select_option")], Services(), listed())
    assert turn.status == "clarify" and turn.state.conversation.selected.hotel_ids == []


def test_two_hotels_with_the_same_name_part_are_asked_about() -> None:
    state = listed(Services(hotels=[hotel("Ibis North", 90, 7), hotel("Ibis South", 95, 7)]))
    assert ask("Take the Ibis", [plan(intent="select_option")], Services(), state).actions[-1] == "option_unclear"


def test_a_general_question_does_not_pick_a_hotel() -> None:
    talk = plan(intent="general_travel_question", assistant_message="Check in, then take a walk.")
    turn = ask("What should I do first?", [talk], Services(), listed())
    assert "option_resolved" not in turn.actions and turn.state.conversation.selected.hotel_ids == []


def test_events_can_be_chosen_too() -> None:
    shows = [EventInfo(name=name, date=f"{DAY} at 20:00:00", location="Hall", category="Music") for name in ("Fado", "Jazz")]
    state = ask("Events?", [plan("events", extracted_constraints=TRIP)], Services(events=shows)).state
    turn = ask("Take the second event", [plan(intent="select_option")], Services(), state)
    assert turn.message == f"Noted: Jazz – Hall, {DAY}, 20:00. Nothing is booked."


def test_choice_is_remembered_across_other_questions() -> None:
    services = Services(hotels=HOTELS, forecast=[slot(DAY, 9, False)])
    chosen = ask("Take the second one", [plan(intent="select_option")], services, listed(services)).state
    dry = ask("Rain there?", [plan("weather")], services, chosen).state
    turn = ask("Can I afford that hotel?", [plan("hotels", extracted_constraints={"budget_amount": 150, "budget_currency": "EUR"})], services, dry)
    lines = turn.message.splitlines()
    assert lines[1].startswith("Middle Manor – €200 in total") and lines[2] == "It is €50 over your budget."
    assert lines[3:5] == ["Cheaper options:", "1. Cheap Corner – €90 in total (2 nights, about €45 a night)"]
    assert services.calls == ["hotels", "forecast"], "nothing is fetched twice"


def test_that_one_and_a_later_budget_are_about_the_hotel_just_discussed() -> None:
    services = Services(hotels=HOTELS)
    best = ask("Quel est l'hôtel le mieux noté ?", [HOTEL_PLAN], services).state
    cheap = ask("Et le moins cher ?", [plan("hotels")], services, best)
    assert cheap.message.startswith("Le moins cher des hôtels trouvés : Cheap Corner")
    assert "Cheap Corner" in ask("Je prends celui-là", [plan("hotels")], services, cheap.state).message
    money = ask("I have 100 euros for it", [plan("hotels")], services, cheap.state)
    assert "Cheap Corner" in money.message and "€10 of your budget is left." in money.message
    other = ask("Y a-t-il quelque chose de moins cher ?", [plan("hotels")], services, best)
    assert other.message.startswith("Options moins chères :") and "Pricey Palace" not in other.message


@pytest.mark.parametrize(("message", "names"), [("Hotels in Lisbon for at most 150 euros", 1), ("Hotels in Lisbon, max €100 a night", 2)])
def test_a_stated_limit_filters_the_list(message: str, names: int) -> None:
    text = ask(message, [HOTEL_PLAN], Services(hotels=HOTELS)).message
    assert sum(item.name in text for item in HOTELS) == names and "Pricey Palace" not in text


def test_a_suggestion_is_what_that_one_refers_to() -> None:
    services = Services(hotels=HOTELS)
    advised = ask("Which one do you recommend?", [plan("hotels")], services, listed(services))
    turn = ask("Great, book that one", [plan("hotels")], services, advised.state)
    assert turn.message.startswith("Noted: Middle Manor") and "Nothing is booked." in turn.message


def test_tomorrow_beats_older_trip_dates() -> None:
    later = {"destination": "Lisbon", "departure_date": "2027-10-10", "return_date": "2027-10-12"}
    turn = ask(
        "And the weather there tomorrow?",
        [plan("weather", extracted_constraints=later)],
        Services(forecast=[slot(TODAY + timedelta(days=1), 9, False)]),
        live.LiveState.model_validate({"conversation": {"travel": later}}),
    )
    assert "Tomorrow: 9 °C" in turn.message


def test_clothes_after_a_weather_answer_use_the_forecast() -> None:
    services = Services(forecast=[slot(DAY, 23, False)])
    state = ask("Rain in Lisbon?", [plan("weather", extracted_constraints=TRIP)], services).state
    guess = plan(intent="general_travel_question", assistant_message="Pack a coat.")
    assert "Light clothes are enough." in ask("What should I wear?", [guess], services, state).message
    alone = ask("What should I wear on a plane?", [guess], Services())
    assert "Pack a coat" not in alone.message


def test_one_date_is_enough_for_weather() -> None:
    wanted = plan("weather", "flights", extracted_constraints={"destination": "Lisbon", "departure_date": DAY.isoformat()})
    assert "9 °C" in ask("Weather and flights?", [wanted], Services(forecast=[slot(DAY, 9, False)])).message


def test_old_or_foreign_options_are_forgotten() -> None:
    first = listed()
    stale = first.model_copy(
        update={
            "evidence": [
                item.model_copy(update={"retrieved_at": datetime.now(UTC) - timedelta(hours=2), "expires_at": datetime.now(UTC) - timedelta(hours=1)}) for item in first.evidence
            ]
        }
    )
    turn = ask("Take the cheap one", [plan(intent="select_option")], Services(), stale)
    assert (turn.status, turn.actions[-1]) == ("clarify", "options_expired") and "out of date" in turn.message
    moved = ask("Hotels in Rome?", [plan("hotels", extracted_constraints={**STAY, "destination": "Rome"})], Services(hotels=HOTELS), first)
    assert {item.destination for item in moved.state.evidence} == {"Rome"}


def test_new_search_drops_the_old_choice() -> None:
    services = Services(hotels=HOTELS)
    state = ask("Take the first one", [plan(intent="select_option")], services, listed(services)).state
    assert state.conversation.selected.hotel_ids == ["hotel-h2"]
    later = plan("hotels", extracted_constraints={**STAY, "check_out": (DAY + timedelta(days=4)).isoformat()})
    assert ask("Hotels for four nights", [later], services, state).state.conversation.selected.hotel_ids == []


@pytest.mark.parametrize(
    ("question", "right"),
    [
        ("Which hotel has the best rating?", "Best rated of the hotels I found: Pricey Palace"),
        ("What is the cheapest hotel?", "Cheapest of the hotels I found: Cheap Corner"),
    ],
)
def test_ranking_comes_from_the_provider_values(question: str, right: str) -> None:
    turn = ask(question, [HOTEL_PLAN], Services(hotels=HOTELS))
    assert turn.message.startswith(right) and "\nNext best: Middle Manor" in turn.message


def test_affordability_reads_the_budget_or_asks_for_it() -> None:
    services = Services(hotels=HOTELS)
    state = ask("The cheapest hotel?", [HOTEL_PLAN], services).state

    def afford(message: str) -> str:
        return ask(message, [plan("hotels")], services, state).message

    assert afford("Can I afford that hotel?").splitlines()[1] == "What is your budget?"
    assert afford("Can I afford that hotel with 1.100 euros?").splitlines()[2] == "€1010 of your budget is left."
    exact = afford("Can I afford that hotel with €90?").splitlines()
    assert (exact[0], exact[2]) == ("Yes, this one fits your budget.", "€0 of your budget is left.")
    dollars = plan("hotels", extracted_constraints={"budget_amount": 900, "budget_currency": "USD"})
    assert "no verified price to compare" in ask("Can I afford that hotel with $900?", [dollars], services, state).message
    over = afford("Can I afford that hotel with €80.50?")
    assert "over your budget" in over and "found nothing cheaper" in over
    assert services.calls == ["hotels"]


def test_prices_can_be_explored_without_a_budget() -> None:
    question = {**plan(intent="clarify_request", assistant_message="What is your budget?", missing_essential_fields=["budget_ceiling_or_priority"]), "extracted_constraints": STAY}
    assert "Hotels I found:" in ask("What do hotels cost in Lisbon?", [question], Services(hotels=HOTELS)).message


@pytest.mark.parametrize(
    ("message", "found"),
    [
        ("And tomorrow?", True),
        ("E domani?", True),
        ("Et demain ?", True),
        ("Und morgen?", True),
        ("พรุ่งนี้ล่ะ", True),
        ("Et après-demain ?", False),
        ("Wie war es heute morgen?", False),
        ("¿Y pasado mañana?", False),
        ("Dopodomani?", False),
    ],
)
def test_tomorrow_is_filled_in_when_the_model_misses_it(message: str, found: bool) -> None:
    state = ask(
        "Lisbon now?",
        [plan("weather", weather_scope="current", extracted_constraints={"destination": "Lisbon"})],
        Services(now=WeatherInfo(location="Lisbon", temperature=9, description="x", humidity=5, wind_speed=1)),
    ).state
    turn = ask(message, [plan("weather")], Services(forecast=[slot(TODAY + timedelta(days=1), 9, True)]), state)
    assert ("light rain" in turn.message, turn.status) == ((True, "completed") if found else (False, "clarify"))


def test_language_and_city_survive_a_wrong_plan() -> None:
    services = Services(forecast=[slot(DAY, 9, False)])
    wrong = {**plan("weather", extracted_constraints=TRIP), "response_language": "it"}
    turn = ask("कल दिल्ली में मौसम कैसा रहेगा?", [wrong], services)
    assert turn.status == "completed" and "नमी 80%" in turn.message
    there = plan("weather", extracted_constraints={**TRIP, "destination": "unknown"})
    after = ask("Will it rain there?", [there], services, turn.state)
    assert after.state.conversation.travel.destination == "Lisbon" and after.message.startswith("No, no rain")


def test_nothing_is_asked_for_a_provider_that_does_not_exist() -> None:
    trip = ask("Plan Rome", [plan("flights", "hotels", intent="plan_itinerary", extracted_constraints=STAY)], Services())
    assert (trip.status, "day plans" in trip.message) == ("unavailable", True)


def test_unusable_model_output_and_missing_dates_never_call_a_provider() -> None:
    services = Services(hotels=HOTELS)
    assert ask("Hotels?", [{"nonsense": True}], services).status == "fallback"
    assert ask("Hotels in Lisbon?", [plan("hotels", extracted_constraints={"destination": "Lisbon"})], services).status == "clarify"
    assert services.calls == []


def test_forecast_uses_local_dates_and_the_users_language(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: dict[str, str] = {}

    def reply(request: httpx.Request) -> httpx.Response:
        asked.update(request.url.params)
        late = int(datetime(2027, 1, 1, 21, tzinfo=UTC).timestamp())
        return httpx.Response(
            200,
            json={
                "city": {"name": "Tokyo", "country": "JP", "timezone": 32400},
                "list": [
                    {
                        "dt": late,
                        "dt_txt": "2027-01-01 21:00:00",
                        "main": {"temp": 5, "humidity": 70},
                        "wind": {"speed": 1},
                        "pop": 0.4,
                        "weather": [{"id": 500, "description": "leichter Regen"}],
                    }
                ],
            },
        )

    client = httpx.AsyncClient
    monkeypatch.setattr(weather_module.httpx, "AsyncClient", lambda **_: client(transport=httpx.MockTransport(reply)))
    service = weather_module.WeatherService()
    service.api_key = "test"
    row = asyncio.run(service.get_weather_forecast(somewhere("Tokyo", "JP"), language="de"))[0]
    assert (row["local_date"], row["description"], row["precipitation"]) == ("2027-01-02", "leichter Regen", True)
    assert row["place"] == "Tokyo, Japan"
    assert (row["chance"], row["snow"], row["utc_offset"], asked["lang"]) == (0.4, False, 32400, "de")
    assert asyncio.run(service.get_weather_forecast(somewhere("Tokyo", "JP")))[0]["description"] == "Leichter Regen"


def test_hotels_are_searched_in_the_right_city_and_the_id_is_reused(monkeypatch: pytest.MonkeyPatch) -> None:
    paths: list[str] = []

    def reply(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path.rsplit("/", 1)[-1])
        return httpx.Response(
            200,
            json={
                "status": True,
                "data": [
                    {"dest_id": "-9", "search_type": "city", "cc1": "us", "latitude": 38.9, "longitude": -77.2},
                    {"dest_id": "-1", "search_type": "city", "cc1": "at", "latitude": 48.2, "longitude": 16.4},
                ],
            },
        )

    client = httpx.AsyncClient
    monkeypatch.setattr(hotel_module.httpx, "AsyncClient", lambda **_: client(transport=httpx.MockTransport(reply)))
    monkeypatch.setattr(hotel_module, "hotel_guard", Guard(ttl=60, timeout=5))  # hotels are off by default
    service = hotel_module.HotelService()

    vienna = Place(name="Vienna", country="AT", latitude=48.21, longitude=16.37)

    async def twice() -> list[Any]:
        return [await service._get_destination_id(vienna, {}) for _ in range(2)]

    assert asyncio.run(twice()) == ["-1", "-1"] and paths == ["searchDestination"]


def test_taxes_on_top_are_read_only_when_the_provider_sends_them() -> None:
    def price(**extra: Any) -> dict[str, Any]:
        return hotel_module.HotelService()._extract_price({"property": {"priceBreakdown": {"grossPrice": {"value": 90, "currency": "EUR"}, **extra}}}, 2)

    assert price(excludedPrice={"value": 6.5, "currency": "EUR"})["taxes_excluded"] == 6.5
    assert price()["taxes_excluded"] is None and price(excludedPrice={"value": 6, "currency": "USD"})["taxes_excluded"] is None


class Facts:
    """Made-up published facts by country and topic."""

    def __init__(self, **values: dict[str, Any]) -> None:
        self.values = values

    def regions(self) -> dict[str, list[str]]:
        return {}

    def find(self, country: str, topic: str) -> list[Fact]:
        value = self.values.get(f"{country}_{topic}")
        return (
            [
                Fact.model_validate(
                    {
                        "country": country,
                        "topic": topic,
                        "version": 1,
                        "value": value,
                        "verified_on": "2026-01-01",
                        "expires_on": "2099-01-01",
                        "sources": [{"title": "T", "url": "https://example.org/a", "authority": "A"}],
                    }
                )
            ]
            if value
            else []
        )


def test_fact_questions_need_no_model_when_the_country_is_named_and_follow_ups_keep_it() -> None:
    services = Services()
    services.fact_store = Facts(JP_tipping={"custom": "not_customary"}, JP_currency={"code": "JPY"}, US_currency={"code": "USD"})
    first = ask("I'm from Germany, do I leave a tip in Japan?", [], services)
    assert first.message.splitlines() == ["Japan: Tipping is not customary.", "Source: A, https://example.org/a (checked 2026-01-01)"]
    second = ask("And what currency do they use?", [], services, first.state)
    assert "Japanese Yen (JPY)" in second.message and "euros" not in second.message
    assert "US Dollar (USD)" in ask("And in the United States?", [], services, second.state).message
    missing = ask("Do I leave a tip in France?", [], services)
    assert (missing.status, missing.facts) == ("unavailable", {}) and "won't guess" in missing.message


def test_the_fact_store_never_holds_up_the_event_loop() -> None:
    """In production it is a database, and one slow answer would stop every other request."""
    threads: list[int] = []

    class Slow(Facts):
        def regions(self) -> dict[str, list[str]]:
            threads.append(threading.get_ident())
            return super().regions()

        def find(self, country: str, topic: str) -> list[Fact]:
            threads.append(threading.get_ident())
            return super().find(country, topic)

    services = Services(forecast=[slot(DAY, 9, False)])
    services.fact_store = Slow(PT_tipping={"custom": "optional"})
    for message, outputs in (
        ("Do I tip in Portugal?", []),
        ("Do I tip in Lisbon?", []),
        ("Will it rain in Lisbon, and do people tip there?", [plan("weather", extracted_constraints=TRIP)]),
    ):
        threads.clear()
        assert "Tipping is optional" in ask(message, outputs, services).message
        assert threads and threading.get_ident() not in threads, message


def test_a_fact_about_a_city_uses_its_resolved_country_and_never_changes_the_trip() -> None:
    services = Services(
        forecast=[slot(DAY, 9, False)], places={"Santiago": Resolution(status="ambiguous", known=50, options=[somewhere("Santiago", "CL"), somewhere("Santiago", "ES")])}
    )
    services.fact_store = Facts(ES_currency={"code": "EUR"}, CL_currency={"code": "CLP"})
    first = ask("What currency do I need in Santiago?", [], services)
    assert first.status == "clarify" and "1. Santiago, Chile" in first.message
    assert "Chilean Peso" in ask("Chile", [], services, first.state).message
    trip = live.LiveState.model_validate({"conversation": {"travel": {**TRIP, "destination": "Lisbon"}}, "place": somewhere("Lisbon").model_dump()})
    other = ask("What currency does Spain use?", [], services, trip)
    assert other.state.conversation.travel.destination == "Lisbon" and other.state.place == trip.place
    assert ask("Which currency is used?", [plan(intent="general_travel_question", assistant_message="Euro.")], services).message == "For which country?"


def test_a_question_about_weather_and_a_fact_gets_both() -> None:
    services = Services(forecast=[slot(DAY, 9, False)])
    services.fact_store = Facts(PT_tipping={"custom": "optional"})
    turn = ask("Will it rain in Lisbon, and do people tip there?", [plan("weather", extracted_constraints=TRIP)], services)
    assert turn.message.startswith("No, no rain") and "Portugal: Tipping is optional." in turn.message


def test_the_topic_model_can_only_write_labels_words_of_the_message_and_a_language() -> None:
    grammar = LabelGrammar("Will my charger work in London?")
    assert grammar.check("electricity @ London | en\n") == "complete"
    assert all(grammar.check("electricity, tipping @ London | en"[:end]) == "partial" for end in range(1, 35))
    for text in ("230 volts", "electricity @ Paris", "electricity, electricity", "visa @ - | xx", "electricity @ London?"):
        assert grammar.check(text) == "invalid", text
    assert LabelGrammar("ลอนดอนล่ะ").check("unclear @ ลอนดอน | th\n") == "complete"
    assert parse("visa, currency @ - | de").model_dump() == {"topics": ["currency"], "others": ["visa"], "place": None, "language": "de", "source": "model"}


def test_the_topic_model_finds_the_topic_but_cannot_publish_a_fact() -> None:
    services = Services()
    services.fact_store = Facts(PT_electricity={"voltage": 230, "frequency": [50], "plugs": ["C", "F"]})
    told = ask("Can I just bring my 110 V hair straightener to Lisbon?", [], services, labels="electricity @ Lisbon | en")
    assert "Portugal: Electricity: 230 V" in told.message and "110 V does not cover" in told.message and "topics_from_model" in told.actions
    kept_back = ask("Do I round up the bill in Lisbon?", [], services, labels="tipping @ Lisbon | en")
    assert (kept_back.status, kept_back.facts) == ("unavailable", {}) and "no_verified_fact" in kept_back.actions
    both = ask("Which plug in Lisbon, and do I need a visa?", [], services, labels="electricity, visa @ Lisbon | en")
    assert "230 V" in both.message and "other part of your question" in both.message


def test_other_questions_stay_out_of_the_facts_and_an_unknown_place_is_named() -> None:
    services = Services(places={"Qwertz": Resolution(status="not_found")})
    services.fact_store = Facts(PT_tipping={"custom": "optional"})
    talk = plan(intent="general_travel_question", assistant_message="Eat pastries.")
    other = ask("Any tips for Lisbon?", [talk], services, labels="sights_food @ Lisbon | en")
    assert other.facts == {} and "not_a_fact_topic:sights_food" in other.actions
    lost = ask("Do I leave extra for the waiter in Qwertz?", [], services, labels="tipping @ Qwertz | en")
    assert lost.actions == ["topics_from_model", "no_place"] and "Qwertz" in lost.message


def test_two_places_get_both_times_and_the_difference() -> None:
    services = Services(
        places={
            "Tokyo": Resolution(status="resolved", place=somewhere("Tokyo", "JP"), known=50),
            "Berlin": Resolution(status="resolved", place=somewhere("Berlin", "DE"), known=50),
        }
    )
    services.fact_store = Facts(JP_timezone={"zones": ["Asia/Tokyo"]}, DE_timezone={"zones": ["Europe/Berlin"]})
    turn = ask("How far ahead is Tokyo compared to Berlin?", [], services, labels="timezone @ Tokyo | en")
    assert "Japan: Local time" in turn.message and "Germany: Local time" in turn.message
    assert "Time difference between Japan and Germany: " in turn.message


def test_the_place_the_model_copied_wins_over_a_country_named_later() -> None:
    services = Services(
        places={
            "Berlin": Resolution(status="resolved", place=somewhere("Berlin", "DE"), known=50),
            "English": Resolution(status="ambiguous", options=[somewhere("English", "IN"), somewhere("English", "SY")], known=9),
        }
    )
    services.fact_store = Facts(DE_electricity={"voltage": 230, "frequency": [50], "plugs": ["C", "F"]}, DE_timezone={"zones": ["Europe/Berlin"]})
    kettle = ask("What sockets does Berlin have, can I use my UK kettle?", [], services, labels="electricity @ Berlin | en")
    assert "Germany: Electricity" in kettle.message and "United Kingdom" not in kettle.message
    assert ask("What time is it in Berlin, and do I need English?", [], services, labels="timezone @ Berlin | en").status == "completed"


def test_an_emergency_is_answered_before_the_model_and_all_providers() -> None:
    services = Services()
    turn = ask("My child cannot breathe, we are in Osaka", [], services)
    assert (turn.status, turn.actions, services.calls) == ("emergency", ["emergency", "no_verified_number"], [])
    assert not any(character.isdigit() for character in turn.message)


def test_a_long_country_name_still_continues_the_question() -> None:
    services = Services()
    services.fact_store = Facts(JP_currency={"code": "JPY"}, AE_currency={"code": "AED"})
    first = ask("What currency does Japan use?", [], services)
    assert "AED" in ask("And what about in the United Arab Emirates?", [], services, first.state).message


@pytest.mark.parametrize(
    "today, message, days",
    [
        ("2026-12-30", "Hotel in Munich next weekend", "2027-01-02 to 2027-01-03"),
        ("2027-01-02", "Was ist am Wochenende los?", "2027-01-02 to 2027-01-03"),
        ("2027-01-02", "Events next weekend", "2027-01-09 to 2027-01-10"),
        ("2027-01-03", "Events next weekend", "2027-01-09 to 2027-01-10"),
        ("2026-12-30", "Plan a weekend in Rome", None),
    ],
)
def test_the_dates_of_a_weekend_come_from_the_calendar(today: str, message: str, days: str | None) -> None:
    request = PreparedRequestContext(
        schema_version="roamora_request_planning_context_v2_1",
        request_id="weekend",
        user_message=message,
        prior_user_messages=[],
        timezone="Europe/Berlin",
        reference_datetime=datetime.fromisoformat(f"{today}T12:00:00+01:00"),
    )
    assert (days or message) in live.with_weekend(request).user_message and ("(" in live.with_weekend(request).user_message) == bool(days)
