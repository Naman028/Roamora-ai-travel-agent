"""Private V2 evidence boundary; no network, public schema or provider activation.

Evidence records are server inputs, never evidence asserted by model output.
Training uses explicitly synthetic fixtures; these do not attest to live data.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from pydantic import Field, model_validator

from backend.fine_tuning.v2.candidate_contracts import (
    DecisionState, GroundedResource, GroundingKind, PreparedGroundedContext,
    PreparedGroundedDecision, PreparedRequestContext, PreparedRequestPlan,
    RequestIntent, prepared_required_fields, render_fact_answer, validate_grounded_decision,
    validate_prepared_schedule,
)
from backend.fine_tuning.v2.contracts import ProviderName, ProviderState, StrictModel

RESOURCE_PROVIDER = {
    GroundingKind.FLIGHT: ProviderName.FLIGHTS,
    GroundingKind.HOTEL: ProviderName.HOTELS,
    GroundingKind.WEATHER: ProviderName.WEATHER,
    GroundingKind.EVENT: ProviderName.EVENTS,
    GroundingKind.PLACE: ProviderName.PLACES,
}


class ProviderEvidence(StrictModel):
    """A normalized, trusted adapter record, retained outside model output."""

    resource: GroundedResource
    provider: ProviderName
    provider_record_id: str = Field(min_length=1, max_length=160)
    request_id: str = Field(min_length=3, max_length=96)
    snapshot_id: str = Field(min_length=3, max_length=96)
    destination: str = Field(min_length=1, max_length=100)
    retrieved_at: datetime
    expires_at: datetime
    eligible_dates: list[date] = Field(min_length=1, max_length=14)
    place_category: str | None = Field(default=None, pattern=r"^(attraction|restaurant)$")
    quote_amount: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    quote_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    facts: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_record(self) -> "ProviderEvidence":
        if self.provider != RESOURCE_PROVIDER[self.resource.kind]:
            raise ValueError("evidence_provider_kind_mismatch")
        if not self.resource.resource_id.startswith(self.resource.kind.value + "-"):
            raise ValueError("resource_id_requires_kind_prefix")
        if self.retrieved_at.tzinfo is None or self.expires_at.tzinfo is None:
            raise ValueError("evidence_times_require_timezone")
        if self.expires_at <= self.retrieved_at:
            raise ValueError("evidence_expiry_must_follow_retrieval")
        if len(self.eligible_dates) != len(set(self.eligible_dates)):
            raise ValueError("evidence_dates_must_be_unique")
        if (self.resource.kind == GroundingKind.PLACE) != (self.place_category is not None):
            raise ValueError("place_evidence_requires_category")
        if (self.quote_amount is None) != (self.quote_currency is None):
            raise ValueError("quote_amount_and_currency_must_coexist")
        return self


class PrivateDispatch(StrictModel):
    permitted: list[ProviderName]
    unavailable: dict[ProviderName, ProviderState]
    missing_fields: list[str]
    failure_reasons: dict[ProviderName, str]


def plan_private_dispatch(
    plan: PreparedRequestPlan, context: PreparedRequestContext,
    *, supported: frozenset[ProviderName] = frozenset(),
) -> PrivateDispatch:
    """Fail closed. A requested tool never installs or activates a provider."""
    missing = prepared_required_fields(plan, context)
    return PrivateDispatch(
        permitted=[] if missing else [provider for provider in plan.requested_resources if provider in supported],
        unavailable={provider: ProviderState.UNAVAILABLE for provider in plan.requested_resources if provider not in supported},
        missing_fields=[field.value for field in missing],
        failure_reasons={provider: "unsupported" for provider in plan.requested_resources if provider not in supported},
    )


def verified_affordability(
    evidence: ProviderEvidence, amount: int | None, currency: str | None,
) -> bool | None:
    """One verified quote versus allowance; never certifies total-trip cost."""
    if amount is None or evidence.quote_amount is None or currency != evidence.quote_currency:
        return None
    return evidence.quote_amount <= Decimal(amount)


def validate_prepared_decision(
    decision: PreparedGroundedDecision, context: PreparedGroundedContext,
    evidence: list[ProviderEvidence], *, evaluated_at: datetime,
) -> None:
    if evaluated_at.tzinfo is None:
        raise ValueError("evaluation_time_requires_timezone")
    validate_grounded_decision(decision, context)
    render_fact_answer(decision.assistant_message, context.facts)
    registry = {item.resource.resource_id: item for item in evidence}
    if len(registry) != len(evidence) or len(evidence) > 28:
        raise ValueError("evidence_ids_must_be_unique_and_bounded")
    if len({(item.provider, item.provider_record_id) for item in evidence}) != len(evidence):
        raise ValueError("provider_record_ids_must_be_unique")
    destination = context.request_plan.extracted_constraints.destination
    if destination is None and context.application_state is not None:
        destination = context.application_state.destination
    constraints = context.request_plan.extracted_constraints
    amount, currency = constraints.budget_amount, constraints.budget_currency
    if amount is None and context.application_state is not None:
        amount, currency = context.application_state.budget_amount, context.application_state.budget_currency
    resources = {resource.resource_id: resource for resource in context.available_resources}
    for resource in context.available_resources:
        item = registry.get(resource.resource_id)
        if item is None or item.resource != resource:
            raise ValueError("resource_requires_exact_server_evidence")
        if context.facts.get(resource.resource_id, {}) != item.facts:
            raise ValueError("facts_require_exact_server_evidence")
        if (item.request_id != context.request_id or item.snapshot_id != context.snapshot_id
                or destination is None or item.destination.casefold() != destination.casefold()):
            raise ValueError("evidence_context_binding_mismatch")
        if not item.retrieved_at <= evaluated_at < item.expires_at:
            raise ValueError("evidence_not_current")
        if resource.within_budget != verified_affordability(item, amount, currency):
            raise ValueError("affordability_must_match_verified_quote")
        if context.provider_states[item.provider] not in {ProviderState.SUCCESS, ProviderState.NOT_REQUESTED}:
            raise ValueError("failed_provider_cannot_supply_eligible_resources")
    for resource_id in decision.place_ids:
        resource = resources.get(resource_id)
        if resource is None or resource.kind != GroundingKind.PLACE or not resource.usable:
            raise ValueError("selected_place_requires_eligible_place_evidence")
    if decision.place_ids and ProviderName.PLACES not in context.request_plan.requested_resources:
        raise ValueError("unrequested_places_selection")
    search = context.request_plan.place_search
    if search is not None:
        for resource_id in decision.place_ids:
            if registry[resource_id].place_category != search.category:
                raise ValueError("place_search_category_mismatch")
    if (context.request_plan.intent == RequestIntent.PLAN_ITINERARY
            and ProviderName.PLACES not in context.request_plan.requested_resources):
        existing_places = {value for day in context.existing_itinerary for value in day.ordered_place_ids}
        if any(value not in existing_places for day in decision.itinerary for value in day.ordered_place_ids):
            raise ValueError("unrequested_places_scheduling")
    planning = context.request_plan.intent in {RequestIntent.PLAN_ITINERARY, RequestIntent.MODIFY_ITINERARY}
    if decision.itinerary or (planning and decision.state == DecisionState.READY):
        validate_prepared_schedule(decision.itinerary, context.trip, complete=decision.state == DecisionState.READY)
    for day in decision.itinerary:
        for resource_id in [*day.ordered_place_ids, *day.event_ids]:
            if day.date not in registry[resource_id].eligible_dates:
                raise ValueError("activity_evidence_not_eligible_on_day")
            if (search is not None and resource_id in day.ordered_place_ids
                    and registry[resource_id].place_category != search.category):
                raise ValueError("place_search_category_mismatch")
    if context.request_plan.intent == RequestIntent.MODIFY_ITINERARY:
        if decision.state in {DecisionState.READY, DecisionState.PARTIAL}:
            before = {day.day: day for day in context.existing_itinerary}
            after = {day.day: day for day in decision.itinerary}
            for number, day in before.items():
                if number not in context.modified_days and after.get(number) != day:
                    raise ValueError("modification_changed_untouched_day")
            if decision.selections != context.existing_selections:
                raise ValueError("day_modification_must_preserve_selected_options")
    requested = context.request_plan.requested_resources
    if requested and all(context.provider_states[provider] not in {
        ProviderState.SUCCESS, ProviderState.NOT_REQUESTED,
    } for provider in requested) and decision.state == DecisionState.READY:
        raise ValueError("failed_request_cannot_be_ready")
