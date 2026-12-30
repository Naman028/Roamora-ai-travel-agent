from __future__ import annotations

import re
from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, model_validator

from backend.fine_tuning.v2.contracts import LanguageCode, ProviderName, ProviderState, StrictModel


class CandidateTask(StrEnum):
    REQUEST_PLAN = "request_plan"
    GROUNDED_DECISION = "grounded_decision"


class RequestIntent(StrEnum):
    PLAN_ITINERARY = "plan_itinerary"
    RESOURCE_LOOKUP = "resource_lookup"
    GENERAL_TRAVEL_QUESTION = "general_travel_question"
    CLARIFY_REQUEST = "clarify_request"
    SELECT_OPTION = "select_option"
    MODIFY_ITINERARY = "modify_itinerary"
    OUT_OF_SCOPE = "out_of_scope"
    CONVERSATION = "conversation"


class RequestedResource(StrEnum):
    FLIGHTS = "flights"
    HOTELS = "hotels"
    WEATHER = "weather"
    EVENTS = "events"


class GroundingKind(StrEnum):
    FLIGHT = "flight"
    HOTEL = "hotel"
    WEATHER = "weather"
    EVENT = "event"
    PLACE = "place"


class MissingEssentialField(StrEnum):
    ORIGIN = "origin"
    DESTINATION = "destination"
    DEPARTURE_DATE = "departure_date"
    RETURN_DATE = "return_date"
    CHECK_IN = "check_in"
    CHECK_OUT = "check_out"
    TRAVELLERS = "travellers"
    REQUESTED_SCOPE = "requested_scope"
    BUDGET_CEILING_OR_PRIORITY = "budget_ceiling_or_priority"
    FEASIBLE_BUDGET_OR_SCOPE = "feasible_budget_or_scope"


class DecisionState(StrEnum):
    READY = "ready"
    PARTIAL = "partial"
    NEEDS_CLARIFICATION = "needs_clarification"
    UNAVAILABLE = "unavailable"
    ANSWERED = "answered"
    OUT_OF_SCOPE = "out_of_scope"


class PreferenceCode(StrEnum):
    QUIET = "quiet"
    MORNING = "morning"
    NONSTOP = "nonstop"
    ACCESSIBLE = "accessible"
    REDUCED_WALKING = "reduced_walking"
    REFUNDABLE = "refundable"
    CENTRAL = "central"
    FOOD = "food"
    LOWEST_COST = "lowest_cost"


class ApplicationTravelState(StrictModel):
    """Typed, visible application state that may legitimately source a target."""

    origin: str | None = Field(default=None, max_length=100)
    destination: str | None = Field(default=None, max_length=100)
    departure_date: date | None = None
    return_date: date | None = None
    check_in: date | None = None
    check_out: date | None = None
    travellers: int | None = Field(default=None, ge=1, le=12)
    budget_amount: int | None = Field(default=None, ge=1, le=10_000_000)
    budget_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    budget_constraint: str | None = Field(default=None, max_length=120)
    preferences: list[PreferenceCode] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def validate_state(self) -> "ApplicationTravelState":
        if (self.budget_amount is None) != (self.budget_currency is None):
            raise ValueError("application_budget_amount_and_currency_must_coexist")
        if len(self.preferences) != len(set(self.preferences)):
            raise ValueError("application_preferences_must_be_unique")
        return self


class VisiblePlanningState(StrictModel):
    """Backend-owned existing choices that can support provider-free planning."""

    selected_flight_ids: list[str] = Field(default_factory=list, max_length=6)
    selected_hotel_ids: list[str] = Field(default_factory=list, max_length=6)
    selected_event_ids: list[str] = Field(default_factory=list, max_length=8)
    place_ids: list[str] = Field(default_factory=list, max_length=28)

    @model_validator(mode="after")
    def require_unique_ids(self) -> "VisiblePlanningState":
        values = [
            *self.selected_flight_ids,
            *self.selected_hotel_ids,
            *self.selected_event_ids,
            *self.place_ids,
        ]
        if len(values) != len(set(values)):
            raise ValueError("visible_planning_resource_ids_must_be_unique")
        return self


