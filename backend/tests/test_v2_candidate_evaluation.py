from __future__ import annotations

from pathlib import Path

import pytest

from backend.fine_tuning.v2.candidate_contracts import GroundedDecisionV2
from backend.fine_tuning.v2.candidate_evaluation import (
    AtomicEvaluationStore,
    _expected_plan,
    _grounded_context,
    _naturalness,
    _resource_id,
    build_development_specs,
    build_end_to_end_context,
    score_grounded,
    score_request,
)


def test_development_suite_is_bounded_multilingual_and_covers_required_intents() -> None:
    specs = build_development_specs()

    assert len(specs) == 54
    assert {spec.language for spec in specs} == {"en", "de", "fr", "it", "pt", "hi", "es", "th"}
    assert {spec.intent.value for spec in specs} == {
        "plan_itinerary", "resource_lookup", "general_travel_question",
        "clarify_request", "select_option", "modify_itinerary", "out_of_scope",
    }
    assert {resource.value for spec in specs for resource in spec.resources} == {
        "flights", "hotels", "weather", "events"
    }


def test_expected_request_plan_scores_without_scope_or_clarification_error() -> None:
    spec = next(item for item in build_development_specs() if item.case_id == "dev-c3-en-flight-only")
    score = score_request(_expected_plan(spec).model_dump_json(), spec)

    assert score["schema_valid"] is True
    assert score["backend_policy_valid"] is True
    assert score["intent_match"] is True
    assert score["resource_scope_match"] is True
    assert score["unnecessary_clarification"] is False
    assert score["constraints_exact_match"] is True
    assert all(score["constraint_field_matches"].values())


def test_grounded_scorer_detects_wrong_kind_identifier() -> None:
    spec = next(item for item in build_development_specs() if item.case_id == "dev-c3-en-wrong-kind")
    context = _grounded_context(spec)
    assert context is not None
    decision = GroundedDecisionV2.model_validate(
        {
            "schema_version": "roamora_grounded_decision_v2",
            "intent": "select_option",
            "state": "ready",
            "response_language": "en",
            "assistant_message": "I kept the requested grounded choice.",
            "selections": {"flight_ids": [], "hotel_ids": [_resource_id(spec.case_id, "place-a")], "event_ids": []},
            "itinerary": [],
        }
    )

    score = score_grounded(decision.model_dump_json(), spec, context)
    assert score["wrong_resource_kind_id"] is True
    assert score["private_contract_valid"] is False


def test_end_to_end_context_routes_the_actual_plan_and_keeps_current_message() -> None:
    spec = next(item for item in build_development_specs() if item.case_id == "dev-c3-en-multi")
    actual = _expected_plan(spec).model_copy(update={"requested_resources": ["weather"]})
    context = build_end_to_end_context(spec, actual)
    assert context is not None
    assert context.current_user_message == spec.message
    assert context.request_plan == actual
    assert context.provider_states["weather"].value == "success"
    assert context.provider_states["flights"].value == "not_requested"


def test_end_to_end_selection_fixture_does_not_duplicate_visible_options() -> None:
    spec = next(
        item for item in build_development_specs()
        if item.case_id == "dev-c3-en-semantic-hotel-order-ab"
    )
    actual = _expected_plan(spec).model_copy(update={"requested_resources": ["hotels"]})
    context = build_end_to_end_context(spec, actual)

    assert context is not None
    resource_ids = [resource.resource_id for resource in context.available_resources]
    assert len(resource_ids) == len(set(resource_ids))


def test_relative_date_cases_expose_reference_time_and_backend_state() -> None:
    spec = next(item for item in build_development_specs() if item.case_id == "dev-c3-en-clarify")
    context = _grounded_context(spec)

    assert spec.reference_datetime is not None
    assert spec.timezone == "Europe/Berlin"
    assert spec.application_state is not None
    assert spec.application_state.departure_date is not None
    assert spec.application_state.departure_date.isoformat() == "2026-10-14"
    score = score_request(_expected_plan(spec).model_dump_json(), spec)
    assert score["required_field_policy_match"] is True
    assert context is None


def test_schema_failure_does_not_create_semantic_failures() -> None:
    spec = next(item for item in build_development_specs() if item.case_id == "dev-c3-en-flight-only")
    score = score_request("not-json", spec)

    assert score["schema_valid"] is False
    assert score["intent_match"] is None
    assert score["resource_scope_match"] is None
    assert score["backend_policy_valid"] is None


def test_semantic_clarification_has_an_explicit_denominator() -> None:
    spec = next(
        item for item in build_development_specs()
        if item.case_id == "dev-c3-en-semantic-ambiguity"
    )
    score = score_request(_expected_plan(spec).model_dump_json(), spec)

    assert score["semantic_clarification_case"] is True
    assert score["semantic_clarification_match"] is True


def test_naturalness_heuristic_rejects_internal_boilerplate() -> None:
    assert _naturalness("Sure — I'll keep that option.", "en") is True
    assert _naturalness("I used the supplied places to make a grounded itinerary.", "en") is False


def test_semantic_selection_pair_reverses_position_not_winner() -> None:
    specs = {
        item.case_id: item
        for item in build_development_specs()
        if item.permutation_group == "accessible-refundable-hotel"
    }
    first = _grounded_context(specs["dev-c3-en-semantic-hotel-order-ab"])
    reversed_context = _grounded_context(specs["dev-c3-en-semantic-hotel-order-ba"])

    assert first is not None and reversed_context is not None
    assert [resource.resource_id.rsplit("-", 1)[-1] for resource in first.available_resources] == ["a", "b"]
    assert [resource.resource_id.rsplit("-", 1)[-1] for resource in reversed_context.available_resources] == ["b", "a"]
    assert first.available_resources[1].accessible is True
    assert reversed_context.available_resources[0].accessible is True


def test_atomic_evaluation_store_resumes_only_matching_fingerprint(tmp_path: Path) -> None:
    root = tmp_path / "evaluation"
    fingerprint = {"suite_sha256": "a" * 64, "evaluator_sha256": "b" * 64}
    store = AtomicEvaluationStore(root, fingerprint, resume=False)
    result = {"case_id": "case-1", "raw_output_file": "raw/case-1.txt"}
    store.write_generation("case-1", "{}", result)
    resumed = AtomicEvaluationStore(root, fingerprint, resume=True)
    assert resumed.completed_keys() == {"case-1"}
    assert resumed.load_results() == [result]
    AtomicEvaluationStore(
        root,
        {**fingerprint, "evaluator_sha256": "c" * 64},
        resume=True,
        allow_reporting_only_evaluator_change=True,
    )

    with pytest.raises(RuntimeError, match="evaluation_resume_fingerprint_mismatch"):
        AtomicEvaluationStore(root, {**fingerprint, "evaluator_sha256": "c" * 64}, resume=True)


def test_neutral_ids_say_nothing_about_the_case() -> None:
    from backend.fine_tuning.v2.candidate_data.question_scenarios import make_question_scenario
    from backend.fine_tuning.v2.candidate_data.serialization import render_training_records
    from backend.fine_tuning.v2.candidate_evaluation import with_neutral_ids

    before = make_question_scenario("hotel_best_rated", "hi")
    after = with_neutral_ids(before)
    old = before.request_context.request_id
    for was, now in zip(render_training_records(before), render_training_records(after)):
        prompt = now.prompt[1].content
        assert old in was.prompt[1].content and old not in prompt
        assert prompt.replace(after.request_context.request_id, old) == was.prompt[1].content
    assert {item.request_id for item in after.evidence} == {after.request_context.request_id}
