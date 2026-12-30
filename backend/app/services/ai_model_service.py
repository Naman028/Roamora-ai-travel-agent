from __future__ import annotations

import asyncio
import gc
import json
import logging
import os
import re
import sys
from dataclasses import dataclass
from dataclasses import replace
from pathlib import Path
from threading import Lock
from typing import Any, Optional

MOCK_MODEL = os.getenv("WANDERLY_MOCK_MODEL", "false").lower() == "true"

from backend.app.models.chat_models import (
    ChatRequest,
    ChatResponse,
    DashboardPayload,
    ModelVariant,
    WeatherInfo,
)
from backend.app.core.observability import log_operation_failure
from backend.app.services.inference_scheduler import ensure_inference_active
from backend.app.services.budget_service import calculate_budget_breakdown
from backend.app.services.inventory_grounding import apply_inventory_evidence, grounded_trip_summary, inventory_section
from backend.app.services.travel_prerequisites import missing_prerequisites, other_question, travel_intent
from backend.app.core.security import is_production_environment
from backend.app.core.api_errors import ApiContractException
from backend.app.services.hotel_service import HotelService

# Global hotel service instance
hotel_service = HotelService()


logger = logging.getLogger("wanderly.model")
BACKEND_ROOT = Path(__file__).resolve().parents[2]
FINE_TUNING_SCRIPTS = BACKEND_ROOT / "fine_tuning" / "scripts"
if str(FINE_TUNING_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(FINE_TUNING_SCRIPTS))

from adapter_loader import (  # noqa: E402
    AdapterConfig,
    generate_text,
    load_base_model_and_adapter,
    load_base_model_only,
)
from json_guardrail import (  # noqa: E402
    enforce_api_context_truth,
)


@dataclass
class LoadedModel:
    variant: ModelVariant
    tokenizer: Any
    model: Any


_loaded_model: LoadedModel | None = None
_model_lock = Lock()

# ── Token budget constants ────────────────────────────────────────────────────
DEFAULT_MAX_NEW_TOKENS = 800
MIN_MAX_NEW_TOKENS = 384
MAX_ALLOWED_NEW_TOKENS = 1800


def infer_duration_days(message: str) -> int | None:
    """Extract trip duration (days) from the user message, or return None."""
    match = re.search(r"\b(\d+)\s*[- ]?\s*day\b", message.lower())
    if match:
        try:
            return int(match.group(1))
        except ValueError:
            return None

    word_match = re.search(
        r"\b(one|two|three|four|five|six|seven|eight|nine|ten)\s*[- ]?\s*day\b",
        message.lower(),
    )
    if not word_match:
        return None
    return {
        "one": 1,
        "two": 2,
        "three": 3,
        "four": 4,
        "five": 5,
        "six": 6,
        "seven": 7,
        "eight": 8,
        "nine": 9,
        "ten": 10,
    }[word_match.group(1)]


def safe_max_new_tokens(value: int | None, message: str = "") -> int:
    """Return a clamped token budget: duration-aware default when value is None."""
    if value is None:
        duration = infer_duration_days(message)
        if duration:
            return min(MAX_ALLOWED_NEW_TOKENS, 350 + (duration * 120))
        return 650

    try:
        value = int(value)
    except (TypeError, ValueError):
        return DEFAULT_MAX_NEW_TOKENS

    return max(MIN_MAX_NEW_TOKENS, min(value, MAX_ALLOWED_NEW_TOKENS))


def preload_model(model_variant: ModelVariant = "fine_tuned") -> None:
    config = AdapterConfig.from_env()
    logger.info("Preloading model variant=%s", model_variant)
    _get_model(model_variant, config)


def unload_models() -> None:
    _unload_current_model()


async def ensure_flights_for_route(payload: dict, api_context: dict, origin: Optional[str], destination: Optional[str]) -> dict:
    """Use existing provider evidence; never fetch again or invent route options."""
    payload["flights"] = inventory_section(api_context, "flights")
    return payload