class ExtractedRequestConstraints(StrictModel):
    origin: str | None = Field(default=None, max_length=100)
    destination: str | None = Field(default=None, max_length=100)
    departure_date: date | None = None
    return_date: date | None = None
    check_in: date | None = None
    check_out: date | None = None
    travellers: int | None = Field(default=None, ge=1, le=12)
    budget_amount: int | None = Field(default=None, ge=1, le=10_000_000)
    budget_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    budget_constraint: str | None = Field(default=None, max_length=120)
    preferences: list[PreferenceCode] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def require_unique_preferences(self) -> "ExtractedRequestConstraints":
        if len(self.preferences) != len(set(self.preferences)):
            raise ValueError("request_preferences_must_be_unique")
        if (self.budget_amount is None) != (self.budget_currency is None):
            raise ValueError("budget_amount_and_currency_must_coexist")
        if self.check_in and self.check_out and self.check_in >= self.check_out:
            raise ValueError("hotel_check_out_must_follow_check_in")
        if self.departure_date and self.return_date and self.departure_date > self.return_date:
            raise ValueError("travel_return_must_not_precede_departure")
        return self


class RequestPlanningContext(StrictModel):
    schema_version: Literal["roamora_request_planning_context_v2"]
    request_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{2,95}$")
    user_message: str = Field(min_length=1, max_length=1000)
    prior_user_messages: list[str] = Field(default_factory=list, max_length=3)
    application_state: ApplicationTravelState | None = None
    visible_planning_state: VisiblePlanningState | None = None
    reference_datetime: datetime | None = None
    timezone: str | None = Field(default=None, min_length=1, max_length=64)

    @model_validator(mode="after")
    def validate_temporal_reference(self) -> "RequestPlanningContext":
        if (self.reference_datetime is None) != (self.timezone is None):
            raise ValueError("reference_datetime_and_timezone_must_coexist")
        if self.reference_datetime is not None:
            if self.reference_datetime.tzinfo is None:
                raise ValueError("reference_datetime_must_be_timezone_aware")
            if not re.fullmatch(r"[A-Za-z_]+(?:/[A-Za-z0-9_+-]+)+", self.timezone or ""):
                raise ValueError("reference_timezone_must_be_iana_name")
        return self


class RequestPlanV2(StrictModel):
    """Pre-provider model decision. The backend validates it before any call."""

    schema_version: Literal["roamora_request_plan_v2"]
    intent: RequestIntent
    requested_resources: list[RequestedResource] = Field(default_factory=list, max_length=4)
    response_language: LanguageCode
    extracted_constraints: ExtractedRequestConstraints
    missing_essential_fields: list[MissingEssentialField] = Field(default_factory=list, max_length=8)
    assistant_message: str | None = Field(default=None, min_length=1, max_length=500)

    @model_validator(mode="after")
    def validate_routing_shape(self) -> "RequestPlanV2":
        if len(self.requested_resources) != len(set(self.requested_resources)):
            raise ValueError("requested_resources_must_be_unique")
        if len(self.missing_essential_fields) != len(set(self.missing_essential_fields)):
            raise ValueError("missing_essential_fields_must_be_unique")
        if self.intent in {
            RequestIntent.GENERAL_TRAVEL_QUESTION,
            RequestIntent.OUT_OF_SCOPE,
            RequestIntent.CONVERSATION,
        } and self.requested_resources:
            raise ValueError("non_provider_intent_must_not_request_resources")
        if self.intent == RequestIntent.RESOURCE_LOOKUP and not self.requested_resources:
            raise ValueError("resource_lookup_requires_requested_resource")
        if self.intent == RequestIntent.CLARIFY_REQUEST and not self.missing_essential_fields:
            raise ValueError("clarification_requires_missing_field")
        if self.intent != RequestIntent.CLARIFY_REQUEST and self.missing_essential_fields:
            raise ValueError("missing_fields_require_clarification_intent")
        direct_text_intents = {
            RequestIntent.CLARIFY_REQUEST,
            RequestIntent.GENERAL_TRAVEL_QUESTION,
            RequestIntent.OUT_OF_SCOPE,
            RequestIntent.CONVERSATION,
        }
        if self.intent in direct_text_intents and self.assistant_message is None:
            raise ValueError("direct_response_intent_requires_assistant_message")
        if self.intent not in direct_text_intents and self.assistant_message is not None:
            raise ValueError("provider_or_grounded_intent_must_not_emit_pre_provider_message")
        return self


