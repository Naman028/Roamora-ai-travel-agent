from __future__ import annotations

import re
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


LanguageCode = Literal["en", "de", "fr", "it", "pt", "hi", "es", "th"]


class ModelIntent(StrEnum):
    PLAN_ITINERARY = "plan_itinerary"
    CLARIFY_REQUEST = "clarify_request"
    SELECT_OPTION = "select_option"
    MODIFY_ITINERARY = "modify_itinerary"
    WEATHER_REQUEST = "weather_request"
    FLIGHT_REQUEST = "flight_request"
    HOTEL_REQUEST = "hotel_request"
    EVENT_REQUEST = "event_request"


class OptionKind(StrEnum):
    POI = "poi"
    FLIGHT = "flight"
    HOTEL = "hotel"
    EVENT = "event"
    WEATHER = "weather"


class ProviderName(StrEnum):
    WEATHER = "weather"
    FLIGHTS = "flights"
    HOTELS = "hotels"
    EVENTS = "events"
    PLACES = "places"


class ProviderState(StrEnum):
    SUCCESS = "success"
    EMPTY = "empty"
    TIMEOUT = "timeout"
    UNAVAILABLE = "unavailable"
    MALFORMED = "malformed"
    NOT_REQUESTED = "not_requested"


class DecisionWarning(StrEnum):
    PROVIDER_DATA_PARTIAL = "provider_data_partial"
    PROVIDER_DATA_UNAVAILABLE = "provider_data_unavailable"
    BUDGET_NOT_VERIFIED = "budget_not_verified"
    ROUTE_NOT_VERIFIED = "route_not_verified"
    AVAILABILITY_NOT_VERIFIED = "availability_not_verified"
    USER_CONSTRAINTS_INCOMPLETE = "user_constraints_incomplete"


class GroundedOption(StrictModel):
    option_id: str = Field(pattern=r"^[a-z][a-z0-9-]{2,95}$")
    kind: OptionKind
    label: str = Field(min_length=1, max_length=160)


class ModelDecisionContext(StrictModel):
    request_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{2,95}$")
    user_message: str = Field(min_length=1, max_length=1000)
    prior_user_messages: list[str] = Field(default_factory=list, max_length=3)
    provider_states: dict[ProviderName, ProviderState]
    available_options: list[GroundedOption] = Field(default_factory=list, max_length=24)

    @model_validator(mode="after")
    def validate_context(self) -> "ModelDecisionContext":
        if set(self.provider_states) != set(ProviderName):
            raise ValueError("context_must_define_every_provider_state")
        option_ids = [option.option_id for option in self.available_options]
        if len(option_ids) != len(set(option_ids)):
            raise ValueError("context_option_ids_must_be_unique")
        return self


class ItineraryDecision(StrictModel):
    day: int = Field(ge=1, le=14)
    ordered_grounding_ids: list[str] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def require_unique_ids(self) -> "ItineraryDecision":
        if len(self.ordered_grounding_ids) != len(set(self.ordered_grounding_ids)):
            raise ValueError("itinerary_grounding_ids_must_be_unique")
        return self


class ModelDecisionV2(StrictModel):
    """Private model output. It is intentionally not the public ChatResponse."""

    schema_version: Literal["roamora_model_decision_v2"]
    intent: ModelIntent
    needs_clarification: bool
    response_language: LanguageCode
    assistant_message: str = Field(min_length=1, max_length=600)
    selected_option_ids: list[str] = Field(default_factory=list, max_length=12)
    selected_poi_ids: list[str] = Field(default_factory=list, max_length=12)
    itinerary: list[ItineraryDecision] = Field(default_factory=list, max_length=14)
    grounding_references: list[str] = Field(default_factory=list, max_length=32)
    warnings: list[DecisionWarning] = Field(default_factory=list, max_length=6)

    @model_validator(mode="after")
    def validate_decision_shape(self) -> "ModelDecisionV2":
        collections = (
            self.selected_option_ids,
            self.selected_poi_ids,
            self.grounding_references,
            self.warnings,
        )
        if any(len(values) != len(set(values)) for values in collections):
            raise ValueError("decision_lists_must_not_contain_duplicates")
        days = [item.day for item in self.itinerary]
        if len(days) != len(set(days)):
            raise ValueError("itinerary_days_must_be_unique")
        if self.intent == ModelIntent.CLARIFY_REQUEST and not self.needs_clarification:
            raise ValueError("clarification_intent_requires_clarification")
        if self.needs_clarification and (
            self.selected_option_ids or self.selected_poi_ids or self.itinerary
        ):
            raise ValueError("clarification_must_not_make_grounded_decisions")
        return self