def _build_intent_aware_mock_response(request: ChatRequest, api_context: dict[str, Any]) -> ChatResponse:
    """Build intent-aware mock response that matches expected structure."""
    # Detect intent from message
    message_lower = request.message.lower()
    
    # Itinerary keywords (highest priority)
    itinerary_keywords = ["plan", "itinerary", "trip", "day", "days", "budget trip", "travel plan", "schedule", "route", "vacation", "weekend trip"]
    
    # Weather intent detection
    weather_keywords = ["weather", "temperature", "rain", "sunny", "cloudy", "forecast"]
    if any(keyword in message_lower for keyword in weather_keywords):
        return ChatResponse(
            session_id=request.session_id,
            selected_model=request.model_variant,
            adapter_loaded=False,  # Always false in mock mode
            parse_success=True,
            fallback_used=False,
            retry_used=False,
            assistant_message="Here is the current weather information for your requested location.",
            dashboard_payload={
                "schema_version": "travel_dashboard_v1",
                "intent": "weather_query",
                "weather": {
                    "data": {
                        "location": "Stuttgart",
                        "temperature": 22.5,
                        "condition": "partly_cloudy",
                        "humidity": 65,
                        "wind_speed": 12.3
                    },
                    "source": "mock_api",
                    "status": "available"
                },
                "flights": {"data": [], "source": "mock_api", "status": "unavailable"},
                "hotels": {"data": [], "source": "mock_api", "status": "unavailable"},
                "local_events": {"data": [], "source": "mock_api", "status": "unavailable"},
                "food_recommendations": [],
                "itinerary": [],
                "budget_breakdown": {
                    "currency": "EUR",
                    "transport": 0,
                    "food": 0,
                    "activities": 0,
                    "accommodation": 0,
                    "intercity_transport": 0,
                    "total_known_cost": 0,
                    "total": 0,
                    "remaining_budget": 0,
                    "within_budget": True,
                    "note": None,
                    "source": "empty_budget"
                },
                "dashboard_actions": ["show_weather"],
                "assistant_message_source": "mock_model",
                "api_grounding": {
                    "used_api": ["weather"],
                    "missing_api": ["flights", "hotels", "events"],
                    "warnings": []
                }
            }
        )
    
    # Itinerary intent detection (highest priority)
    if any(keyword in message_lower for keyword in itinerary_keywords):
        # Create mock itinerary response
        mock_response = ChatResponse(
            session_id=request.session_id,
            selected_model=request.model_variant,
            adapter_loaded=False,  # Always false in mock mode
            parse_success=True,
            fallback_used=False,
            retry_used=False,
            assistant_message="Here is your travel itinerary for the requested trip.",
            dashboard_payload={
                "schema_version": "travel_dashboard_v1",
                "intent": "itinerary_generation",
                "trip_summary": {
                    "destination": "Heidelberg",
                    "duration_days": 3,
                    "travelers": "solo",
                    "budget": "budget",
                    "origin": "Stuttgart",
                    "currency": "EUR",
                    "source": "backend_extraction"
                },
                "weather": {"data": None, "source": "mock_api", "status": "unavailable"},
                "flights": {"data": [], "source": "mock_api", "status": "unavailable"},
                "hotels": {"data": [], "source": "mock_api", "status": "unavailable"},
                "local_events": {"data": [], "source": "mock_api", "status": "unavailable"},
                "food_recommendations": [
                    {"name": "Local Restaurant", "price_range": "moderate"},
                    {"name": "Traditional Café", "price_range": "low"}
                ],
                "itinerary": [
                    {"day": 1, "time": "Morning", "activity": "Arrival in Heidelberg", "budget_eur": 50},
                    {"day": 1, "time": "Afternoon", "activity": "City exploration", "budget_eur": 25}
                ],
                "budget_breakdown": {},
                "dashboard_actions": ["show_trip_summary", "show_itinerary", "show_budget"],
                "assistant_message_source": "mock_model",
                "api_grounding": {
                    "used_api": [],
                    "missing_api": ["weather", "flights", "hotels", "events"],
                    "warnings": []
                }
            }
        )
        
        # Apply budget calculation for mock itinerary response
        mock_dashboard = mock_response.dashboard_payload.model_dump()
        mock_dashboard["budget_breakdown"] = calculate_budget_breakdown(mock_dashboard)
        mock_response.dashboard_payload = DashboardPayload.model_validate(mock_dashboard)
        
        return mock_response
    
    # Flight intent detection (lower priority - explicit flight words only)
    flight_keywords = ["flight", "fly", "airplane", "airport", "airfare", "ticket", "plane"]
    if any(keyword in message_lower for keyword in flight_keywords) and not any(keyword in message_lower for keyword in itinerary_keywords):
        return ChatResponse(
            session_id=request.session_id,
            selected_model=request.model_variant,
            adapter_loaded=False,
            parse_success=True,
            fallback_used=False,
            retry_used=False,
            assistant_message="Here are the available flight options for your requested route.",
            dashboard_payload={
                "schema_version": "travel_dashboard_v1",
                "intent": "flight_search",
                "weather": {"data": None, "source": "mock_api", "status": "unavailable"},
                "flights": {
                    "data": [
                        {
                            "origin": "Berlin",
                            "destination": "Munich",
                            "departure_date": "11/05/2026",
                            "return_date": "12/05/2026",
                            "price": "EUR 250-350",
                            "airline": "Emirates Airline",
                            "flight_number": "EK-2026"
                        },
                        {
                            "origin": "Berlin",
                            "destination": "Munich",
                            "departure_date": "11/05/2026",
                            "return_date": "12/05/2026",
                            "price": "EUR 180-260",
                            "airline": "Lufthansa",
                            "flight_number": "LH-2031"
                        },
                        {
                            "origin": "Berlin",
                            "destination": "Munich",
                            "departure_date": "11/05/2026",
                            "return_date": "12/05/2026",
                            "price": "EUR 120-200",
                            "airline": "Eurowings",
                            "flight_number": "EW-4512"
                        }
                    ],
                    "source": "mock_api",
                    "status": "available"
                },
                "hotels": {"data": [], "source": "mock_api", "status": "unavailable"},
                "local_events": {"data": [], "source": "mock_api", "status": "unavailable"},
                "food_recommendations": [],
                "itinerary": [],
                "budget_breakdown": {
                    "currency": "EUR",
                    "transport": 0,
                    "food": 0,
                    "activities": 0,
                    "accommodation": 0,
                    "intercity_transport": 0,
                    "total_known_cost": 0,
                    "total": 0,
                    "remaining_budget": 0,
                    "within_budget": True,
                    "note": None,
                    "source": "empty_budget"
                },
                "dashboard_actions": ["show_flights"],
                "assistant_message_source": "mock_model",
                "api_grounding": {
                    "used_api": ["flights"],
                    "missing_api": ["weather", "hotels", "events"],
                    "warnings": []
                }
            }
        )
    
    # Hotel intent detection
    hotel_keywords = ["hotel", "stay", "accommodation", "room", "heidelberg"]
    if any(keyword in message_lower for keyword in hotel_keywords):
        return ChatResponse(
            session_id=request.session_id,
            selected_model=request.model_variant,
            adapter_loaded=False,
            parse_success=True,
            fallback_used=False,
            retry_used=False,
            assistant_message="Here are the available hotel options for your requested destination.",
            dashboard_payload={
                "schema_version": "travel_dashboard_v1",
                "intent": "hotel_search",
                "weather": {"data": None, "source": "mock_api", "status": "unavailable"},
                "flights": {"data": [], "source": "mock_api", "status": "unavailable"},
                "hotels": {
                    "data": [
                        {
                            "name": "Hotel Heidelberg",
                            "location": "Heidelberg",
                            "price_range": "moderate",
                            "rating": 4.2
                        }
                    ],
                    "source": "mock_api",
                    "status": "available"
                },
                "local_events": {"data": [], "source": "mock_api", "status": "unavailable"},
                "food_recommendations": [],
                "itinerary": [],
                "budget_breakdown": {
                    "currency": "EUR",
                    "transport": 0,
                    "food": 0,
                    "activities": 0,
                    "accommodation": 0,
                    "intercity_transport": 0,
                    "total_known_cost": 0,
                    "total": 0,
                    "remaining_budget": 0,
                    "within_budget": True,
                    "note": None,
                    "source": "empty_budget"
                },
                "dashboard_actions": ["show_hotels"],
                "assistant_message_source": "mock_model",
                "api_grounding": {
                    "used_api": ["hotels"],
                    "missing_api": ["weather", "flights", "events"],
                    "warnings": []
                }
            }
        )
    
    # Default: itinerary generation
    travel_info = api_context.get("travel_info", {})
    destination = travel_info.get("destination", "Unknown")
    duration = travel_info.get("duration_days", 2)
    budget = travel_info.get("budget", "budget")
    origin = travel_info.get("origin", "Berlin")
    
    # Build descriptive message
    if origin != "Berlin":
        travel_desc = f"{duration}-day trip from {origin} to {destination}"
    else:
        travel_desc = f"{duration}-day trip to {destination}"
    
    return ChatResponse(
        session_id=request.session_id,
        selected_model=request.model_variant,
        adapter_loaded=False,  # Always false in mock mode
        parse_success=True,
        fallback_used=False,
        retry_used=False,
        assistant_message=f"Mock response: API context orchestration completed successfully for {travel_desc}.",
        dashboard_payload={
            "schema_version": "travel_dashboard_v1",
            "intent": "itinerary_generation",
            "trip_summary": {
                "destination": destination,
                "duration_days": duration,
                "travelers": "solo",
                "budget": budget,
                "origin": origin,
                "currency": "EUR",
                "source": "backend_extraction"
            },
            "weather": {
                "data": api_context.get("weather"),
                "source": "mock_api",
                "status": "unavailable"
            },
            "flights": {
                "data": api_context.get("flights", []),
                "source": "mock_api",
                "status": "unavailable"
            },
            "hotels": {
                "data": api_context.get("hotels", []),
                "source": "mock_api",
                "status": "unavailable"
            },
            "local_events": {
                "data": api_context.get("local_events", []),
                "source": "mock_api",
                "status": "unavailable"
            },
            "food_recommendations": [
                {"name": "Local Restaurant", "price_range": "moderate"},
                {"name": "Traditional Café", "price_range": "low"}
            ],
            "itinerary": [
                {"day": 1, "time": "Morning", "activity": "City tour", "budget_eur": 50},
                {"day": 1, "time": "Afternoon", "activity": "Museum visit", "budget_eur": 25}
            ],
            "budget_breakdown": {
                "currency": "EUR",
                "transport": 100,
                "food": 150,
                "activities": 75,
                "total": 325
            },
            "dashboard_actions": ["show_trip_summary", "show_itinerary", "show_budget"],
            "itinerary_source": "mock_model",
            "assistant_message_source": "mock_model",
            "api_grounding": {
                "used_api": [],
                "missing_api": ["weather", "flights", "hotels", "events"],
                "warnings": []
            }
        }
    )