_REQUIRED_FIELDS_BY_RESOURCE: dict[RequestedResource, tuple[MissingEssentialField, ...]] = {
    RequestedResource.FLIGHTS: (
        MissingEssentialField.ORIGIN,
        MissingEssentialField.DESTINATION,
        MissingEssentialField.DEPARTURE_DATE,
    ),
    RequestedResource.HOTELS: (
        MissingEssentialField.DESTINATION,
        MissingEssentialField.CHECK_IN,
        MissingEssentialField.CHECK_OUT,
    ),
    RequestedResource.WEATHER: (MissingEssentialField.DESTINATION,),
    RequestedResource.EVENTS: (
        MissingEssentialField.DESTINATION,
        MissingEssentialField.DEPARTURE_DATE,
        MissingEssentialField.RETURN_DATE,
    ),
}


def derive_required_missing_fields(
    plan: RequestPlanV2,
    context: RequestPlanningContext,
) -> list[MissingEssentialField]:
    """Derive structural provider prerequisites without asking the model."""

    if plan.intent not in {RequestIntent.RESOURCE_LOOKUP, RequestIntent.PLAN_ITINERARY}:
        return []
    constraints = plan.extracted_constraints
    application_state = context.application_state
    missing: list[MissingEssentialField] = []
    for resource in plan.requested_resources:
        for field in _REQUIRED_FIELDS_BY_RESOURCE[resource]:
            value = getattr(constraints, field.value)
            if value is None and application_state is not None:
                value = getattr(application_state, field.value)
            if value is None and field not in missing:
                missing.append(field)
    return missing


def validate_request_plan_policy(
    plan: RequestPlanV2 | PreparedRequestPlan,
    context: RequestPlanningContext | PreparedRequestContext,
) -> None:
    """Validate context-dependent routing rules at the backend boundary."""

    if plan.intent != RequestIntent.PLAN_ITINERARY or plan.requested_resources:
        return
    visible = context.visible_planning_state
    if visible is None or not (visible.place_ids or visible.selected_event_ids):
        raise ValueError("plan_requires_provider_scope_or_visible_planning_inputs")


class GroundedResource(StrictModel):
    resource_id: str = Field(pattern=r"^[a-z][a-z0-9-]{2,95}$")
    kind: GroundingKind
    label: str = Field(min_length=1, max_length=160)
    usable: bool = True
    price_rank: int | None = Field(default=None, ge=1, le=20)
    within_budget: bool | None = None
    departure_period: Literal["early_morning", "morning", "afternoon", "evening", "night"] | None = None
    stops: int | None = Field(default=None, ge=0, le=4)
    duration_rank: int | None = Field(default=None, ge=1, le=20)
    area: str | None = Field(default=None, max_length=80)
    rating_category: Literal["basic", "standard", "premium"] | None = None
    refundable: bool | None = None
    accessible: bool | None = None
    preference_matches: list[PreferenceCode] = Field(default_factory=list, max_length=12)
    suitability_rank: int | None = Field(default=None, ge=1, le=20)

    @model_validator(mode="after")
    def validate_decision_features(self) -> "GroundedResource":
        if len(self.preference_matches) != len(set(self.preference_matches)):
            raise ValueError("resource_preference_matches_must_be_unique")
        if self.kind != GroundingKind.FLIGHT and any(
            value is not None for value in (self.departure_period, self.stops, self.duration_rank)
        ):
            raise ValueError("flight_features_require_flight_kind")
        if self.kind != GroundingKind.HOTEL and any(
            value is not None for value in (self.area, self.rating_category, self.refundable)
        ):
            raise ValueError("hotel_features_require_hotel_kind")
        return self


