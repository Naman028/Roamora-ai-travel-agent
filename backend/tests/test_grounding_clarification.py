from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from dataclasses import replace

import pytest

from backend.app.models.chat_models import ChatRequest, WeatherInfo
from backend.app.services import ai_model_service as model
from backend.app.services.api_context_service import ApiContextService, api_context_service
from backend.app.services.budget_service import calculate_budget_breakdown
from backend.app.services.inventory_grounding import apply_inventory_evidence
from backend.app.services.location_service import Place, Resolution
from backend.app.services.travel_prerequisites import travel_intent
from backend.fine_tuning.scripts.adapter_loader import AdapterConfig


FULL_TRIP = "Plan a 3-day trip from Berlin to Paris on 2030-04-10 to 2030-04-12 for 2 guests with EUR 600"
FLIGHT = {"origin": "Berlin", "destination": "Paris", "departure_date": "2030-04-10", "airline": "Provider Air", "flight_number": "PA123", "price": "EUR 214"}
HOTEL = {"name": "Provider Hotel", "location": "Paris", "price_per_night": 92, "currency": "EUR"}


class Providers:
    def __init__(self, flights: object = None, hotels: object = None) -> None:
        self.flights = flights
        self.hotels = hotels
        self.calls: list[tuple[str, tuple, dict]] = []

    async def get_current_weather(self, *args, **kwargs):
        self.calls.append(("weather", args, kwargs))
        return None

    async def search_flights(self, *args, **kwargs):
        self.calls.append(("flights", args, kwargs))
        return deepcopy(self.flights)

    async def search_hotels(self, *args, **kwargs):
        self.calls.append(("hotels", args, kwargs))
        return deepcopy(self.hotels)

    async def search_events(self, *args, **kwargs):
        self.calls.append(("events", args, kwargs))
        return None


def install_providers(monkeypatch, providers: Providers) -> None:
    for field in ("_weather_service", "_flight_service", "_hotel_service", "_events_service"):
        monkeypatch.setattr(api_context_service, field, providers)
    monkeypatch.setattr(model, "MOCK_MODEL", False)


@pytest.mark.parametrize(
    "message",
    [
        "Plan a 3-day trip from Berlin",
        "Plan a 3-day trip to Paris or Rome",
        "Plan a trip to Paris",
        "Flights from Berlin to Paris",
        "Flights to Paris on 2030-04-10",
        "Hotels in Paris on 2030-04-10 to 2030-04-12",
        "Hotels in Paris for 2 guests",
        "Round-trip flights from Berlin to Paris on 2030-04-10",
        "Return flight from Berlin to Paris on 2030-04-10",
        "Plan a 3-day trip to Paris on 2030-02-31",
        "Hotels in Paris on 2030-04-12 to 2030-04-10 for 2 guests",
        "Plan a 3-day trip from Berlin to Paris on 2030-04-10 to 2030-04-13 for 2 guests",
    ],
)
def test_missing_or_ambiguous_prerequisites_clarify_without_provider_or_model_calls(monkeypatch, message):
    providers = Providers()
    install_providers(monkeypatch, providers)

    def forbidden(*args):
        raise AssertionError("clarification must precede model loading")

    monkeypatch.setattr(model, "_get_model", forbidden)
    result = asyncio.run(model.generate_travel_response(ChatRequest(message=message, model_variant="fine_tuned")))
    assert result.dashboard_payload.intent == "clarification"
    assert result.assistant_message.startswith("Please provide")
    assert result.selected_model == "fine_tuned" and not result.adapter_loaded
    assert providers.calls == []
    assert result.dashboard_payload.flights.data == result.dashboard_payload.hotels.data == []
    assert result.dashboard_payload.budget_breakdown.within_budget is None


def test_extraction_does_not_substitute_unknown_details():
    info = ApiContextService().extract_travel_info("Plan a trip from Berlin")
    assert info["origin"] == "Berlin"
    for field in ("destination", "duration_days", "departure_date", "return_date", "guests", "budget"):
        assert info[field] is None
    ambiguous = ApiContextService().extract_travel_info("Paris or Rome for 3 days")
    assert ambiguous["origin"] is None and ambiguous["destination"] is None
    assert ApiContextService().extract_travel_info("Plan 3 days in Cambridge")["origin"] is None