async def generate_travel_response(request: ChatRequest) -> ChatResponse:
    logger.info("[GTR START] generate_travel_response entered")

    selected_model = request.model_variant or getattr(request, "selected_model", None) or "base"
    adapter_loaded = selected_model == "fine_tuned"

    backend_intent = detect_user_intent(request.message)
    logger.info("[BACKEND INTENT] %s", backend_intent)

    from backend.app.services.api_context_service import api_context_service

    if MOCK_MODEL and is_production_environment():
        raise ApiContractException(status_code=503, code="MOCK_MODE_DISABLED",
                                   message="Demo model responses are unavailable in production.", retryable=False)
    requested_info = api_context_service.request_travel_info(request.message, request.api_context)
    if not MOCK_MODEL:
        if other_question(request.message):
            return _build_clarification_response(request, requested_info, OTHER_QUESTION)
        await api_context_service.find_destination(request.message, requested_info)
        request = request.model_copy(update={"api_context": {**request.api_context, "travel_info": requested_info}})
    missing = missing_prerequisites(requested_info, backend_intent)
    if missing and not MOCK_MODEL:
        return _build_clarification_response(request, requested_info, missing)

    enriched_api_context = await api_context_service.build_api_context_from_message(
        request.message,
        request.api_context
    )

    logger.info(
        "[API CONTEXT READY] used=%s missing=%s",
        enriched_api_context.get("used_apis", []),
        enriched_api_context.get("missing_apis", []),
    )

    # Direct responses: do not load model
    if backend_intent == "weather_query":
        logger.info("[WEATHER DIRECT RESPONSE] Bypassing model")
        return await _build_direct_weather_response(request, enriched_api_context)

    if backend_intent == "flight_search":
        logger.info("[FLIGHT DIRECT RESPONSE] Bypassing model")
        return await _build_direct_flight_response(request, enriched_api_context)

    if backend_intent == "hotel_search":
        logger.info("[HOTEL DIRECT RESPONSE] Bypassing model")
        return await _build_direct_hotel_response(request, enriched_api_context)

    if backend_intent == "events_search" and not MOCK_MODEL:
        return _build_direct_events_response(request, enriched_api_context)

    if MOCK_MODEL:
        logger.info("[MOCK MODEL RESPONSE]")
        return _build_intent_aware_mock_response(request, enriched_api_context)

    config = AdapterConfig.from_env()

    travel_info = enriched_api_context.get("travel_info", {}) or {}
    duration_days = travel_info.get("duration_days", 3)

    try:
        duration_days_int = int(duration_days)
    except Exception:
        duration_days_int = 3

    generation_tokens = request.max_new_tokens or safe_max_new_tokens(
        request.max_new_tokens,
        request.message
    )

    logger.info("[FINAL GENERATION TOKENS] %s", generation_tokens)

    config = replace(config, model_max_new_tokens=generation_tokens)

    ensure_inference_active()
    tokenizer, model = _get_model(selected_model, config)
    ensure_inference_active()
    prompt = _build_prompt(request.message, enriched_api_context, backend_intent)

    raw_text = ""
    retry_raw_text = None
    retry_used = False
    parse_success = False
    fallback_used = False
    normalized = None

    try:
        logger.info("[MODEL GENERATION START] backend_intent=%s", backend_intent)
        raw_text = generate_text(tokenizer, model, prompt, config) or ""
        ensure_inference_active()

        logger.info("[MODEL OUTPUT LENGTH] %s", len(raw_text))

        parsed = safe_json_loads_from_model(raw_text)
        dashboard_payload = parsed.get("dashboard_payload", parsed)
        dashboard_payload = coerce_model_dashboard_payload(
            dashboard_payload,
            backend_intent,
            enriched_api_context,
        )
        if backend_intent == "itinerary_generation":
            dashboard_payload = normalize_itinerary_slots(
                dashboard_payload,
                duration_days_int,
            )

        # Itinerary essential validation
        if backend_intent == "itinerary_generation":
            if not itinerary_has_required_days(dashboard_payload, duration_days_int):
                raise ValueError("itinerary_missing_required_days")
            
            # Check itinerary is not empty
            itinerary = dashboard_payload.get("itinerary") or []
            if not itinerary:
                raise ValueError("itinerary_empty")

        normalized_dashboard = normalize_model_dashboard_payload(
            dashboard_payload,
            backend_intent,
            enriched_api_context
        )

        normalized = {
            "assistant_message": parsed.get(
                "assistant_message",
                f"Here is a {duration_days_int}-day budget trip plan."
            ),
            "dashboard_payload": normalized_dashboard
        }

        normalized = enforce_api_context_truth(
            normalized,
            enriched_api_context,
            request.message
        )
        normalized["dashboard_payload"] = restore_model_display_sections(
            normalized["dashboard_payload"],
            normalized_dashboard,
        )

        parse_success = True
        fallback_used = False
        retry_used = False

        if backend_intent == "itinerary_generation":
            normalized["dashboard_payload"]["itinerary_source"] = "model_generated"

    except Exception as first_exc:
        logger.error(
            "[MODEL FIRST ATTEMPT FAILED] type=%s",
            type(first_exc).__name__,
        )

        if backend_intent == "itinerary_generation":
            retry_used = True

            retry_destination = travel_info.get("destination") or "the destination"
            retry_route = f"from {travel_info['origin']} to {retry_destination}" if travel_info.get("origin") else f"in {retry_destination}"

            retry_prompt = (
                "Return compact JSON only with itinerary and food_recommendations.\n"
                f"Create exactly {duration_days_int} days {retry_route}; "
                "Morning, Afternoon, Evening for every day. Use unique short activities.\n"
                "Each itinerary item: day, time, activity, budget_eur. Food: at most 3 items.\n"
                f"User request: {request.message}\n"
                'Shape: {"itinerary":[{"day":1,"time":"Morning","activity":"...","budget_eur":0}],'
                '"food_recommendations":[{"name":"...","price_range":"low","type":"food"}]}'
            )

            try:
                logger.info("[MODEL RETRY START]")
                ensure_inference_active()
                retry_raw_text = generate_text(tokenizer, model, retry_prompt, config) or ""
                ensure_inference_active()

                logger.info("[MODEL RETRY OUTPUT LENGTH] %s", len(retry_raw_text))

                retry_parsed = safe_json_loads_from_model(retry_raw_text)
                retry_dashboard_payload = retry_parsed.get("dashboard_payload", retry_parsed)
                retry_dashboard_payload = coerce_model_dashboard_payload(
                    retry_dashboard_payload,
                    backend_intent,
                    enriched_api_context,
                )
                retry_dashboard_payload = normalize_itinerary_slots(
                    retry_dashboard_payload,
                    duration_days_int,
                )

                if not itinerary_has_required_days(retry_dashboard_payload, duration_days_int):
                    raise ValueError("retry_itinerary_missing_required_days")
                
                # Check retry itinerary is not empty
                retry_itinerary = retry_dashboard_payload.get("itinerary") or []
                if not retry_itinerary:
                    raise ValueError("retry_itinerary_empty")

                retry_normalized_dashboard = normalize_model_dashboard_payload(
                    retry_dashboard_payload,
                    backend_intent,
                    enriched_api_context
                )

                normalized = {
                    "assistant_message": retry_parsed.get(
                        "assistant_message",
                        f"Here is a {duration_days_int}-day budget trip plan {retry_route}."
                    ),
                    "dashboard_payload": retry_normalized_dashboard
                }

                normalized = enforce_api_context_truth(
                    normalized,
                    enriched_api_context,
                    request.message
                )
                normalized["dashboard_payload"] = restore_model_display_sections(
                    normalized["dashboard_payload"],
                    retry_normalized_dashboard,
                )

                parse_success = True
                fallback_used = False
                retry_used = True

                normalized["dashboard_payload"]["itinerary_source"] = "model_generated_retry"

            except Exception as retry_exc:
                logger.error(
                    "[MODEL RETRY FAILED] type=%s",
                    type(retry_exc).__name__,
                )

                normalized = await build_static_fallback_from_context(
                    request=request,
                    backend_intent=backend_intent,
                    api_context=enriched_api_context
                )

                parse_success = False
                fallback_used = True
                retry_used = True

                normalized["dashboard_payload"]["intent"] = "itinerary_generation"
                normalized["dashboard_payload"]["itinerary"] = []
                normalized["dashboard_payload"]["food_recommendations"] = []
                normalized["dashboard_payload"]["itinerary_source"] = "model_failed"
                normalized["assistant_message"] = (
                    "The model could not generate a complete valid itinerary. "
                    "Please try again, or ask for fewer days."
                )

        else:
            normalized = await build_static_fallback_from_context(
                request=request,
                backend_intent=backend_intent,
                api_context=enriched_api_context
            )

            parse_success = False
            fallback_used = True
            retry_used = False

    # Final safety guard
    if normalized is None or not isinstance(normalized, dict) or "dashboard_payload" not in normalized:
        logger.error("[NORMALIZED GUARD] normalized missing, building default payload")

        normalized = {
            "assistant_message": "The model could not generate a valid response.",
            "dashboard_payload": build_default_dashboard_payload(backend_intent)
        }

        parse_success = False
        fallback_used = True

    dashboard_payload = normalized["dashboard_payload"]

    # For itinerary_generation:
    # keep model itinerary, inject API sections, calculate budget
    if backend_intent == "itinerary_generation":
        trip_summary = dashboard_payload.get("trip_summary") or {}

        origin = trip_summary.get("origin") or travel_info.get("origin")
        destination = trip_summary.get("destination") or travel_info.get("destination")

        dashboard_payload = merge_live_api_context_into_dashboard(
            dashboard_payload,
            enriched_api_context,
            backend_intent
        )

        dashboard_payload = await ensure_flights_for_route(
            dashboard_payload,
            enriched_api_context,
            origin,
            destination
        )

        dashboard_payload["budget_breakdown"] = calculate_budget_breakdown(dashboard_payload)
        dashboard_payload = update_dashboard_actions_for_available_sections(dashboard_payload)

        if "itinerary_source" not in dashboard_payload:
            dashboard_payload["itinerary_source"] = "model_generated" if parse_success else "model_failed"

        normalized["dashboard_payload"] = dashboard_payload

    logger.info(
        "[GTR RETURN] parse_success=%s fallback_used=%s retry_used=%s",
        parse_success,
        fallback_used,
        retry_used
    )

    dashboard_payload = normalized["dashboard_payload"]
    dashboard_payload["trip_summary"] = grounded_trip_summary(requested_info)
    apply_inventory_evidence(dashboard_payload, enriched_api_context)
    dashboard_payload["budget_breakdown"] = calculate_budget_breakdown(dashboard_payload)
    unavailable = [name for name in ("flights", "hotels") if not dashboard_payload[name]["data"]]
    if unavailable and backend_intent == "itinerary_generation" and parse_success:
        # Do not repeat model prose claiming inventory that the evidence boundary removed.
        normalized["assistant_message"] = "Here is a draft itinerary. Verified " + " and ".join(name.removesuffix("s") for name in unavailable) + " options are unavailable."

    return ChatResponse(
        session_id=request.session_id,
        selected_model=selected_model,
        adapter_loaded=adapter_loaded,
        parse_success=parse_success,
        fallback_used=fallback_used,
        retry_used=retry_used,
        assistant_message=normalized["assistant_message"],
        dashboard_payload=normalized["dashboard_payload"],
    )