class ResourceSelections(StrictModel):
    flight_ids: list[str] = Field(default_factory=list, max_length=6)
    hotel_ids: list[str] = Field(default_factory=list, max_length=6)
    event_ids: list[str] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def require_unique_ids(self) -> "ResourceSelections":
        values = [*self.flight_ids, *self.hotel_ids, *self.event_ids]
        if len(values) != len(set(values)):
            raise ValueError("selected_resource_ids_must_be_unique")
        return self


class GroundedItineraryDay(StrictModel):
    day: int = Field(ge=1, le=14)
    ordered_place_ids: list[str] = Field(default_factory=list, max_length=12)
    event_ids: list[str] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def require_unique_ids(self) -> "GroundedItineraryDay":
        values = [*self.ordered_place_ids, *self.event_ids]
        if len(values) != len(set(values)):
            raise ValueError("itinerary_ids_must_be_unique")
        return self


class GroundedDecisionContext(StrictModel):
    schema_version: Literal["roamora_grounded_context_v2"]
    request_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{2,95}$")
    current_user_message: str = Field(min_length=1, max_length=1000)
    request_plan: RequestPlanV2
    prior_user_messages: list[str] = Field(default_factory=list, max_length=3)
    application_state: ApplicationTravelState | None = None
    reference_datetime: datetime | None = None
    timezone: str | None = Field(default=None, min_length=1, max_length=64)
    provider_states: dict[RequestedResource, ProviderState]
    place_state: ProviderState
    available_resources: list[GroundedResource] = Field(default_factory=list, max_length=28)
    existing_selections: ResourceSelections = Field(default_factory=ResourceSelections)
    existing_itinerary: list[GroundedItineraryDay] = Field(default_factory=list, max_length=14)

    @model_validator(mode="after")
    def validate_grounded_context(self) -> "GroundedDecisionContext":
        if set(self.provider_states) != set(RequestedResource):
            raise ValueError("context_must_define_every_routable_provider")
        ids = [resource.resource_id for resource in self.available_resources]
        if len(ids) != len(set(ids)):
            raise ValueError("context_resource_ids_must_be_unique")
        known_ids = set(ids)
        existing_ids = {
            *self.existing_selections.flight_ids,
            *self.existing_selections.hotel_ids,
            *self.existing_selections.event_ids,
            *(resource_id for day in self.existing_itinerary for resource_id in day.ordered_place_ids),
            *(resource_id for day in self.existing_itinerary for resource_id in day.event_ids),
        }
        if existing_ids - known_ids:
            raise ValueError("existing_state_must_reference_available_resources")
        if (self.reference_datetime is None) != (self.timezone is None):
            raise ValueError("reference_datetime_and_timezone_must_coexist")
        return self