@pytest.mark.parametrize(
    "resource,message",
    [
        ("flights", "Flights from Berlin to Paris on 2030-04-10"),
        ("hotels", "Hotels in Paris on 2030-04-10 to 2030-04-12 for 2 guests"),
    ],
)
@pytest.mark.parametrize("records", [None, [], [{}], [{"source": "static_fallback"}]])
def test_direct_unavailable_or_malformed_results_never_create_inventory(monkeypatch, resource, message, records):
    providers = Providers(flights=records, hotels=records)
    install_providers(monkeypatch, providers)
    result = asyncio.run(model.generate_travel_response(ChatRequest(message=message)))
    section = getattr(result.dashboard_payload, resource)
    assert section.data == [] and section.status == section.source == "unavailable"
    assert "unavailable" in result.assistant_message
    assert len(providers.calls) == 1 and providers.calls[0][0] == resource
    assert not result.adapter_loaded
    assert result.dashboard_payload.budget_breakdown.remaining_budget is None


@pytest.mark.parametrize(
    "resource,message",
    [
        ("flights", "Flights from Berlin to Paris on 2030-04-10"),
        ("hotels", "Hotels in Paris on 2030-04-10 to 2030-04-12 for 2 guests"),
    ],
)
def test_direct_provider_records_are_preserved_and_fetched_once(monkeypatch, resource, message):
    providers = Providers([FLIGHT], [HOTEL])
    install_providers(monkeypatch, providers)
    result = asyncio.run(model.generate_travel_response(ChatRequest(message=message, model_variant="base")))
    section = getattr(result.dashboard_payload, resource)
    assert section.source == "live_api" and section.status == "available"
    record = section.data[0]
    assert (record.price if resource == "flights" else record.price_per_night) == ("EUR 214" if resource == "flights" else 92)
    assert len(providers.calls) == 1 and providers.calls[0][0] == resource
    if resource == "flights":
        assert providers.calls[0][2]["departure_date"] == "2030-04-10"
        assert providers.calls[0][2]["return_date"] is None
    assert result.selected_model == "base"


def test_date_free_itinerary_skips_quotes_without_inventing_dates_or_guests(monkeypatch):
    providers = Providers([FLIGHT], [HOTEL])
    install_providers(monkeypatch, providers)
    context = asyncio.run(api_context_service.build_api_context_from_message("Plan 3 days in Paris", {}))
    assert {call[0] for call in providers.calls} == {"weather", "events"}
    assert context["flights"] == context["hotels"] == []
    assert context["travel_info"]["departure_date"] is None
    assert context["travel_info"]["guests"] is None


@pytest.mark.parametrize("budget", [None, 0, "budget"])
def test_unknown_and_zero_budget_are_not_replaced_with_500(budget):
    result = calculate_budget_breakdown({"intent": "flight_search", "trip_summary": {"budget": budget, "currency": "EUR"}})
    assert result["remaining_budget"] is None
    assert result["within_budget"] is None
    assert result["transport"] is None


def test_explicit_zero_budget_is_kept_when_a_verified_fare_is_known():
    result = calculate_budget_breakdown({"intent": "flight_search", "trip_summary": {"budget": 0, "currency": "EUR"}, "flights": {"data": [{"price": 50}], "source": "live_api"}})
    assert result["remaining_budget"] == -50
    assert result["within_budget"] is False


def test_client_claimed_live_records_are_not_inventory_evidence(monkeypatch):
    providers = Providers()
    install_providers(monkeypatch, providers)
    request = ChatRequest(message="Flights from Berlin to Paris on 2030-04-10", api_context={"flights": [FLIGHT], "flight_source": "live_api"})
    result = asyncio.run(model.generate_travel_response(request))
    assert result.dashboard_payload.flights.data == []
    assert result.dashboard_payload.flights.source == "unavailable"
    assert providers.calls == []