def safe_json_loads_from_model(raw_text: str):
    """
    Safely parse JSON from model output.
    Repairs:
    - markdown fences
    - text before JSON
    - trailing accidental quotes
    - trailing commas
    - missing closing braces/brackets
    """
    if not raw_text or not str(raw_text).strip():
        raise ValueError("empty_model_output")

    text = str(raw_text).strip()

    text = text.replace("```json", "").replace("```", "").strip()

    first = text.find("{")
    if first == -1:
        raise ValueError("no_json_object_found")

    text = text[first:].strip()

    while len(text) > 1 and text.endswith('"') and text[-2] in ("}", "]"):
        text = text[:-1].strip()

    text = text.replace(",}", "}").replace(",]", "]")
    text = re.sub(
        r'"([A-Za-z_][A-Za-z0-9_]*)\s+(?=[\[{])',
        r'"\1":',
        text,
    )
    text = re.sub(
        r'"([A-Za-z_][A-Za-z0-9_]*)"\s+(?=[\[{])',
        r'"\1":',
        text,
    )

    def try_load(candidate: str):
        parsed = json.loads(candidate)
        if isinstance(parsed, str):
            parsed = json.loads(parsed)
        return parsed

    try:
        return try_load(text)
    except Exception:
        pass

    stack = []
    in_string = False
    escape = False

    for ch in text:
        if escape:
            escape = False
            continue

        if ch == "\\":
            escape = True
            continue

        if ch == '"':
            in_string = not in_string
            continue

        if in_string:
            continue

        if ch == "{":
            stack.append("}")
        elif ch == "[":
            stack.append("]")
        elif ch in ("}", "]"):
            if stack and stack[-1] == ch:
                stack.pop()

    repaired = text + "".join(reversed(stack))
    repaired = repaired.replace(",}", "}").replace(",]", "]")

    logger.info("[SAFE JSON REPAIR COMPLETED] length=%s", len(repaired))

    try:
        return try_load(repaired)
    except Exception as exc:
        logger.error("[SAFE JSON REPAIR FAILED] type=%s", type(exc).__name__)
        raise ValueError("json_parse_failed") from exc

def extract_live_section(api_context: dict, section: str):
    """Extract live API section from context with multiple key support"""
    # Direct keys
    if section in api_context:
        return api_context[section]
    
    # Suffix keys
    suffix_key = f"{section}_data"
    if suffix_key in api_context:
        return api_context[suffix_key]
    
    # Nested dashboard_payload
    if "dashboard_payload" in api_context:
        dashboard = api_context["dashboard_payload"]
        if section in dashboard:
            if isinstance(dashboard[section], dict) and "data" in dashboard[section]:
                return dashboard[section]["data"]
            return dashboard[section]

    # Nested api_context
    if "api_context" in api_context:
        nested = api_context["api_context"]
        if section in nested:
            return nested[section]

    # Nested data
    if "data" in api_context:
        data = api_context["data"]
        if isinstance(data, dict) and section in data:
            return data[section]

    # Special case for events/local_events
    if section == "events":
        for key in ["local_events", "events_data"]:
            if key in api_context:
                return api_context[key]

    return None


DESTINATION_COORDS = {
    "amsterdam": {"lat": 52.3676, "lng": 4.9041},
    "barcelona": {"lat": 41.3874, "lng": 2.1686},
    "budapest": {"lat": 47.4979, "lng": 19.0402},
    "heidelberg": {"lat": 49.3988, "lng": 8.6724},
    "london": {"lat": 51.5072, "lng": -0.1276},
    "los angeles": {"lat": 34.0522, "lng": -118.2437},
    "marrakech": {"lat": 31.6295, "lng": -7.9811},
    "miami": {"lat": 25.7617, "lng": -80.1918},
    "munich": {"lat": 48.1351, "lng": 11.5820},
    "paris": {"lat": 48.8566, "lng": 2.3522},
    "porto": {"lat": 41.1579, "lng": -8.6291},
    "prague": {"lat": 50.0755, "lng": 14.4378},
    "singapore": {"lat": 1.3521, "lng": 103.8198},
    "vienna": {"lat": 48.2082, "lng": 16.3738},
    "zurich": {"lat": 47.3769, "lng": 8.5417},
}


def _as_model_list(value: Any) -> list:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        if isinstance(value.get("data"), list):
            return value["data"]
        for list_key in ("items", "results", "recommendations", "options"):
            if isinstance(value.get(list_key), list):
                return value[list_key]
        item_keys = {
            "name", "label", "title", "activity", "day", "time", "price",
            "price_range", "lat", "lng", "latitude", "longitude",
        }
        if item_keys.intersection(value.keys()):
            return [value]
        dict_items = [item for item in value.values() if item is not None]
        if dict_items:
            return dict_items
        return [value]
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped or stripped in ("[]", "null"):
            return []
        try:
            parsed = json.loads(stripped)
            return _as_model_list(parsed)
        except Exception:
            return [stripped]
    return [value]


def _normalize_dashboard_action_list(actions: Any) -> list[str]:
    normalized: list[str] = []
    for action in _as_model_list(actions):
        value = None
        if isinstance(action, str):
            value = action
        elif isinstance(action, dict):
            value = action.get("type") or action.get("target") or action.get("label")
        if isinstance(value, str) and value.strip():
            normalized.append(value.strip())
    return list(dict.fromkeys(normalized))


def _normalize_model_api_section(value: Any, source: str = "model_generated") -> dict:
    data = _as_model_list(value)
    return {
        "data": data,
        "source": source,
        "status": "available" if data else "unavailable",
    }


def _normalize_map_data(payload: dict) -> dict:
    map_data = payload.get("map_data")
    if not isinstance(map_data, dict):
        map_data = {}

    markers = _as_model_list(
        map_data.get("markers")
        or map_data.get("places")
        or map_data.get("locations")
    )
    cleaned_markers = []
    for marker in markers:
        if not isinstance(marker, dict):
            continue
        label = marker.get("label") or marker.get("name") or marker.get("title")
        lat = marker.get("lat") or marker.get("latitude")
        lng = marker.get("lng") or marker.get("lon") or marker.get("longitude")
        cleaned = {
            "label": label or "Map point",
            "type": marker.get("type") or "place",
        }
        if lat is not None and lng is not None:
            cleaned["lat"] = lat
            cleaned["lng"] = lng
        cleaned_markers.append(cleaned)

    trip_summary = payload.get("trip_summary") if isinstance(payload.get("trip_summary"), dict) else {}
    destination = str(trip_summary.get("destination") or "").strip()
    coords = DESTINATION_COORDS.get(destination.lower())
    if not cleaned_markers and coords:
        cleaned_markers.append({
            "label": destination,
            "lat": coords["lat"],
            "lng": coords["lng"],
            "type": "destination",
        })

    return {
        "markers": cleaned_markers,
        "route_segments": _as_model_list(map_data.get("route_segments") or map_data.get("routes")),
    }


def coerce_model_dashboard_payload(payload: dict, backend_intent: str, api_context: dict) -> dict:
    """Accept common model output aliases before strict validation/guardrails."""
    if not isinstance(payload, dict):
        payload = {}

    payload = dict(payload)

    trip_summary = payload.get("trip_summary")
    if isinstance(trip_summary, str):
        payload["trip_summary"] = {"summary": trip_summary}
    elif not isinstance(trip_summary, dict):
        payload["trip_summary"] = {}

    for nested_key in (
        "itinerary",
        "food_recommendations",
        "budget_breakdown",
        "dashboard_actions",
        "api_grounding",
        "map_data",
    ):
        if nested_key not in payload and isinstance(payload["trip_summary"], dict):
            nested_value = payload["trip_summary"].pop(nested_key, None)
            if nested_value is not None:
                payload[nested_key] = nested_value

    if "food_recommendations" not in payload:
        payload["food_recommendations"] = (
            payload.get("food")
            or payload.get("local_food")
            or payload.get("restaurants")
            or []
        )
    payload["food_recommendations"] = _as_model_list(payload.get("food_recommendations"))

    payload["itinerary"] = _as_model_list(payload.get("itinerary"))

    if not isinstance(payload.get("budget_breakdown"), dict):
        budget_value = payload.get("budget_breakdown")
        if isinstance(budget_value, str):
            try:
                parsed_budget = json.loads(budget_value)
                payload["budget_breakdown"] = parsed_budget if isinstance(parsed_budget, dict) else {}
            except Exception:
                payload["budget_breakdown"] = {}
        else:
            payload["budget_breakdown"] = {}

    hotel_alias = (
        payload.get("hotels")
        or payload.get("hotel_options")
        or payload.get("stay_recommendations")
        or payload.get("stays")
        or payload.get("hotel")
    )
    hotel_items = _as_model_list(hotel_alias)
    if hotel_items:
        payload["hotels"] = _normalize_model_api_section(hotel_items)
        payload["stay_recommendations"] = hotel_items
    else:
        payload.setdefault("stay_recommendations", [])

    flight_alias = payload.get("flights") or payload.get("flight_options") or payload.get("flight")
    flight_items = _as_model_list(flight_alias)
    if flight_items:
        payload["flights"] = _normalize_model_api_section(flight_items)

    event_alias = payload.get("local_events") or payload.get("events") or payload.get("event_options")
    event_items = _as_model_list(event_alias)
    if event_items:
        payload["local_events"] = _normalize_model_api_section(event_items)

    if "weather" not in payload and "weather_data" in payload:
        payload["weather"] = payload.get("weather_data")

    payload["map_data"] = _normalize_map_data(payload)
    payload["dashboard_actions"] = _normalize_dashboard_action_list(payload.get("dashboard_actions"))
    payload["schema_version"] = "travel_dashboard_v1"
    payload["intent"] = backend_intent

    return payload


