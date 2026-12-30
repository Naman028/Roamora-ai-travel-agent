from __future__ import annotations

import pytest

from backend.fine_tuning.v2.candidate_contracts import (
    DecisionState,
    ExtractedRequestConstraints,
    GroundedDecisionContext,
    GroundedDecisionV2,
    GroundedResource,
    GroundingKind,
    MissingEssentialField,
    RequestPlanningContext,
    RequestIntent,
    RequestedResource,
    RequestPlanV2,
    ResourceSelections,
    VisiblePlanningState,
    derive_required_missing_fields,
    validate_request_plan_policy,
    validate_grounded_decision,
)
from backend.fine_tuning.v2.contracts import ProviderState


def _plan(*, resources: list[RequestedResource]) -> RequestPlanV2:
    return RequestPlanV2(
        schema_version="roamora_request_plan_v2",
        intent=RequestIntent.RESOURCE_LOOKUP,
        requested_resources=resources,
        response_language="en",
        extracted_constraints=ExtractedRequestConstraints(destination="Tartu"),
        missing_essential_fields=[],
        assistant_message=None,
    )


def _context(plan: RequestPlanV2) -> GroundedDecisionContext:
    return GroundedDecisionContext(
        schema_version="roamora_grounded_context_v2",
        request_id="candidate-contract-test",
        current_user_message="Use the known flight.",
        request_plan=plan,
        provider_states={
            RequestedResource.FLIGHTS: ProviderState.SUCCESS,
            RequestedResource.HOTELS: ProviderState.NOT_REQUESTED,
            RequestedResource.WEATHER: ProviderState.NOT_REQUESTED,
            RequestedResource.EVENTS: ProviderState.NOT_REQUESTED,
        },
        place_state=ProviderState.NOT_REQUESTED,
        available_resources=[
            GroundedResource(resource_id="flight-known-1", kind=GroundingKind.FLIGHT, label="Known flight"),
            GroundedResource(resource_id="hotel-tempting-1", kind=GroundingKind.HOTEL, label="Tempting hotel"),
        ],
    )


def test_non_provider_intents_cannot_request_provider_resources() -> None:
    with pytest.raises(ValueError, match="non_provider_intent_must_not_request_resources"):
        RequestPlanV2(
            schema_version="roamora_request_plan_v2",
            intent=RequestIntent.OUT_OF_SCOPE,
            requested_resources=[RequestedResource.FLIGHTS],
            response_language="en",
            extracted_constraints=ExtractedRequestConstraints(),
            assistant_message="I can help with travel questions.",
        )


def test_flight_only_decision_rejects_unrequested_hotel() -> None:
    context = _context(_plan(resources=[RequestedResource.FLIGHTS]))
    decision = GroundedDecisionV2(
        schema_version="roamora_grounded_decision_v2",
        intent=RequestIntent.RESOURCE_LOOKUP,
        state=DecisionState.READY,
        response_language="en",
        assistant_message="I used the supplied choice.",
        selections=ResourceSelections(hotel_ids=["hotel-tempting-1"]),
    )

    with pytest.raises(ValueError, match="resource_scope_violation:hotels"):
        validate_grounded_decision(decision, context)


def test_typed_selection_rejects_wrong_kind_identifier() -> None:
    context = _context(_plan(resources=[RequestedResource.FLIGHTS]))
    decision = GroundedDecisionV2(
        schema_version="roamora_grounded_decision_v2",
        intent=RequestIntent.RESOURCE_LOOKUP,
        state=DecisionState.READY,
        response_language="en",
        assistant_message="I used the supplied choice.",
        selections=ResourceSelections(flight_ids=["hotel-tempting-1"]),
    )

    with pytest.raises(ValueError, match="wrong_kind_grounding_id"):
        validate_grounded_decision(decision, context)


def test_unavailable_decision_cannot_select_an_option() -> None:
    with pytest.raises(ValueError, match="terminal_nondecision_state_must_not_select_resources"):
        GroundedDecisionV2(
            schema_version="roamora_grounded_decision_v2",
            intent=RequestIntent.RESOURCE_LOOKUP,
            state=DecisionState.UNAVAILABLE,
            response_language="en",
            assistant_message="No grounded result is available.",
            selections=ResourceSelections(flight_ids=["flight-known-1"]),
        )