class GroundedDecisionV2(StrictModel):
    """Post-provider decision. Machine warning codes are deliberately absent."""

    schema_version: Literal["roamora_grounded_decision_v2"]
    intent: RequestIntent
    state: DecisionState
    response_language: LanguageCode
    assistant_message: str = Field(min_length=1, max_length=600)
    selections: ResourceSelections
    itinerary: list[GroundedItineraryDay] = Field(default_factory=list, max_length=14)

    @model_validator(mode="after")
    def validate_decision_shape(self) -> "GroundedDecisionV2":
        days = [day.day for day in self.itinerary]
        if len(days) != len(set(days)):
            raise ValueError("itinerary_days_must_be_unique")
        has_selection = any(
            (self.selections.flight_ids, self.selections.hotel_ids, self.selections.event_ids)
        )
        if self.state in {
            DecisionState.NEEDS_CLARIFICATION,
            DecisionState.UNAVAILABLE,
            DecisionState.OUT_OF_SCOPE,
        } and (has_selection or self.itinerary):
            raise ValueError("terminal_nondecision_state_must_not_select_resources")
        if self.intent == RequestIntent.CLARIFY_REQUEST and self.state != DecisionState.NEEDS_CLARIFICATION:
            raise ValueError("clarification_intent_requires_clarification_state")
        if self.intent == RequestIntent.OUT_OF_SCOPE and self.state != DecisionState.OUT_OF_SCOPE:
            raise ValueError("out_of_scope_intent_requires_out_of_scope_state")
        return self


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


def validate_grounded_decision(
    decision: GroundedDecisionV2 | PreparedGroundedDecision,
    context: GroundedDecisionContext | PreparedGroundedContext,
) -> None:
    if decision.intent != context.request_plan.intent:
        raise ValueError("grounded_intent_must_match_request_plan")
    if decision.response_language != context.request_plan.response_language:
        raise ValueError("grounded_language_must_match_request_plan")
    resource_by_id = {resource.resource_id: resource for resource in context.available_resources}
    typed_ids = (
        (decision.selections.flight_ids, GroundingKind.FLIGHT),
        (decision.selections.hotel_ids, GroundingKind.HOTEL),
        (decision.selections.event_ids, GroundingKind.EVENT),
    )
    for ids, expected_kind in typed_ids:
        for resource_id in ids:
            resource = resource_by_id.get(resource_id)
            if resource is None:
                raise ValueError(f"unknown_grounding_id:{resource_id}")
            if resource.kind != expected_kind:
                raise ValueError(f"wrong_kind_grounding_id:{resource_id}")
            provider = {
                GroundingKind.FLIGHT: RequestedResource.FLIGHTS,
                GroundingKind.HOTEL: RequestedResource.HOTELS,
                GroundingKind.EVENT: RequestedResource.EVENTS,
            }[resource.kind]
            if not resource.usable or context.provider_states[provider] not in {
                ProviderState.SUCCESS,
                ProviderState.NOT_REQUESTED,
            }:
                raise ValueError(f"unusable_grounding_id:{resource_id}")
    for day in decision.itinerary:
        for resource_id in day.ordered_place_ids:
            resource = resource_by_id.get(resource_id)
            if resource is None:
                raise ValueError(f"unknown_grounding_id:{resource_id}")
            if resource.kind != GroundingKind.PLACE:
                raise ValueError(f"wrong_kind_grounding_id:{resource_id}")
            if not resource.usable or context.place_state not in {
                ProviderState.SUCCESS,
                ProviderState.NOT_REQUESTED,
            }:
                raise ValueError(f"unusable_grounding_id:{resource_id}")
        for resource_id in day.event_ids:
            resource = resource_by_id.get(resource_id)
            if resource is None:
                raise ValueError(f"unknown_grounding_id:{resource_id}")
            if resource.kind != GroundingKind.EVENT:
                raise ValueError(f"wrong_kind_grounding_id:{resource_id}")
            if not resource.usable or context.provider_states[RequestedResource.EVENTS] not in {
                ProviderState.SUCCESS,
                ProviderState.NOT_REQUESTED,
            }:
                raise ValueError(f"unusable_grounding_id:{resource_id}")

    requested = set(context.request_plan.requested_resources)
    used_kinds = {
        RequestedResource.FLIGHTS: bool(decision.selections.flight_ids),
        RequestedResource.HOTELS: bool(decision.selections.hotel_ids),
        RequestedResource.EVENTS: bool(decision.selections.event_ids)
        or any(day.event_ids for day in decision.itinerary),
    }
    for resource, used in used_kinds.items():
        if (
            used
            and context.request_plan.intent
            in {RequestIntent.RESOURCE_LOOKUP, RequestIntent.PLAN_ITINERARY}
            and resource not in requested
        ):
            raise ValueError(f"resource_scope_violation:{resource.value}")
    if decision.itinerary and context.request_plan.intent not in {
        RequestIntent.PLAN_ITINERARY,
        RequestIntent.MODIFY_ITINERARY,
    }:
        raise ValueError("itinerary_requires_plan_intent")
    if contains_authoritative_prose(decision.assistant_message):
        raise ValueError("assistant_message_contains_authoritative_fact")