def restore_model_display_sections(payload: dict, model_payload: dict) -> dict:
    """Restore non-API display fields that strict API truth normalization may drop."""
    if not isinstance(payload, dict) or not isinstance(model_payload, dict):
        return payload

    model_stays = _as_model_list(model_payload.get("stay_recommendations"))
    if not model_stays and isinstance(model_payload.get("hotels"), dict):
        model_stays = _as_model_list(model_payload["hotels"].get("data"))
    if model_stays and not payload.get("stay_recommendations"):
        payload["stay_recommendations"] = model_stays

    hotels = payload.get("hotels")
    if model_stays and (
        not isinstance(hotels, dict)
        or not hotels.get("data")
        or hotels.get("status") == "unavailable"
    ):
        payload["hotels"] = {
            "data": model_stays,
            "source": "model_generated",
            "status": "available",
        }

    if not payload.get("map_data") or not payload["map_data"].get("markers"):
        payload["map_data"] = _normalize_map_data(model_payload)
    else:
        payload["map_data"] = _normalize_map_data(payload)

    if not isinstance(payload.get("dashboard_actions"), list):
        payload["dashboard_actions"] = []
    return payload


def _weather_sentence(location: str, weather: object) -> str:
    values = weather.model_dump() if hasattr(weather, "model_dump") else weather if isinstance(weather, dict) else {}
    if values.get("temperature") is None or not values.get("description"):
        return f"Here is current weather information for {location}."
    return f"Current weather in {values.get('location') or location}: {round(values['temperature'])} °C, {values['description']}."


async def _forecast(city: str) -> list[dict[str, Any]]:
    """Extra days for the weather card. Without them the answer is still complete, so nothing here may fail or delay it."""
    from backend.app.features.planner.data.collect import forecast
    from backend.app.services.location_service import location_service

    try:
        async with asyncio.timeout(3):
            place = (await location_service.resolve(city)).place
            return [day.model_dump(exclude={"source"}) for _, day in sorted((await forecast(place)).items())] if place else []
    except Exception as exc:
        log_operation_failure(logger, operation="weather_card_forecast", error=exc)
        return []


async def _build_direct_weather_response(request: ChatRequest, enriched_api_context: dict) -> ChatResponse:
    """Build direct weather response bypassing model"""
    logger.info("[BUILD DIRECT WEATHER RESPONSE] Building deterministic weather response")
    logger.info(
        "[DIRECT WEATHER CONTEXT] weather_available=%s",
        bool(extract_live_section(enriched_api_context, "weather")),
    )

    location = (enriched_api_context.get("travel_info") or {}).get("destination") or "requested location"

    logger.info("[DIRECT WEATHER LOCATION] present=%s", bool(location))

    # Extract weather data using robust extractor
    weather_data = extract_live_section(enriched_api_context, "weather")

    # If no weather data, fetch it directly
    if not weather_data:
        try:
            from backend.app.services.weather_service import WeatherService
            weather_service = WeatherService()
            weather_data = await weather_service.get_current_weather(location)
            logger.info("[DIRECT WEATHER FETCHED] available=%s", bool(weather_data))
        except Exception as exc:
            log_operation_failure(
                logger, operation="direct_weather_fetch", error=exc
            )
            weather_data = None

    if isinstance(weather_data, WeatherInfo):
        weather_data = weather_data.model_dump()
    weather_status = "available" if weather_data else "unavailable"
    logger.info("[DIRECT WEATHER DATA] available=%s", bool(weather_data))

    # Build used_apis and warnings
    used_apis = ["weather"] if weather_data else []
    warnings = [] if weather_data else [f"Weather API returned no data for {location}"]

    return ChatResponse(
        session_id=request.session_id,
        selected_model=request.model_variant,
        adapter_loaded=request.model_variant == "fine_tuned",
        parse_success=True,
        fallback_used=False,
        retry_used=False,
        assistant_message=(_weather_sentence(location, weather_data) if weather_data else
                           f"Current weather information for {location} is unavailable."),
        dashboard_payload={
            "schema_version": "travel_dashboard_v1",
            "intent": "weather_query",
            "weather": {
                "data": weather_data,
                "forecast": await _forecast(location) if weather_data else [],
                "source": "live_api",
                "status": weather_status
            },
            "flights": {"data": [], "source": "live_api", "status": "unavailable"},
            "hotels": {"data": [], "source": "live_api", "status": "unavailable"},
            "local_events": {"data": [], "source": "live_api", "status": "unavailable"},
            "food_recommendations": [],
            "itinerary": [],
            "budget_breakdown": {
                "currency": "EUR",
                "transport": 0,
                "food": 0,
                "activities": 0,
                "accommodation": 0,
                "intercity_transport": 0,
                "total_known_cost": 0,
                "total": 0,
                "remaining_budget": 0,
                "within_budget": True,
                "note": None,
                "source": "empty_budget"
            },
            "dashboard_actions": ["show_weather"],
            "api_grounding": {
                "used_api": used_apis,
                "missing_api": [],
                "warnings": warnings
            }
        },
    )


def normalize_model_dashboard_payload(payload: dict, backend_intent: str, api_context: dict) -> dict:
    """Normalize model output to proper schema format"""
    logger.info("[MODEL NORMALIZATION START]")
    payload = coerce_model_dashboard_payload(payload, backend_intent, api_context)
    
    # Ensure payload is a dict
    if not isinstance(payload, dict):
        payload = {}
    
    # Set required fields
    payload["schema_version"] = "travel_dashboard_v1"
    payload["intent"] = backend_intent
    
    # Ensure trip_summary exists and fill from api_context
    if "trip_summary" not in payload or not payload["trip_summary"]:
        payload["trip_summary"] = {}
    
    travel_info = api_context.get("travel_info", {})
    trip_summary = payload["trip_summary"]
    
    # Fill missing trip_summary fields from travel_info
    if "origin" not in trip_summary and "origin" in travel_info:
        trip_summary["origin"] = travel_info["origin"]
    if "destination" not in trip_summary and "destination" in travel_info:
        trip_summary["destination"] = travel_info["destination"]
    if "duration_days" not in trip_summary and "duration_days" in travel_info:
        trip_summary["duration_days"] = travel_info["duration_days"]
    if "budget" not in trip_summary and "budget" in travel_info:
        trip_summary["budget"] = travel_info["budget"]
    
    trip_summary.setdefault("currency", "EUR")
    trip_summary.setdefault("source", "model_generated")
    
    # Normalize weather section
    weather_data = extract_live_section(api_context, "weather")
    if weather_data:
        payload["weather"] = {
            "data": weather_data,
            "source": api_context.get("weather_source", "provided_context"),
            "status": "available"
        }
    else:
        # Convert model weather if present
        model_weather = payload.get("weather")
        if model_weather and isinstance(model_weather, dict) and "data" not in model_weather:
            payload["weather"] = {
                "data": model_weather,
                "source": "live_api",
                "status": "available"
            }
        else:
            payload["weather"] = {
                "data": None,
                "source": "live_api",
                "status": "unavailable"
            }
    
    # Normalize flights section
    # Preserve flights with source information
    if api_context.get("flights"):
        flight_source = api_context.get("flight_source", "live_api")
        payload["flights"] = {
            "data": api_context["flights"],
            "source": flight_source,
            "status": "available"
        }
    flights_data = extract_live_section(api_context, "flights")
    if flights_data:
        payload["flights"] = {
            "data": flights_data,
            "source": "live_api",
            "status": "available"
        }
    else:
        # Convert model flights if present
        model_flights = payload.get("flights")
        if model_flights and isinstance(model_flights, dict) and "data" not in model_flights:
            if model_flights.get("message") or model_flights == {}:
                payload["flights"] = {
                    "data": [],
                    "source": "live_api",
                    "status": "unavailable"
                }
            else:
                payload["flights"] = {
                    "data": model_flights,
                    "source": "live_api",
                    "status": "available"
                }
        else:
            payload["flights"] = {
                "data": [],
                "source": "live_api",
                "status": "unavailable"
            }
    
    # Normalize hotels section
    hotels_data = extract_live_section(api_context, "hotels")
    if hotels_data:
        payload["hotels"] = {
            "data": hotels_data,
            "source": "live_api",
            "status": "available"
        }
    else:
        # Convert model hotels if present
        model_hotels = payload.get("hotels")
        if model_hotels and isinstance(model_hotels, dict) and "data" not in model_hotels:
            if model_hotels.get("message") or model_hotels == {}:
                payload["hotels"] = {
                    "data": [],
                    "source": "live_api",
                    "status": "unavailable"
                }
            else:
                model_hotel_data = _as_model_list(model_hotels)
                payload["hotels"] = {
                    "data": model_hotel_data,
                    "source": "model_generated",
                    "status": "available"
                }
                payload["stay_recommendations"] = model_hotel_data
        else:
            payload["hotels"] = {
                "data": [],
                "source": "live_api",
                "status": "unavailable"
            }
    
    # Normalize local_events section
    events_data = extract_live_section(api_context, "events")
    if events_data:
        payload["local_events"] = {
            "data": events_data,
            "source": api_context.get("event_source", "provided_context"),
            "status": "available"
        }
    else:
        # Convert model events if present
        model_events = payload.get("local_events")
        if model_events and isinstance(model_events, dict) and "data" not in model_events:
            if model_events.get("message") or model_events == {}:
                payload["local_events"] = {
                    "data": [],
                    "source": "live_api",
                    "status": "unavailable"
                }
            else:
                payload["local_events"] = {
                    "data": model_events,
                    "source": "live_api",
                    "status": "available"
                }
        else:
            payload["local_events"] = {
                "data": [],
                "source": "live_api",
                "status": "unavailable"
            }
    
    # Ensure lists
    payload.setdefault("food_recommendations", [])
    if not isinstance(payload["food_recommendations"], list):
        payload["food_recommendations"] = _as_model_list(payload["food_recommendations"])
    
    payload.setdefault("itinerary", [])
    if not isinstance(payload["itinerary"], list):
        payload["itinerary"] = _as_model_list(payload["itinerary"])
    
    # Ensure map_data
    payload["map_data"] = _normalize_map_data(payload)
    
    # Ensure budget_breakdown
    payload.setdefault("budget_breakdown", {
        "currency": "EUR",
        "transport": None,
        "intercity_transport": None,
        "total_known_cost": 0,
        "note": None
    })
    
    # Set dashboard_actions based on intent
    if backend_intent == "weather_query":
        payload["dashboard_actions"] = ["show_weather"]
    elif backend_intent == "flight_search":
        payload["dashboard_actions"] = ["show_flights"]
    elif backend_intent == "hotel_search":
        payload["dashboard_actions"] = ["show_hotels"]
    elif backend_intent == "events_search":
        payload["dashboard_actions"] = ["show_events"]
    elif backend_intent == "itinerary_generation":
        dashboard_actions = _normalize_dashboard_action_list(payload.get("dashboard_actions"))
        for action in ["show_trip_summary", "show_itinerary", "show_budget"]:
            if action not in dashboard_actions:
                dashboard_actions.append(action)
        if payload.get("flights", {}).get("status") == "available":
            dashboard_actions.append("show_flights")
        if payload.get("hotels", {}).get("status") == "available":
            dashboard_actions.append("show_hotels")
        if payload.get("local_events", {}).get("status") == "available":
            dashboard_actions.append("show_events")
        payload["dashboard_actions"] = list(dict.fromkeys(dashboard_actions))
    else:
        payload["dashboard_actions"] = []
    
    # Build api_grounding
    used_apis = []
    if payload.get("weather", {}).get("status") == "available":
        used_apis.append("weather")
    if payload.get("flights", {}).get("status") == "available":
        used_apis.append("flights")
    if payload.get("hotels", {}).get("status") == "available":
        used_apis.append("hotels")
    if payload.get("local_events", {}).get("status") == "available":
        used_apis.append("events")
    
    payload["api_grounding"] = {
        "used_api": used_apis,
        "missing_api": [],
        "warnings": []
    }
    
    logger.info(
        "[MODEL NORMALIZATION VALIDATED] intent=%s action_count=%s",
        payload.get("intent"),
        len(payload.get("dashboard_actions", [])),
    )
    
    return payload