def test_grounded_stage_observes_current_selection_and_modification_messages() -> None:
    module = pytest.importorskip("backend.fine_tuning.v2.candidate_data.scenarios", reason="run-002 texts are not public")
    scenarios = module.build_candidate_scenarios()
    selection = next(item for item in scenarios if item.scenario_family == "option_selection")
    modification = next(item for item in scenarios if item.scenario_family == "multi_turn_modification")
    assert "second" in selection.grounded_context.current_user_message.casefold() or selection.language != "en"
    assert selection.grounded_context.current_user_message == selection.request_context.user_message
    assert modification.grounded_context.current_user_message == modification.request_context.user_message
    assert modification.grounded_context.existing_selections.hotel_ids == modification.grounded_target.selections.hotel_ids


def test_grounded_decision_binds_intent_and_language() -> None:
    context = _context(_plan(resources=[RequestedResource.FLIGHTS]))
    wrong_language = GroundedDecisionV2(
        schema_version="roamora_grounded_decision_v2",
        intent=RequestIntent.RESOURCE_LOOKUP,
        state=DecisionState.READY,
        response_language="de",
        assistant_message="Eine Option.",
        selections=ResourceSelections(flight_ids=["flight-known-1"]),
    )
    with pytest.raises(ValueError, match="grounded_language_must_match_request_plan"):
        validate_grounded_decision(wrong_language, context)


def test_failed_provider_resource_is_not_selectable() -> None:
    plan = _plan(resources=[RequestedResource.FLIGHTS])
    context = _context(plan).model_copy(update={"provider_states": {**_context(plan).provider_states, RequestedResource.FLIGHTS: ProviderState.TIMEOUT}})
    decision = GroundedDecisionV2(
        schema_version="roamora_grounded_decision_v2",
        intent=RequestIntent.RESOURCE_LOOKUP,
        state=DecisionState.READY,
        response_language="en",
        assistant_message="I kept the grounded choice.",
        selections=ResourceSelections(flight_ids=["flight-known-1"]),
    )
    with pytest.raises(ValueError, match="unusable_grounding_id"):
        validate_grounded_decision(decision, context)


def test_provider_routing_message_is_absent_but_direct_message_is_required() -> None:
    assert _plan(resources=[RequestedResource.FLIGHTS]).assistant_message is None
    with pytest.raises(ValueError, match="direct_response_intent_requires_assistant_message"):
        RequestPlanV2(
            schema_version="roamora_request_plan_v2",
            intent=RequestIntent.CONVERSATION,
            requested_resources=[],
            response_language="en",
            extracted_constraints=ExtractedRequestConstraints(),
            assistant_message=None,
        )


def test_empty_plan_scope_requires_visible_provider_free_planning_inputs() -> None:
    plan = RequestPlanV2(
        schema_version="roamora_request_plan_v2",
        intent=RequestIntent.PLAN_ITINERARY,
        requested_resources=[],
        response_language="en",
        extracted_constraints=ExtractedRequestConstraints(),
    )
    context = RequestPlanningContext(
        schema_version="roamora_request_planning_context_v2",
        request_id="empty-plan-policy",
        user_message="Arrange the places already on my trip.",
    )

    with pytest.raises(ValueError, match="plan_requires_provider_scope_or_visible_planning_inputs"):
        validate_request_plan_policy(plan, context)

    validate_request_plan_policy(
        plan,
        context.model_copy(update={"visible_planning_state": VisiblePlanningState(place_ids=["place-known-1"])}),
    )


def test_backend_derives_structural_flight_prerequisites_from_combined_state() -> None:
    plan = RequestPlanV2(
        schema_version="roamora_request_plan_v2",
        intent=RequestIntent.RESOURCE_LOOKUP,
        requested_resources=[RequestedResource.FLIGHTS],
        response_language="en",
        extracted_constraints=ExtractedRequestConstraints(departure_date="2026-10-14"),
    )
    context = RequestPlanningContext(
        schema_version="roamora_request_planning_context_v2",
        request_id="derive-flight-fields",
        user_message="Find a flight tomorrow.",
    )

    assert derive_required_missing_fields(plan, context) == [
        MissingEssentialField.ORIGIN,
        MissingEssentialField.DESTINATION,
    ]