# Explicit private wire revision. Historical V2 records continue to use the
# classes above, including their exact serialization and original constraints.
class PreparedApplicationState(ApplicationTravelState):
    budget_amount: int | None = Field(default=None, ge=0, le=10_000_000)

    @model_validator(mode="after")
    def validate_dates(self) -> "PreparedApplicationState":
        if self.departure_date and self.return_date and self.return_date < self.departure_date:
            raise ValueError("travel_return_must_not_precede_departure")
        if self.check_in and self.check_out and self.check_out <= self.check_in:
            raise ValueError("hotel_check_out_must_follow_check_in")
        return self


class PreparedConstraints(ExtractedRequestConstraints):
    budget_amount: int | None = Field(default=None, ge=0, le=10_000_000)


class PlaceSearch(StrictModel):
    category: Literal["attraction", "restaurant"]


class TripEdit(StrictModel):
    """What to change in a saved trip; the backend resolves and applies it.

    ``replace`` and ``add`` need new candidates, so they request a provider.
    ``remove`` and ``move`` use only what is already saved.
    """

    operation: Literal["add", "remove", "replace", "move"]
    days: list[Annotated[int, Field(ge=1, le=14)]] = Field(default_factory=list, max_length=2)

    @model_validator(mode="after")
    def validate_days(self) -> "TripEdit":
        if len(self.days) != len(set(self.days)) or (
                self.days and (len(self.days) == 2) != (self.operation == "move")):
            raise ValueError("edit_days_do_not_match_operation")
        return self


class PreparedRequestPlan(RequestPlanV2):
    schema_version: Literal["roamora_request_plan_v2_1"]
    requested_resources: list[ProviderName] = Field(default_factory=list, max_length=5)
    extracted_constraints: PreparedConstraints
    place_search: PlaceSearch | None = None
    weather_scope: Literal["current", "trip"] | None = None
    edit: TripEdit | None = None

    @model_validator(mode="after")
    def validate_place_search(self) -> "PreparedRequestPlan":
        if (ProviderName.PLACES in self.requested_resources) != (self.place_search is not None):
            raise ValueError("places_scope_requires_exactly_one_search_category")
        if (ProviderName.WEATHER in self.requested_resources) != (self.weather_scope is not None):
            raise ValueError("weather_scope_requires_current_or_trip")
        if self.edit is not None and self.intent != RequestIntent.MODIFY_ITINERARY:
            raise ValueError("edit_requires_modification_intent")
        return self


class TripCalendar(StrictModel):
    start_date: date
    days: int = Field(ge=1, le=14)


class PreparedRequestContext(RequestPlanningContext):
    schema_version: Literal["roamora_request_planning_context_v2_1"]
    application_state: PreparedApplicationState | None = None


# Only fields the application's provider services return (plus the resource's
# date). Values are display-ready strings prepared by the backend.
FACT_KEYS: dict[GroundingKind, frozenset[str]] = {
    GroundingKind.WEATHER: frozenset({"date", "temperature", "condition", "humidity", "wind"}),
    GroundingKind.FLIGHT: frozenset({"date", "airline", "flight_number", "price"}),
    GroundingKind.HOTEL: frozenset({"name", "price_per_night", "price_total", "rating"}),
    GroundingKind.EVENT: frozenset({"date", "name", "time", "venue", "price"}),
    GroundingKind.PLACE: frozenset({"name", "rating"}),
}
_FACT_REFERENCE = re.compile(r"\{([a-z][a-z0-9-]{2,95})\.([a-z_]+)\}")