@pytest.mark.parametrize("variant", ["base", "fine_tuned"])
def test_model_inventory_and_summary_defaults_cannot_escape_evidence_boundary(monkeypatch, variant):
    providers = Providers()
    install_providers(monkeypatch, providers)
    monkeypatch.setattr(model, "_get_model", lambda *args: (object(), object()))
    output = {
        "assistant_message": "Book Hotel Europa for EUR 25 and Emirates EK-2026.",
        "trip_summary": {"origin": "Invented", "destination": "Invented", "budget": 500},
        "hotels": [{"name": "Hotel Europa", "price_per_night": 25}],
        "flights": [{"airline": "Emirates", "flight_number": "EK-2026", "price": "EUR 250"}],
        "itinerary": [{"day": day, "time": slot, "activity": f"Walk {day} {slot}", "budget_eur": 0} for day in range(1, 4) for slot in ("Morning", "Afternoon", "Evening")],
        "food_recommendations": [],
    }
    monkeypatch.setattr(model, "generate_text", lambda *args: json.dumps(output))
    result = asyncio.run(model.generate_travel_response(ChatRequest(message=FULL_TRIP.replace(" with EUR 600", ""), model_variant=variant)))
    assert result.selected_model == variant
    assert result.dashboard_payload.flights.data == result.dashboard_payload.hotels.data == []
    assert result.dashboard_payload.trip_summary.origin == "Berlin"
    assert result.dashboard_payload.trip_summary.destination == "Paris"
    assert result.dashboard_payload.trip_summary.budget is None
    assert result.dashboard_payload.budget_breakdown.within_budget is None
    assert "Hotel Europa" not in result.assistant_message and "EK-2026" not in result.assistant_message
    assert {call[0] for call in providers.calls} == {"weather", "flights", "hotels", "events"}


def test_final_evidence_boundary_removes_legacy_aliases_and_preserves_valid_records():
    payload = {"flights": {"data": [{"flight_number": "FAKE"}]}, "stay_recommendations": [{"name": "Fake"}]}
    context = {"flights": [FLIGHT], "hotels": [HOTEL], "flight_source": "live_api", "hotel_source": "live_api"}
    result = apply_inventory_evidence(payload, context)
    assert result["flights"]["data"][0]["flight_number"] == "PA123"
    assert result["stay_recommendations"][0]["name"] == "Provider Hotel"


def test_model_configuration_diagnostics_exclude_credentials():
    config = replace(AdapterConfig.from_env(), hf_token="diagnostic-secret-sentinel")
    assert "diagnostic-secret-sentinel" not in repr(config)
    assert "hf_token" not in repr(config)


def test_explicit_euro_symbol_budget_and_return_only_date_are_preserved():
    service = ApiContextService()
    info = service.extract_travel_info("Plan 3 days in Paris under \u20ac450")
    assert info["budget"] == 450 and info["currency"] == "EUR"
    info = service.extract_travel_info("Flights from Berlin to Paris return on 2030-04-12")
    assert info["departure_date"] is None and info["return_date"] == "2030-04-12"


@pytest.mark.parametrize(
    "message,intent",
    [
        ("What is the weather in Paris today?", "weather_query"),
        ("What can I do in Porto when it rains?", "events_search"),
        ("A weekend by train", None),
        ("Is it hot in Rome?", "weather_query"),
        ("Three days in Rome with museums", "itinerary_generation"),
        ("Plan 3 days in Rome with a cheap hotel, check the weather", "itinerary_generation"),
        ("Hotel in Prague for next weekend", "hotel_search"),
        ("Where to stay in Rome?", "hotel_search"),
        ("3-day forecast for Oslo", "weather_query"),
        ("Do I need a visa for Japan?", None),
    ],
)
def test_the_request_is_read_from_whole_words(message, intent):
    assert travel_intent(message) == intent


class Finder:
    def __init__(self, **found: Resolution) -> None:
        self.found, self.asked = found, []

    async def resolve(self, name: str, **_: object) -> Resolution:
        self.asked.append(name)
        return self.found.get(name, Resolution(status="not_found"))


