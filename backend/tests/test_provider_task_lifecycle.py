from __future__ import annotations

import asyncio
import gc
from collections.abc import Awaitable, Callable

import pytest

from backend.app.services.api_context_service import ApiContextService


class Provider:
    def __init__(self, operation: Callable[[], Awaitable[object]]) -> None:
        self.operation = operation

    async def call(self, *args: object, **kwargs: object) -> object:
        return await self.operation()

    get_current_weather = call
    search_flights = call
    search_hotels = call
    search_events = call


def configured_service(weather: Provider, flights: Provider, hotels: Provider, events: Provider) -> ApiContextService:
    service = ApiContextService()
    service._weather_service = weather
    service._flight_service = flights
    service._hotel_service = hotels
    service._events_service = events
    return service


@pytest.mark.parametrize("sibling_raises", [False, True])
def test_failing_flight_cleans_up_and_observes_all_siblings(sibling_raises: bool) -> None:
    async def scenario() -> None:
        release = asyncio.Event()
        stopped: set[str] = set()
        unobserved: list[dict] = []
        asyncio.get_running_loop().set_exception_handler(lambda loop, context: unobserved.append(context))
        async def weather() -> None:
            return None
        async def flight() -> None:
            raise TimeoutError("fixture flight timeout")
        async def hotel() -> None:
            try:
                await release.wait()
            finally:
                stopped.add("hotel")
        async def events() -> None:
            try:
                if sibling_raises:
                    raise ValueError("fixture event failure")
                await release.wait()
            finally:
                stopped.add("events")
        service = configured_service(Provider(weather), Provider(flight), Provider(hotel), Provider(events))
        try:
            with pytest.raises(TimeoutError, match="fixture flight timeout"):
                await service.build_api_context_from_message("Plan a 3-day trip from Berlin to Paris on 2030-04-10 to 2030-04-12 for 2 guests", {})
            assert stopped == {"hotel", "events"}
            gc.collect()
            await asyncio.sleep(0)
            assert unobserved == []
        finally:
            release.set()
            await asyncio.sleep(0)
    asyncio.run(scenario())


def test_cancelling_enrichment_settles_every_started_provider() -> None:
    async def scenario() -> None:
        started: set[str] = set()
        stopped: set[str] = set()
        all_started = asyncio.Event()
        release = asyncio.Event()
        def provider(name: str) -> Provider:
            async def operation() -> None:
                started.add(name)
                if len(started) == 4:
                    all_started.set()
                try:
                    await release.wait()
                finally:
                    stopped.add(name)
            return Provider(operation)
        service = configured_service(*(provider(name) for name in ("weather", "flight", "hotel", "events")))
        operation = asyncio.create_task(service.build_api_context_from_message("Plan a 3-day trip from Berlin to Paris on 2030-04-10 to 2030-04-12 for 2 guests", {}))
        try:
            await asyncio.wait_for(all_started.wait(), 1)
            operation.cancel()
            with pytest.raises(asyncio.CancelledError):
                await operation
            assert stopped == started
        finally:
            release.set()
            await asyncio.sleep(0)
    asyncio.run(scenario())


def test_successful_parallel_enrichment_keeps_provider_data_and_sources() -> None:
    async def scenario() -> None:
        calls: list[str] = []
        def provider(name: str, value: object) -> Provider:
            async def operation() -> object:
                calls.append(name)
                return value
            return Provider(operation)
        flights = [{"origin": "Berlin", "destination": "Paris", "price": "EUR 120"}]
        hotels = [{"name": "Fixture Hotel", "price_per_night": 70}]
        events = [{"name": "Fixture Event"}]
        weather = {"temperature": 20}
        service = configured_service(provider("weather", weather), provider("flights", flights),
                                     provider("hotels", hotels), provider("local_events", events))
        result = await service.build_api_context_from_message("Plan a 3-day trip from Berlin to Paris on 2030-04-10 to 2030-04-12 for 2 guests", {})
        assert sorted(calls) == ["flights", "hotels", "local_events", "weather"]  # each of them once
        assert result["weather"] == weather
        assert result["flights"] == flights
        assert result["hotels"] == hotels
        assert result["local_events"] == events
        assert result["flight_source"] == result["hotel_source"] == "live_api"
        assert result["missing_apis"] == []
    asyncio.run(scenario())


def test_provider_setup_failure_cleans_up_already_created_tasks() -> None:
    async def scenario() -> None:
        async def unused() -> None:
            await asyncio.Event().wait()
        class InvalidHotelProvider:
            def search_hotels(self, *args: object) -> None:
                raise RuntimeError("fixture provider setup failure")
        service = configured_service(Provider(unused), Provider(unused), Provider(unused), Provider(unused))
        service._hotel_service = InvalidHotelProvider()
        original_tasks = asyncio.all_tasks()
        with pytest.raises(RuntimeError, match="fixture provider setup failure"):
            await service.build_api_context_from_message("Plan a 3-day trip from Berlin to Paris on 2030-04-10 to 2030-04-12 for 2 guests", {})
        assert asyncio.all_tasks() == original_tasks
    asyncio.run(scenario())
