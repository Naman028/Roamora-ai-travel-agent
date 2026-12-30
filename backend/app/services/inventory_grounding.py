"""Flight/hotel display records come only from server-retrieved evidence."""

from __future__ import annotations

from collections.abc import Mapping

from pydantic import ValidationError

from backend.app.models.chat_models import FlightResult, HotelResult, TripSummary
from backend.app.services.travel_prerequisites import known_city


def inventory_section(context: Mapping[str, object], resource: str) -> dict[str, object]:
    source_key = "flight_source" if resource == "flights" else "hotel_source"
    raw = context.get(resource)
    records: list[dict[str, object]] = []
    if context.get(source_key) == "live_api" and isinstance(raw, list):
        for item in raw:
            try:
                record: FlightResult | HotelResult
                if resource == "flights":
                    record = flight = FlightResult.model_validate(item)
                    if not (flight.flight_number or (known_city(flight.origin) and known_city(flight.destination))):
                        continue
                else:
                    record = hotel = HotelResult.model_validate(item)
                    if not hotel.name or not hotel.name.strip():
                        continue
            except ValidationError:
                continue
            if record.source in {"static_fallback", "model_generated", "provided_context", "mock"}:
                continue
            records.append(record.model_dump(exclude_none=True))
    return {"data": records, "source": "live_api" if records else "unavailable", "status": "available" if records else "unavailable"}


def apply_inventory_evidence(payload: dict, context: Mapping[str, object]) -> dict:
    for resource in ("flights", "hotels"):
        payload[resource] = inventory_section(context, resource)
    # Legacy display aliases must not restore inventory excluded by the boundary.
    payload["stay_recommendations"] = payload["hotels"]["data"]
    payload["flight"] = None
    grounding = payload.get("api_grounding")
    if not isinstance(grounding, dict):
        grounding = {}
    used = [value for value in grounding.get("used_api", []) if isinstance(value, str) and value not in {"flights", "hotels"}]
    missing = [value for value in grounding.get("missing_api", []) if isinstance(value, str) and value not in {"flights", "hotels"}]
    for resource in ("flights", "hotels"):
        intent = payload.get("intent", "itinerary_generation")
        if intent == "itinerary_generation" or intent == {"flights": "flight_search", "hotels": "hotel_search"}[resource]:
            (used if payload[resource]["data"] else missing).append(resource)
    grounding.update(used_api=list(dict.fromkeys(used)), missing_api=list(dict.fromkeys(missing)))
    warnings = grounding.get("warnings", [])
    supplied_warnings = context.get("warnings", [])
    if isinstance(warnings, list) and isinstance(supplied_warnings, list):
        grounding["warnings"] = list(dict.fromkeys(value for value in warnings + supplied_warnings if isinstance(value, str)))
    payload["api_grounding"] = grounding
    return payload


def grounded_trip_summary(info: Mapping[str, object]) -> dict[str, object]:
    summary = TripSummary.model_validate(
        {
            "origin": info.get("origin") if known_city(info.get("origin")) else None,
            "destination": info.get("destination") if known_city(info.get("destination")) else None,
            "duration_days": info.get("duration_days"),
            "budget": info.get("budget"),
            "travelers": info.get("guests"),
            "currency": info.get("currency"),
            "source": "backend_extraction",
        }
    )
    return summary.model_dump()