ITINERARY_TIMES = ("Morning", "Afternoon", "Evening")


def normalize_itinerary_slots(payload: dict, duration_days: int) -> dict:
    """Keep exactly one valid Morning/Afternoon/Evening item for each trip day."""
    selected: dict[tuple[int, str], dict] = {}
    for raw_item in payload.get("itinerary") or []:
        if not isinstance(raw_item, dict):
            continue
        try:
            day = int(raw_item.get("day"))
        except (TypeError, ValueError):
            continue
        if not 1 <= day <= duration_days:
            continue

        raw_time = str(raw_item.get("time") or "").lower()
        time_label = next(
            (label for label in ITINERARY_TIMES if label.lower() in raw_time),
            None,
        )
        activity = str(raw_item.get("activity") or "").strip()
        if not time_label or not activity:
            continue

        key = (day, time_label)
        if key not in selected:
            item = dict(raw_item)
            item["day"] = day
            item["time"] = time_label
            item["activity"] = activity
            selected[key] = item

    normalized = dict(payload)
    normalized["itinerary"] = [
        selected[(day, time_label)]
        for day in range(1, duration_days + 1)
        for time_label in ITINERARY_TIMES
        if (day, time_label) in selected
    ]
    return normalized


def itinerary_has_required_days(payload: dict, duration_days: int) -> bool:
    """
    Check if itinerary contains all required days.
    Returns True if all days from 1 to duration_days are present.
    """
    itinerary = payload.get("itinerary") or []
    expected = duration_days * len(ITINERARY_TIMES)
    if len(itinerary) != expected:
        return False
    slots = {
        (int(item["day"]), str(item["time"]))
        for item in itinerary
        if isinstance(item, dict) and item.get("day") is not None and item.get("time")
    }
    return slots == {
        (day, time_label)
        for day in range(1, duration_days + 1)
        for time_label in ITINERARY_TIMES
    }


def update_dashboard_actions_for_available_sections(payload: dict) -> dict:
    """
    Update dashboard_actions based on available API data sections.
    Only adds show_flights, show_hotels, show_events when data is available.
    """
    if not payload or not isinstance(payload, dict):
        return payload

    intent = payload.get("intent")

    if intent != "itinerary_generation":
        return payload

    actions = _normalize_dashboard_action_list(payload.get("dashboard_actions"))
    for action in ["show_trip_summary", "show_itinerary", "show_budget"]:
        if action not in actions:
            actions.append(action)

    flights = payload.get("flights") or {}
    hotels = payload.get("hotels") or {}
    local_events = payload.get("local_events") or {}

    if isinstance(flights, dict) and flights.get("status") == "available" and flights.get("data"):
        actions.append("show_flights")

    if isinstance(hotels, dict) and hotels.get("status") == "available" and hotels.get("data"):
        actions.append("show_hotels")

    if isinstance(local_events, dict) and local_events.get("status") == "available" and local_events.get("data"):
        actions.append("show_events")

    # Remove duplicates while preserving order
    payload["dashboard_actions"] = list(dict.fromkeys(actions))

    return payload


async def _build_direct_hotel_response(request: ChatRequest, enriched_api_context: dict) -> ChatResponse:
    return _build_direct_inventory_response(request, enriched_api_context, "hotels")


OTHER_QUESTION = ("I cannot answer this question here. I can draft a trip, for example “Plan 3 days in Lisbon”, or look up the weather in a city. "
                  "For visas and entry rules, please ask the embassy or the official website of the country.")


def _build_clarification_response(request: ChatRequest, info: dict, missing: list[str] | str) -> ChatResponse:
    message = missing if isinstance(missing, str) else "Please provide " + ", ".join(missing) + "."
    payload = DashboardPayload(intent="clarification", api_grounding={"warnings": [message]}).model_dump()
    # Invalid or missing prerequisites are not turned into asserted trip details.
    safe_info = {key: value for key, value in info.items() if key in {"origin", "destination", "budget", "currency"}}
    payload["trip_summary"] = grounded_trip_summary(safe_info)
    return ChatResponse(session_id=request.session_id, selected_model=request.model_variant,
                        adapter_loaded=False, parse_success=True, fallback_used=False, retry_used=False,
                        assistant_message=message, dashboard_payload=payload)


def _build_direct_inventory_response(request: ChatRequest, context: dict, resource: str) -> ChatResponse:
    info = context.get("travel_info") or {}
    intent = "flight_search" if resource == "flights" else "hotel_search"
    missing = missing_prerequisites(info, intent)
    if missing:
        return _build_clarification_response(request, info, missing)
    payload = DashboardPayload(intent=intent).model_dump()
    payload["trip_summary"] = grounded_trip_summary(info)
    payload[resource] = inventory_section(context, resource)
    available = bool(payload[resource]["data"])
    payload["api_grounding"] = {
        "used_api": [resource] if available else [], "missing_api": [] if available else [resource],
        "warnings": context.get("warnings", []),
    }
    payload["dashboard_actions"] = ["show_" + resource]
    payload["budget_breakdown"] = calculate_budget_breakdown(payload)
    message = ("Here are provider-returned " + resource.removesuffix("s") + " options:" + _lines(payload[resource]["data"]) if available else
               "Verified " + resource.removesuffix("s") + " options are currently unavailable.")
    return ChatResponse(session_id=request.session_id, selected_model=request.model_variant,
                        adapter_loaded=False, parse_success=True, fallback_used=False, retry_used=False,
                        assistant_message=message, dashboard_payload=payload)


def _lines(records: list[dict]) -> str:
    """The first five records as text: the chat has no other place that shows them."""
    lines = []
    for record in records[:5]:
        night, total = record.get("price_per_night"), record.get("price_total")
        amount = night if night is not None else total if total is not None else record.get("price")
        price = None if amount is None else f"{amount} {record.get('currency') or ''}".strip() + (" a night" if night is not None else "")
        title = record.get("name") or " ".join(str(record[key]) for key in ("airline", "flight_number") if record.get(key))
        lines.append("\n• " + ", ".join(str(part) for part in (title, record.get("date"), record.get("venue") or record.get("location"), price) if part))
    return "".join(lines)