def cited_facts(message: str) -> set[tuple[str, str]]:
    """(resource_id, key) pairs the answer refers to."""
    return set(_FACT_REFERENCE.findall(message))


def render_fact_answer(message: str, facts: dict[str, dict[str, str]]) -> str:
    """Insert provider values; reject anything the provider did not supply."""
    if any(key not in facts.get(resource_id, {}) for resource_id, key in cited_facts(message)):
        raise ValueError("answer_cites_unknown_fact")
    prose = _FACT_REFERENCE.sub("", message)
    if "{" in prose or "}" in prose:
        raise ValueError("answer_has_malformed_fact_reference")
    if facts and re.search(r"\d", prose):
        raise ValueError("answer_contains_unsourced_number")
    return _FACT_REFERENCE.sub(lambda match: facts[match[1]][match[2]], message)


class PreparedItineraryDay(GroundedItineraryDay):
    date: date


class PreparedGroundedContext(StrictModel):
    schema_version: Literal["roamora_grounded_context_v2_1"]
    request_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{2,95}$")
    snapshot_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{2,95}$")
    current_user_message: str = Field(min_length=1, max_length=1000)
    request_plan: PreparedRequestPlan
    prior_user_messages: list[str] = Field(default_factory=list, max_length=3)
    application_state: PreparedApplicationState | None = None
    provider_states: dict[ProviderName, ProviderState]
    failure_reasons: dict[ProviderName, Literal["unsupported", "empty", "timeout", "malformed", "stale", "forecast_horizon", "unavailable"]] = Field(default_factory=dict)
    available_resources: list[GroundedResource] = Field(default_factory=list, max_length=28)
    facts: dict[str, dict[str, str]] = Field(default_factory=dict, max_length=28)
    trip: TripCalendar | None = None
    existing_selections: ResourceSelections = Field(default_factory=ResourceSelections)
    existing_itinerary: list[PreparedItineraryDay] = Field(default_factory=list, max_length=14)
    modified_days: list[int] = Field(default_factory=list, max_length=14)

    @property
    def place_state(self) -> ProviderState:
        return self.provider_states[ProviderName.PLACES]

    @model_validator(mode="after")
    def validate_context(self) -> "PreparedGroundedContext":
        if set(self.provider_states) != set(ProviderName):
            raise ValueError("context_must_define_every_routable_provider")
        ids = [resource.resource_id for resource in self.available_resources]
        if len(ids) != len(set(ids)):
            raise ValueError("context_resource_ids_must_be_unique")
        kinds = {resource.resource_id: resource.kind for resource in self.available_resources}
        for resource_id, values in self.facts.items():
            if resource_id not in kinds or not values or set(values) - FACT_KEYS[kinds[resource_id]]:
                raise ValueError("facts_require_supplied_resource_and_known_keys")
            if any(not value or len(value) > 160 or "{" in value or "}" in value for value in values.values()):
                raise ValueError("fact_values_must_be_bounded_plain_text")
        for provider, reason in self.failure_reasons.items():
            if self.provider_states[provider] in {ProviderState.SUCCESS, ProviderState.NOT_REQUESTED}:
                raise ValueError("failure_reason_requires_failed_provider")
        if self.modified_days and (
            self.request_plan.intent != RequestIntent.MODIFY_ITINERARY
            or not self.existing_itinerary or self.trip is None
            or len(self.modified_days) != len(set(self.modified_days))
            or any(day < 1 or day > self.trip.days for day in self.modified_days)
        ):
            raise ValueError("modification_requires_existing_trip_and_valid_days")
        if self.request_plan.intent == RequestIntent.MODIFY_ITINERARY and not self.modified_days:
            raise ValueError("modification_requires_explicit_day_scope")
        existing = {
            *self.existing_selections.flight_ids, *self.existing_selections.hotel_ids,
            *self.existing_selections.event_ids,
            *(value for day in self.existing_itinerary for value in [*day.ordered_place_ids, *day.event_ids]),
        }
        if existing - set(ids):
            raise ValueError("existing_state_must_reference_available_resources")
        if self.existing_itinerary:
            validate_prepared_schedule(self.existing_itinerary, self.trip, complete=True)
        if self.trip is not None and self.application_state is not None:
            from datetime import timedelta

            state = self.application_state
            if ((state.departure_date is not None and state.departure_date != self.trip.start_date)
                    or (state.return_date is not None and state.return_date != self.trip.start_date + timedelta(days=self.trip.days - 1))):
                raise ValueError("trip_calendar_must_match_supplied_state")
        return self