class ChatMessage(StrictModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(min_length=1)


class TrainingRecord(StrictModel):
    schema_version: Literal["roamora_v2_training_record_v1"]
    record_id: str = Field(pattern=r"^v2-[a-z0-9-]{4,90}$")
    scenario_family: str = Field(pattern=r"^[a-z][a-z0-9_]{2,63}$")
    language: LanguageCode
    skills: list[str] = Field(min_length=1)
    prompt: list[ChatMessage] = Field(min_length=2, max_length=2)
    completion: list[ChatMessage] = Field(min_length=1, max_length=1)

    @model_validator(mode="after")
    def validate_message_roles(self) -> "TrainingRecord":
        if [message.role for message in self.prompt] != ["system", "user"]:
            raise ValueError("prompt_must_be_system_then_user")
        if self.completion[0].role != "assistant":
            raise ValueError("completion_must_be_assistant")
        if len(self.skills) != len(set(self.skills)):
            raise ValueError("record_skills_must_be_unique")
        return self


FORBIDDEN_OUTPUT_KEYS = frozenset(
    {
        "price",
        "price_total",
        "price_per_night",
        "budget",
        "budget_eur",
        "budget_breakdown",
        "total",
        "total_known_cost",
        "remaining_budget",
        "latitude",
        "longitude",
        "coordinates",
        "distance",
        "distance_km",
        "duration",
        "duration_minutes",
        "transport_line",
        "availability",
        "booking_state",
        "payment_state",
        "temperature",
        "weather_value",
    }
)

_AUTHORITATIVE_PROSE_PATTERNS = (
    re.compile(r"(?:€|\$|£|₹|฿)\s*\d|\d\s*(?:€|eur|usd|gbp|inr|thb)\b", re.IGNORECASE),
    re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:km|kilomet(?:er|re)s?|mi|miles?)\b", re.IGNORECASE),
    re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:minutes?|mins?|hours?|hrs?)\b", re.IGNORECASE),
    re.compile(r"\b-?\d+(?:[.,]\d+)?\s*°\s*[cf]?\b", re.IGNORECASE),
    re.compile(r"\b(?:confirmed|guaranteed|currently available|sold out|booked)\b", re.IGNORECASE),
    re.compile(r"\b(?:latitude|longitude)\s*[:=]\s*-?\d", re.IGNORECASE),
)


def contains_authoritative_prose(message: str) -> bool:
    return any(pattern.search(message) for pattern in _AUTHORITATIVE_PROSE_PATTERNS)


def validate_decision_against_context(
    decision: ModelDecisionV2,
    context: ModelDecisionContext,
) -> None:
    option_by_id = {option.option_id: option for option in context.available_options}
    referenced = set(decision.grounding_references)
    selected = set(decision.selected_option_ids) | set(decision.selected_poi_ids)
    itinerary_ids = {
        option_id
        for item in decision.itinerary
        for option_id in item.ordered_grounding_ids
    }
    used = selected | itinerary_ids

    if unknown := used - set(option_by_id):
        raise ValueError(f"unknown_grounding_ids:{','.join(sorted(unknown))}")
    if referenced != used:
        raise ValueError("grounding_references_must_equal_used_ids")
    if any(option_by_id[item].kind != OptionKind.POI for item in decision.selected_poi_ids):
        raise ValueError("selected_poi_ids_must_reference_pois")
    if any(option_by_id[item].kind == OptionKind.POI for item in decision.selected_option_ids):
        raise ValueError("selected_option_ids_must_not_reference_pois")
    if any(
        option_by_id[item].kind not in {OptionKind.POI, OptionKind.EVENT}
        for item in itinerary_ids
    ):
        raise ValueError("itinerary_may_only_reference_pois_or_events")
    if contains_authoritative_prose(decision.assistant_message):
        raise ValueError("assistant_message_contains_authoritative_fact")