def _build_direct_events_response(request: ChatRequest, context: dict) -> ChatResponse:
    """Only events that the provider returned. The model must not invent any."""
    info = context.get("travel_info") or {}
    place, records = info.get("destination"), context.get("local_events") or []
    payload = DashboardPayload(intent="events_search").model_dump()
    payload["trip_summary"] = grounded_trip_summary(info)
    payload["local_events"] = {"data": records, "source": "live_api" if records else "unavailable", "status": "available" if records else "unavailable"}
    payload["api_grounding"] = {"used_api": ["local_events"] if records else [], "missing_api": [] if records else ["local_events"], "warnings": context.get("warnings", [])}
    message = (f"Events in {place} (source: Ticketmaster):" + _lines(records) if records else
               f"I have no verified events for {place} right now. I can draft sights and activities as a trip: try “Plan 2 days in {str(place).partition(',')[0]}”.")
    return ChatResponse(session_id=request.session_id, selected_model=request.model_variant, adapter_loaded=False, parse_success=True, fallback_used=False,
                        retry_used=False, assistant_message=message, dashboard_payload=payload)


async def _build_direct_flight_response(request: ChatRequest, enriched_api_context: dict) -> ChatResponse:
    return _build_direct_inventory_response(request, enriched_api_context, "flights")

async def build_static_fallback_from_context(request: ChatRequest, backend_intent: str, api_context: dict) -> dict:
    """Build static fallback response based on backend intent and API context"""
    travel_info = api_context.get("travel_info", {})
    origin = travel_info.get("origin")
    destination = travel_info.get("destination")
    duration = travel_info.get("duration_days")
    
    if backend_intent == "itinerary_generation":
        # Build static fallback with preserved live API data but empty itinerary
        fallback_payload = {
            "schema_version": "travel_dashboard_v1",
            "intent": "itinerary_generation",
            "trip_summary": {
                "origin": origin,
                "destination": destination,
                "duration_days": duration,
                "budget": travel_info.get("budget"),
                "currency": "EUR",
                "source": "backend_extraction"
            },
            "itinerary": [],  # Empty - model failed, no backend-generated activities
            "food_recommendations": [],  # Empty - model failed
            "budget_breakdown": {
                "currency": "EUR",
                "transport": 0,
                "food": 0,
                "activities": 0,
                "accommodation": 0,
                "intercity_transport": 0,
                "total_known_cost": 0,
                "total": 0,
                "remaining_budget": 0,
                "within_budget": True,
                "note": None,
                "source": "empty_budget"
            },
            "dashboard_actions": ["show_trip_summary", "show_itinerary", "show_budget"],
            "api_grounding": {
                "used_api": api_context.get("used_apis", []),
                "missing_api": [],
                "warnings": ["Model could not generate complete valid itinerary"]
            }
        }
        
        # Merge live API data into fallback
        fallback_payload = merge_live_api_context_into_dashboard(fallback_payload, api_context, backend_intent)
        
        # Ensure flights are always present for itinerary generation
        fallback_payload = await ensure_flights_for_route(
            fallback_payload,
            api_context,
            origin,
            destination
        )
        
        return {
            "assistant_message": "The model could not generate a complete non-repetitive itinerary. Please try again with fewer days .",
            "dashboard_payload": fallback_payload
        }
    elif backend_intent == "weather_query":
        location = "requested location"
        if "stuttgart" in request.message.lower():
            location = "Stuttgart"
        elif "heidelberg" in request.message.lower():
            location = "Heidelberg"
        
        return {
            "assistant_message": f"Here is current weather information for {location}.",
            "dashboard_payload": {
                "schema_version": "travel_dashboard_v1",
                "intent": "weather_query",
                "weather": api_context.get("weather", {"data": None, "source": "live_api", "status": "unavailable"}),
                "flights": {"data": [], "source": "live_api", "status": "unavailable"},
                "hotels": {"data": [], "source": "live_api", "status": "unavailable"},
                "local_events": {"data": [], "source": "live_api", "status": "unavailable"},
                "food_recommendations": [],
                "itinerary": [],
                "budget_breakdown": {
                    "currency": "EUR",
                    "transport": None,
                    "intercity_transport": None,
                    "total_known_cost": 0,
                    "note": None
                },
                "dashboard_actions": ["show_weather"],
                "api_grounding": {
                    "used_api": api_context.get("used_apis", []),
                    "missing_api": [],
                    "warnings": ["Model parsing failed, using static fallback"]
                }
            }
        }
    else:
        # Default fallback
        return {
            "assistant_message": "I encountered an error processing your request.",
            "dashboard_payload": {
                "schema_version": "travel_dashboard_v1",
                "intent": "error",
                "weather": {"data": None, "source": "live_api", "status": "unavailable"},
                "flights": {"data": [], "source": "live_api", "status": "unavailable"},
                "hotels": {"data": [], "source": "live_api", "status": "unavailable"},
                "local_events": {"data": [], "source": "live_api", "status": "unavailable"},
                "food_recommendations": [],
                "itinerary": [],
                "budget_breakdown": {
                    "currency": "EUR",
                    "transport": None,
                    "intercity_transport": None,
                    "total_known_cost": 0,
                    "note": None
                },
                "dashboard_actions": ["show_error"],
                "api_grounding": {
                    "used_api": [],
                    "missing_api": [],
                    "warnings": ["Model parsing failed"]
                }
            }
        }


def build_default_dashboard_payload(backend_intent: str) -> dict:
    """Build default dashboard payload for given intent"""
    if backend_intent == "weather_query":
        return {
            "schema_version": "travel_dashboard_v1",
            "intent": "weather_query",
            "weather": {"data": None, "source": "live_api", "status": "unavailable"},
            "flights": {"data": [], "source": "live_api", "status": "unavailable"},
            "hotels": {"data": [], "source": "live_api", "status": "unavailable"},
            "local_events": {"data": [], "source": "live_api", "status": "unavailable"},
            "food_recommendations": [],
            "itinerary": [],
            "budget_breakdown": {
                "currency": "EUR",
                "transport": None,
                "intercity_transport": None,
                "total_known_cost": 0,
                "note": None
            },
            "dashboard_actions": ["show_weather"],
            "api_grounding": {
                "used_api": [],
                "missing_api": [],
                "warnings": []
            }
        }
    elif backend_intent == "itinerary_generation":
        return {
            "schema_version": "travel_dashboard_v1",
            "intent": "itinerary_generation",
            "trip_summary": {},
            "weather": {"data": None, "source": "live_api", "status": "unavailable"},
            "flights": {"data": [], "source": "live_api", "status": "unavailable"},
            "hotels": {"data": [], "source": "live_api", "status": "unavailable"},
            "local_events": {"data": [], "source": "live_api", "status": "unavailable"},
            "food_recommendations": [],
            "itinerary": [],
            "budget_breakdown": {
                "currency": "EUR",
                "transport": None,
                "intercity_transport": None,
                "total_known_cost": 0,
                "note": None
            },
            "dashboard_actions": ["show_trip_summary", "show_itinerary", "show_budget"],
            "api_grounding": {
                "used_api": [],
                "missing_api": [],
                "warnings": []
            }
        }
    else:
        return {
            "schema_version": "travel_dashboard_v1",
            "intent": "error",
            "weather": {"data": None, "source": "live_api", "status": "unavailable"},
            "flights": {"data": [], "source": "live_api", "status": "unavailable"},
            "hotels": {"data": [], "source": "live_api", "status": "unavailable"},
            "local_events": {"data": [], "source": "live_api", "status": "unavailable"},
            "food_recommendations": [],
            "itinerary": [],
            "budget_breakdown": {
                "currency": "EUR",
                "transport": None,
                "intercity_transport": None,
                "total_known_cost": 0,
                "note": None
            },
            "dashboard_actions": ["show_error"],
            "api_grounding": {
                "used_api": [],
                "missing_api": [],
                "warnings": []
            }
        }


def merge_live_api_context_into_dashboard(payload: dict, api_context: dict, backend_intent: str) -> dict:
    """Merge live API context into dashboard payload"""
    # Weather merge
    weather_data = api_context.get("weather") or api_context.get("weather_data")
    if weather_data:
        payload["weather"] = {
            "data": weather_data,
            "source": "live_api",
            "status": "available"
        }
    else:
        payload["weather"] = {
            "data": None,
            "source": "live_api",
            "status": "unavailable"
        }
    
    # Flights merge
    flights_data = api_context.get("flights") or api_context.get("flight_data")
    if flights_data:
        payload["flights"] = {
            "data": flights_data,
            "source": api_context.get("flight_source", "live_api"),
            "status": "available"
        }
    else:
        payload["flights"] = {
            "data": [],
            "source": "live_api",
            "status": "unavailable"
        }
    
    payload["hotels"] = inventory_section(api_context, "hotels")
    payload["stay_recommendations"] = payload["hotels"]["data"]

    # Events merge
    events_data = api_context.get("local_events") or api_context.get("events") or api_context.get("events_data")
    if events_data:
        payload["local_events"] = {
            "data": events_data,
            "source": "live_api",
            "status": "available"
        }
    else:
        payload["local_events"] = {
            "data": [],
            "source": "live_api",
            "status": "unavailable"
        }
    
    payload["map_data"] = _normalize_map_data(payload)
    return payload