class PreparedGroundedDecision(GroundedDecisionV2):
    schema_version: Literal["roamora_grounded_decision_v2_1"]
    itinerary: list[PreparedItineraryDay] = Field(default_factory=list, max_length=14)
    place_ids: list[str] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def validate_places(self) -> "PreparedGroundedDecision":
        if len(self.place_ids) != len(set(self.place_ids)):
            raise ValueError("selected_places_must_be_unique")
        if self.state in {DecisionState.NEEDS_CLARIFICATION, DecisionState.UNAVAILABLE,
                          DecisionState.OUT_OF_SCOPE} and self.place_ids:
            raise ValueError("terminal_nondecision_state_must_not_select_resources")
        return self


def validate_prepared_schedule(
    days: list[PreparedItineraryDay], trip: TripCalendar | None, *, complete: bool,
) -> None:
    from datetime import timedelta

    if trip is None:
        raise ValueError("itinerary_requires_server_trip_calendar")
    numbers = [day.day for day in days]
    if numbers != sorted(set(numbers)) or any(number > trip.days for number in numbers):
        raise ValueError("itinerary_days_must_be_ordered_unique_and_in_trip")
    if complete and numbers != list(range(1, trip.days + 1)):
        raise ValueError("complete_itinerary_requires_every_day")
    scheduled: set[str] = set()
    for day in days:
        if day.date != trip.start_date + timedelta(days=day.day - 1):
            raise ValueError("itinerary_date_must_match_trip_day")
        values = [*day.ordered_place_ids, *day.event_ids]
        if not values:
            raise ValueError("itinerary_day_requires_activity")
        if scheduled.intersection(values):
            raise ValueError("activity_must_not_be_scheduled_twice")
        scheduled.update(values)


def prepared_required_fields(
    plan: PreparedRequestPlan, context: PreparedRequestContext,
) -> list[MissingEssentialField]:
    """The model selects scope; the backend owns structural prerequisites."""
    missing: list[MissingEssentialField] = []
    if plan.intent not in {RequestIntent.RESOURCE_LOOKUP, RequestIntent.PLAN_ITINERARY}:
        return missing
    for provider in plan.requested_resources:
        if provider == ProviderName.WEATHER and plan.weather_scope == "trip":
            fields = (MissingEssentialField.DESTINATION, MissingEssentialField.DEPARTURE_DATE, MissingEssentialField.RETURN_DATE)
        else:
            fields = ((MissingEssentialField.DESTINATION,) if provider == ProviderName.PLACES
                      else _REQUIRED_FIELDS_BY_RESOURCE[RequestedResource(provider.value)])
        for field in fields:
            value = getattr(plan.extracted_constraints, field.value)
            if value is None and context.application_state is not None:
                value = getattr(context.application_state, field.value)
            if value is None and field not in missing:
                missing.append(field)
    return missing
