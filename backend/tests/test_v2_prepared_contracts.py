"""Independent acceptance fixtures: never import dataset scenario generators."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from backend.fine_tuning.v2.candidate_contracts import (
    DecisionState,
    GroundedResource,
    GroundingKind,
    PlaceSearch,
    PreparedApplicationState,
    PreparedConstraints,
    PreparedGroundedContext,
    PreparedGroundedDecision,
    PreparedItineraryDay,
    PreparedRequestContext,
    PreparedRequestPlan,
    RequestIntent,
    ResourceSelections,
    TripCalendar,
    prepared_required_fields,
)
from backend.fine_tuning.v2.candidate_evidence import (
    ProviderEvidence,
    plan_private_dispatch,
    validate_prepared_decision,
    verified_affordability,
)
from backend.fine_tuning.v2.contracts import ProviderName, ProviderState

NOW = datetime(2027, 2, 27, 18, tzinfo=UTC)
START = date(2027, 2, 28)


def request(*, destination: str | None = "Bergen") -> tuple[PreparedRequestPlan, PreparedRequestContext]:
    plan = PreparedRequestPlan(
        schema_version="roamora_request_plan_v2_1",
        intent=RequestIntent.PLAN_ITINERARY,
        requested_resources=[ProviderName.PLACES],
        response_language="en",
        extracted_constraints=PreparedConstraints(destination=destination),
        place_search=PlaceSearch(category="attraction"),
    )
    context = PreparedRequestContext(
        schema_version="roamora_request_planning_context_v2_1",
        request_id="independent-request",
        user_message="Arrange the supplied activities for the trip.",
    )
    return plan, context


def schedule(days: int) -> tuple[PreparedGroundedDecision, PreparedGroundedContext, list[ProviderEvidence]]:
    plan, _ = request()
    records: list[ProviderEvidence] = []
    itinerary: list[PreparedItineraryDay] = []
    for number in range(1, days + 1):
        day_date = START + timedelta(days=number - 1)
        resource = GroundedResource(resource_id=f"place-independent-{number}", kind=GroundingKind.PLACE, label=f"Evidence {number}")
        records.append(
            ProviderEvidence(
                resource=resource,
                provider=ProviderName.PLACES,
                provider_record_id=f"external-{number}",
                request_id="independent-request",
                snapshot_id="trip-revision-7",
                destination="Bergen",
                retrieved_at=NOW - timedelta(seconds=60),
                expires_at=NOW + timedelta(minutes=10),
                eligible_dates=[day_date],
                place_category="attraction",
            )
        )
        itinerary.append(PreparedItineraryDay(day=number, date=day_date, ordered_place_ids=[resource.resource_id]))
    context = PreparedGroundedContext(
        schema_version="roamora_grounded_context_v2_1",
        request_id="independent-request",
        snapshot_id="trip-revision-7",
        current_user_message="Arrange the supplied activities for the trip.",
        request_plan=plan,
        trip=TripCalendar(start_date=START, days=days),
        provider_states={provider: ProviderState.SUCCESS if provider == ProviderName.PLACES else ProviderState.NOT_REQUESTED for provider in ProviderName},
        available_resources=[item.resource for item in records],
    )
    decision = PreparedGroundedDecision(
        schema_version="roamora_grounded_decision_v2_1",
        intent=RequestIntent.PLAN_ITINERARY,
        state=DecisionState.READY,
        response_language="en",
        assistant_message="I organized the supplied activities.",
        selections=ResourceSelections(),
        itinerary=itinerary,
    )
    return decision, context, records


@pytest.mark.parametrize("days", range(1, 15))
def test_every_supported_duration_has_consecutive_dates_and_complete_activities(days: int) -> None:
    decision, context, evidence = schedule(days)
    validate_prepared_decision(decision, context, evidence, evaluated_at=NOW)
    assert decision.itinerary[-1].date == START + timedelta(days=days - 1)


@pytest.mark.parametrize("days", [0, 15, 30])
def test_duration_outside_approved_range_is_rejected(days: int) -> None:
    with pytest.raises(ValueError):
        TripCalendar(start_date=START, days=days)


def test_places_requires_category_and_unsupported_provider_is_unavailable() -> None:
    plan, context = request()
    result = plan_private_dispatch(plan, context)
    assert result.permitted == []
    assert result.unavailable == {ProviderName.PLACES: ProviderState.UNAVAILABLE}
    assert result.missing_fields == []
    with pytest.raises(ValueError, match="places_scope_requires"):
        PreparedRequestPlan.model_validate({**plan.model_dump(), "place_search": None})


def test_missing_destination_blocks_supported_dispatch_until_server_state_supplies_it() -> None:
    plan, context = request(destination=None)
    result = plan_private_dispatch(plan, context, supported=frozenset({ProviderName.PLACES}))
    assert result.permitted == []
    assert result.missing_fields == ["destination"]
    context = context.model_copy(update={"application_state": PreparedApplicationState(destination="Bergen")})
    assert prepared_required_fields(plan, context) == []
    assert plan_private_dispatch(plan, context, supported=frozenset({ProviderName.PLACES})).permitted == [ProviderName.PLACES]


def test_unknown_provider_name_is_not_a_permitted_tool() -> None:
    plan, _ = request()
    with pytest.raises(ValueError):
        PreparedRequestPlan.model_validate({**plan.model_dump(), "requested_resources": ["invented_provider"]})


def test_trip_weather_requires_dates_but_current_weather_does_not() -> None:
    plan, context = request()
    trip_plan = PreparedRequestPlan.model_validate({**plan.model_dump(), "requested_resources": ["weather"], "place_search": None, "weather_scope": "trip"})
    assert plan_private_dispatch(trip_plan, context, supported=frozenset({ProviderName.WEATHER})).missing_fields == ["departure_date", "return_date"]
    current_plan = PreparedRequestPlan.model_validate({**trip_plan.model_dump(), "weather_scope": "current"})
    assert prepared_required_fields(current_plan, context) == []


def test_restaurant_results_cannot_be_used_as_attraction_results() -> None:
    decision, context, records = schedule(1)
    records[0] = records[0].model_copy(update={"place_category": "restaurant"})
    with pytest.raises(ValueError, match="category_mismatch"):
        validate_prepared_decision(decision, context, records, evaluated_at=NOW)


def test_trip_calendar_cannot_conflict_with_saved_state() -> None:
    _, context, _ = schedule(2)
    with pytest.raises(ValueError, match="calendar_must_match"):
        PreparedGroundedContext.model_validate({**context.model_dump(), "application_state": {"departure_date": "2027-03-05"}})


def test_leap_day_mapping_is_deterministic() -> None:
    from backend.fine_tuning.v2.candidate_contracts import validate_prepared_schedule

    trip = TripCalendar(start_date=date(2028, 2, 28), days=3)
    days = [PreparedItineraryDay(day=number, date=trip.start_date + timedelta(days=number - 1), ordered_place_ids=[f"place-leap-{number}"]) for number in range(1, 4)]
    validate_prepared_schedule(days, trip, complete=True)
    assert days[1].date == date(2028, 2, 29)
    assert days[2].date == date(2028, 3, 1)


def test_aliasing_one_provider_record_as_two_activities_is_rejected() -> None:
    decision, context, records = schedule(2)
    records[1] = records[1].model_copy(update={"provider_record_id": records[0].provider_record_id})
    with pytest.raises(ValueError, match="provider_record_ids_must_be_unique"):
        validate_prepared_decision(decision, context, records, evaluated_at=NOW)


@pytest.mark.parametrize(
    "mutation,error",
    [
        ("unknown", "unknown_grounding_id"),
        ("wrong_kind", "wrong_kind_grounding_id"),
        ("unusable", "unusable_grounding_id"),
        ("invented_price", "authoritative_fact"),
        ("unrequested", "unrequested_places_scheduling"),
    ],
)
def test_model_output_cannot_invent_or_broaden_evidence(mutation: str, error: str) -> None:
    decision, context, records = schedule(1)
    if mutation == "unknown":
        decision = decision.model_copy(update={"itinerary": [decision.itinerary[0].model_copy(update={"ordered_place_ids": ["place-invented"]})]})
    elif mutation == "wrong_kind":
        resource = records[0].resource.model_copy(update={"kind": GroundingKind.HOTEL})
        context = context.model_copy(update={"available_resources": [resource]})
    elif mutation == "unusable":
        resource = records[0].resource.model_copy(update={"usable": False})
        context = context.model_copy(update={"available_resources": [resource]})
    elif mutation == "invented_price":
        decision = decision.model_copy(update={"assistant_message": "The hotel costs €17."})
    elif mutation == "unrequested":
        plan = PreparedRequestPlan.model_validate({**context.request_plan.model_dump(), "requested_resources": ["weather"], "place_search": None, "weather_scope": "trip"})
        context = context.model_copy(update={"request_plan": plan})
    with pytest.raises(ValueError, match=error):
        validate_prepared_decision(decision, context, records, evaluated_at=NOW)


@pytest.mark.parametrize("model", [PreparedConstraints, PreparedApplicationState])
def test_zero_unknown_positive_and_negative_budgets(model: type[PreparedConstraints] | type[PreparedApplicationState]) -> None:
    assert model(budget_amount=0, budget_currency="EUR").budget_amount == 0
    assert model().budget_amount is None
    assert model(budget_amount=10, budget_currency="EUR").budget_amount == 10
    with pytest.raises(ValueError):
        model(budget_amount=-1, budget_currency="EUR")
    with pytest.raises(ValueError):
        model(budget_amount=0)


def test_zero_unknown_and_currency_mismatch_are_not_false_affordability() -> None:
    _, _, records = schedule(1)
    record = records[0]
    assert verified_affordability(record, 0, "EUR") is None
    priced = ProviderEvidence.model_validate({**record.model_dump(), "quote_amount": Decimal("0.01"), "quote_currency": "EUR"})
    assert verified_affordability(priced, 0, "EUR") is False
    free = priced.model_copy(update={"quote_amount": Decimal(0)})
    assert verified_affordability(free, 0, "EUR") is True
    assert verified_affordability(priced, 100, "USD") is None
    assert verified_affordability(priced, None, None) is None


@pytest.mark.parametrize(
    "mutation,error",
    [
        ("missing_day", "complete_itinerary"),
        ("wrong_date", "itinerary_date"),
        ("reorder", "ordered_unique"),
        ("empty_day", "requires_activity"),
        ("repeat_activity", "scheduled_twice"),
        ("wrong_evidence_date", "not_eligible_on_day"),
        ("wrong_snapshot", "binding_mismatch"),
        ("wrong_request", "binding_mismatch"),
        ("wrong_location", "binding_mismatch"),
        ("stale", "not_current"),
        ("future_retrieval", "not_current"),
        ("missing_record", "exact_server_evidence"),
        ("changed_label", "exact_server_evidence"),
        ("fabricated_budget_flag", "verified_quote"),
    ],
)
def test_schedule_and_evidence_fail_closed(mutation: str, error: str) -> None:
    decision, context, records = schedule(2)
    if mutation == "missing_day":
        decision = decision.model_copy(update={"itinerary": decision.itinerary[:1]})
    elif mutation == "wrong_date":
        decision = decision.model_copy(update={"itinerary": [decision.itinerary[0].model_copy(update={"date": START + timedelta(days=1)}), decision.itinerary[1]]})
    elif mutation == "reorder":
        decision = decision.model_copy(update={"itinerary": list(reversed(decision.itinerary))})
    elif mutation == "empty_day":
        decision = decision.model_copy(update={"itinerary": [decision.itinerary[0].model_copy(update={"ordered_place_ids": []}), decision.itinerary[1]]})
    elif mutation == "repeat_activity":
        decision = decision.model_copy(
            update={"itinerary": [decision.itinerary[0], decision.itinerary[1].model_copy(update={"ordered_place_ids": decision.itinerary[0].ordered_place_ids})]}
        )
    elif mutation == "wrong_evidence_date":
        records[0] = records[0].model_copy(update={"eligible_dates": [START - timedelta(days=1)]})
    elif mutation in {"wrong_snapshot", "wrong_request", "wrong_location"}:
        field = {"wrong_snapshot": "snapshot_id", "wrong_request": "request_id", "wrong_location": "destination"}[mutation]
        records[0] = records[0].model_copy(update={field: "unrelated-record"})
    elif mutation == "stale":
        records[0] = records[0].model_copy(update={"expires_at": NOW})
    elif mutation == "future_retrieval":
        records[0] = records[0].model_copy(update={"retrieved_at": NOW + timedelta(seconds=1)})
    elif mutation == "missing_record":
        records = records[1:]
    else:
        resource = records[0].resource.model_copy(update={"label": "invented"} if mutation == "changed_label" else {"within_budget": True})
        context = context.model_copy(update={"available_resources": [resource, records[1].resource]})
        if mutation == "fabricated_budget_flag":
            records[0] = records[0].model_copy(update={"resource": resource})
    with pytest.raises(ValueError, match=error):
        validate_prepared_decision(decision, context, records, evaluated_at=NOW)


@pytest.mark.parametrize(
    "field,value,error",
    [
        ("provider", ProviderName.HOTELS, "provider_kind"),
        ("resource", GroundedResource(resource_id="hotel-wrong", kind=GroundingKind.PLACE, label="Wrong ID"), "kind_prefix"),
        ("provider_record_id", "", "at least 1"),
    ],
)
def test_external_identity_is_required_and_resource_specific(field: str, value: object, error: str) -> None:
    _, _, records = schedule(1)
    with pytest.raises(ValueError, match=error):
        ProviderEvidence.model_validate({**records[0].model_dump(), field: value})


def test_modification_preserves_other_days_and_rejects_unrequested_rewrite() -> None:
    decision, context, records = schedule(3)
    plan = PreparedRequestPlan.model_validate({**context.request_plan.model_dump(), "intent": "modify_itinerary", "requested_resources": [], "place_search": None})
    context = PreparedGroundedContext.model_validate({**context.model_dump(), "request_plan": plan, "existing_itinerary": decision.itinerary, "modified_days": [2]})
    decision = decision.model_copy(update={"intent": RequestIntent.MODIFY_ITINERARY})
    validate_prepared_decision(decision, context, records, evaluated_at=NOW)
    with pytest.raises(ValueError, match="untouched_day"):
        altered = decision.model_copy(update={"state": DecisionState.PARTIAL, "itinerary": decision.itinerary[1:]})
        validate_prepared_decision(altered, context, records, evaluated_at=NOW)


@pytest.mark.parametrize("reason", ["unsupported", "empty", "timeout", "malformed", "stale", "forecast_horizon"])
def test_failure_reasons_remain_distinct_and_cannot_be_ready(reason: str) -> None:
    decision, context, _ = schedule(1)
    context = PreparedGroundedContext.model_validate(
        {
            **context.model_dump(),
            "available_resources": [],
            "provider_states": {**context.provider_states, ProviderName.PLACES: ProviderState.UNAVAILABLE},
            "failure_reasons": {ProviderName.PLACES: reason},
        }
    )
    unavailable = decision.model_copy(update={"state": DecisionState.UNAVAILABLE, "itinerary": []})
    validate_prepared_decision(unavailable, context, [], evaluated_at=NOW)
    assert context.failure_reasons[ProviderName.PLACES] == reason
    with pytest.raises(ValueError):
        validate_prepared_decision(unavailable.model_copy(update={"state": DecisionState.READY}), context, [], evaluated_at=NOW)