def detect_user_intent(message: str) -> str:
    """The backend decides, not the model."""
    return travel_intent(message) or "itinerary_generation"


def _get_model(variant: ModelVariant, config: AdapterConfig):
    global _loaded_model

    with _model_lock:
        if _loaded_model and _loaded_model.variant == variant:
            logger.info("Reusing already-loaded model variant=%s", variant)
            return _loaded_model.tokenizer, _loaded_model.model

        _unload_current_model()
        if variant == "base":
            logger.info("Loading model variant=base")
            tokenizer, model = load_base_model_only(config)
        else:
            logger.info("Loading model variant=fine_tuned")
            tokenizer, model = load_base_model_and_adapter(config)

        _loaded_model = LoadedModel(variant=variant, tokenizer=tokenizer, model=model)
        logger.info("Loaded model variant=%s", variant)
        return tokenizer, model


def _unload_current_model() -> None:
    global _loaded_model

    if _loaded_model is None:
        return
    logger.info("Unloading model variant=%s", _loaded_model.variant)
    del _loaded_model.model
    del _loaded_model.tokenizer
    _loaded_model = None
    gc.collect()
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except ImportError:
        pass


def _format_api_context_compact(api_context: dict[str, Any], include_event_details: bool = True) -> str:
    """Serialize api_context as a short human-readable string to save tokens."""
    parts: list[str] = []
    for key in ("flights", "hotels"):
        val = api_context.get(key)
        parts.append(f"{key}: {'unavailable' if not val else json.dumps(val, ensure_ascii=False)}")
    local_events = api_context.get("local_events")
    if include_event_details:
        parts.append(
            f"local_events: {'unavailable' if not local_events else json.dumps(local_events, ensure_ascii=False)}"
        )
    else:
        event_count = len(local_events) if isinstance(local_events, list) else 0
        parts.append(f"local_events: {'unavailable' if not event_count else str(event_count) + ' available; backend injects separately'}")
    weather = api_context.get("weather")
    parts.append(f"weather: {'unavailable' if weather is None else json.dumps(weather, ensure_ascii=False)}")
    return " | ".join(parts)


def _build_prompt(message: str, api_context: dict[str, Any], backend_intent: str) -> str:
    api_summary = _format_api_context_compact(
        api_context,
        include_event_details=backend_intent != "itinerary_generation",
    )
    
    # Detect which services are actually available
    has_weather = bool(api_context.get("weather"))
    has_flights = bool(api_context.get("flights"))
    has_hotels = bool(api_context.get("hotels"))
    has_events = bool(api_context.get("local_events"))
    
    # Build intent-aware prompt based on backend intent and available services
    if backend_intent == "weather_query":
        # Weather-only request
        return (
            "You are a weather API response generator. Output ONLY weather data. No other fields.\n"
            f"USER: {message}\n"
            f"DETECTED INTENT: {backend_intent}\n"
            f"LIVE API CONTEXT: {api_summary}\n"
            "IMPORTANT: Use the provided live_api_context. Do not say no live API data was provided if api_context contains data.\n"
            "You must output EXACTLY this JSON structure:\n"
            '{"assistant_message":"Here is the current weather information for your requested location.",'
            '"dashboard_payload":{'
            '"schema_version":"travel_dashboard_v1",'
            f'"intent":"{backend_intent}",'
            '"weather":{...weather_data...},'
            '"flights":{"data":[],"source":"live_api","status":"unavailable"},'
            '"hotels":{"data":[],"source":"live_api","status":"unavailable"},'
            '"local_events":{"data":[],"source":"live_api","status":"unavailable"},'
            '"trip_summary":null,'
            '"food_recommendations":null,'
            '"itinerary":null,'
            '"map_data":null,'
            '"budget_breakdown":null,'
            '"dashboard_actions":["show_weather"],'
            '"api_grounding":{"used_api":["weather"],"missing_api":[],"warnings":[]}'
            "}}\n"
            f"STRICT RULES: No itinerary, no food recommendations, no trip summary, no budget breakdown. ONLY weather data.\n"
            f"Weather data available: {api_summary}\n"
        )
    
    elif has_flights and not has_weather and not has_hotels and not has_events:
        # Flight-only request
        return (
            "You are a flight API response generator. Output ONLY flight data. No other fields.\n"
            f"USER: {message}\n"
            f"APIs: {api_summary}\n"
            "You must output EXACTLY this JSON structure:\n"
            '{"assistant_message":"Here are the available flight options for your requested route.",'
            '"dashboard_payload":{'
            '"schema_version":"travel_dashboard_v1",'
            '"intent":"flight_search",'
            '"weather":{"data":null,"source":"live_api","status":"unavailable"},'
            '"flights":{...flight_data...},'
            '"hotels":{"data":[],"source":"live_api","status":"unavailable"},'
            '"local_events":{"data":[],"source":"live_api","status":"unavailable"},'
            '"trip_summary":null,'
            '"food_recommendations":null,'
            '"itinerary":null,'
            '"map_data":null,'
            '"budget_breakdown":null,'
            '"dashboard_actions":["show_flights"],'
            '"api_grounding":{"used_api":["flights"],"missing_api":[],"warnings":[]}'
            "}}\n"
            f"STRICT RULES: No weather, no hotels, no events, no food recommendations, no trip summary. ONLY flight data.\n"
            f"Flight data available: {api_summary}\n"
        )
    
    elif has_hotels and not has_weather and not has_flights and not has_events:
        # Hotel-only request
        return (
            "You are a hotel API response generator. Output ONLY hotel data. No other fields.\n"
            f"USER: {message}\n"
            f"APIs: {api_summary}\n"
            "You must output EXACTLY this JSON structure:\n"
            '{"assistant_message":"Here are the available hotel options for your requested destination.",'
            '"dashboard_payload":{'
            '"schema_version":"travel_dashboard_v1",'
            '"intent":"hotel_search",'
            '"weather":{"data":null,"source":"live_api","status":"unavailable"},'
            '"flights":{"data":[],"source":"live_api","status":"unavailable"},'
            '"hotels":{...hotel_data...},'
            '"local_events":{"data":[],"source":"live_api","status":"unavailable"},'
            '"trip_summary":null,'
            '"food_recommendations":null,'
            '"itinerary":null,'
            '"map_data":null,'
            '"budget_breakdown":null,'
            '"dashboard_actions":["show_hotels"],'
            '"api_grounding":{"used_api":["hotels"],"missing_api":[],"warnings":[]}'
            "}}\n"
            f"STRICT RULES: No weather, no flights, no events, no food recommendations, no trip summary. ONLY hotel data.\n"
            f"Hotel data available: {api_summary}\n"
        )
    
    elif backend_intent == "itinerary_generation":
        travel_info = api_context.get("travel_info", {})
        duration_days = travel_info.get("duration_days", 3)
        origin = travel_info.get("origin", "Origin")
        destination = travel_info.get("destination", "Destination")
        
        return (
            "Return one compact JSON object only; no markdown or explanation.\n"
            'Use exactly two root keys: "itinerary" and "food_recommendations".\n'
            f"Create {duration_days} days for {origin} to {destination}; exactly Morning, Afternoon, and Evening per day.\n"
            "Use short, unique activities. Prefer landmarks, walks, neighborhoods, culture, and low-cost options.\n"
            "Each itinerary item: day, time, activity, budget_eur.\n"
            "Food: at most 3 concise options with name, price_range, and type.\n"
            "Do not output trip summary, weather, flights, hotels, events, maps, budgets, actions, or API metadata; backend adds them.\n"
            f"User request: {message}\n"
            'Shape: {"itinerary":[{"day":1,"time":"Morning","activity":"...","budget_eur":0}],'
            '"food_recommendations":[{"name":"...","price_range":"low","type":"food"}]}'
        )
    else:
        # Default fallback for other intents
        return (
            "You are a travel assistant. Output a basic response.\n"
            f"USER: {message}\n"
            f"DETECTED INTENT: {backend_intent}\n"
            f"LIVE API CONTEXT: {api_summary}\n"
            "IMPORTANT: Use the provided live_api_context. Do not say no live API data was provided if api_context contains data.\n"
            '{"assistant_message":"Basic travel response.",'
            '"dashboard_payload":{'
            f'"intent":"{backend_intent}",'
            '"weather":{...weather_data_if_available...},'
            '"flights":{...flight_data_if_available...},'
            '"hotels":{...hotel_data_if_available...},'
            '"local_events":{...event_data_if_available...},'
            '"food_recommendations":[],'
            '"itinerary":[],'
            '"budget_breakdown":{"currency":"EUR","transport":null,"food":null,"activities":null,"total":0},'
            '"dashboard_actions":["show_error"],'
            '"api_grounding":{"used_api":[...successful_apis...],"missing_api":[],"warnings":[]}'
            "}}\n"
        )