def test_a_city_outside_the_short_list_is_looked_up_and_never_guessed(monkeypatch):
    oslo, cambridge = (Place(name=name, country=code, region=region, latitude=1, longitude=1) for name, code, region in (("Oslo", "NO", None), ("Cambridge", "GB", "England")))
    finder = Finder(
        Oslo=Resolution(status="resolved", place=oslo),
        Japan=Resolution(status="country", country="JP"),
        Cambridge=Resolution(status="ambiguous", options=[cambridge, cambridge.model_copy(update={"country": "US", "region": "Massachusetts"})]),
    )
    monkeypatch.setattr("backend.app.services.api_context_service.location_service", finder)
    providers = Providers()
    install_providers(monkeypatch, providers)

    def say(message: str) -> str:
        return asyncio.run(model.generate_travel_response(ChatRequest(message=message))).assistant_message

    assert say("What is the weather in Oslo right now?") == "Current weather information for Oslo, Norway is unavailable."
    assert providers.calls[0][1] == ("Oslo, Norway",)
    assert "Cambridge, England, United Kingdom or Cambridge, Massachusetts" in say("Plan 3 days in Cambridge")
    assert say("Plan 5 days in Japan") == "Please provide a city in Japan."
    assert "on the map" in say("Plan 3 days in Nowhereville")
    finder.asked.clear()
    assert "embassy" in say("Do I need a visa for Japan with a German passport?")
    assert "on the map" in say("Plan a 3-day trip to Paris or Rome")
    assert finder.asked == []


def test_weather_that_was_fetched_late_is_shown(monkeypatch):
    async def weather(*_: object) -> WeatherInfo:
        return WeatherInfo(location="Porto", temperature=9.4, description="Rain", humidity=80, wind_speed=3, country="PT")

    monkeypatch.setattr("backend.app.services.weather_service.WeatherService.get_current_weather", weather)
    answer = asyncio.run(model._build_direct_weather_response(ChatRequest(message="Rain in Porto?"), {"travel_info": {"destination": "Porto"}}))
    assert answer.assistant_message == "Current weather in Porto: 9 °C, Rain."


def test_events_come_only_from_the_provider_and_are_listed_in_the_answer(monkeypatch):
    providers = Providers(hotels=[HOTEL])
    install_providers(monkeypatch, providers)
    monkeypatch.setattr(model, "_get_model", lambda *_: pytest.fail("events must not come from the model"))

    def say(message: str) -> str:
        return asyncio.run(model.generate_travel_response(ChatRequest(message=message))).assistant_message

    assert "no verified events for Porto" in say("What can I do in Porto when it rains?")

    async def events(*_: object) -> list[dict[str, str]]:
        return [{"name": "Fado Night", "date": "2030-04-10", "venue": "Casa"}]

    monkeypatch.setattr(providers, "search_events", events)
    assert say("Concerts in Porto") == "Events in Porto (source: Ticketmaster):\n• Fado Night, 2030-04-10, Casa"
    assert "• Provider Hotel, Paris, 92.0 EUR a night" in say("Hotels in Paris on 2030-04-10 to 2030-04-12 for 2 guests").replace("92 EUR", "92.0 EUR")


def test_the_weather_card_has_the_next_days_and_never_needs_them(monkeypatch):
    from backend.app.features.planner.data import collect

    class Known(Providers):
        async def get_current_weather(self, *args, **kwargs):
            return WeatherInfo(location="Paris", temperature=5.4, description="Light Rain", humidity=80, wind_speed=3.0)

    async def rows(*_: object) -> list[dict[str, object]]:
        return [{"local_date": "2030-04-10", "temperature": 4 + hour, "chance": 0.4, "description": "Light Rain"} for hour in range(8)]

    async def resolve(*_: object, **__: object) -> Resolution:
        return Resolution(status="resolved", place=Place(name="Paris", country="FR", latitude=48.85, longitude=2.35))

    install_providers(monkeypatch, Known())
    monkeypatch.setattr("backend.app.services.location_service.location_service.resolve", resolve)
    monkeypatch.setattr(collect.weather_service, "get_weather_forecast", rows)
    monkeypatch.setattr(collect, "weather_guard", type(collect.weather_guard)(ttl=60, timeout=5))

    def ask():
        return asyncio.run(model.generate_travel_response(ChatRequest(message="Weather in Paris"))).dashboard_payload.weather

    assert [(str(day.date), day.low, day.high, day.rain_chance) for day in ask().forecast] == [("2030-04-10", 4, 11, 40)]

    async def down(*_: object) -> None:
        return None

    monkeypatch.setattr(collect.weather_service, "get_weather_forecast", down)
    monkeypatch.setattr(collect, "weather_guard", type(collect.weather_guard)(ttl=60, timeout=5))
    assert ask().data.temperature == 5.4 and ask().forecast == []
