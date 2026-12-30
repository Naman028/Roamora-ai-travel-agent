from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median
from typing import Protocol

from pydantic import Field

from backend.fine_tuning.v2.candidate_contracts import (
    CandidateTask,
    GroundingKind,
    PreferenceCode,
    RequestIntent,
    RequestedResource,
    derive_required_missing_fields,
    validate_grounded_decision,
    validate_request_plan_policy,
)
from backend.fine_tuning.v2.candidate_data.contracts import (
    CandidateTrainingRecord,
    CanonicalCandidateScenario,
    ConstraintSourceKind,
    DatasetSplit,
    HistoryLanguageMode,
)
from backend.fine_tuning.v2.contracts import ProviderState, StrictModel


DEVELOPMENT_SUITE_PATH = Path("backend/evaluation/suites/v1/development.json")
REQUIRED_COVERAGE = frozenset(
    {
        "flight_only", "hotel_only", "weather_only", "event_only", "multi_resource",
        "flight_missing_required_information", "hotel_missing_required_information",
        "weather_missing_required_information", "general_travel_question", "out_of_scope",
        "full_trip_planning", "partial_trip_planning", "option_comparison", "option_selection",
        "multi_turn_modification", "provider_empty", "provider_timeout", "provider_unavailable",
        "provider_malformed", "partial_provider_failure", "complete_provider_failure",
        "no_budget", "vague_budget", "hard_budget", "impossible_budget", "reduced_walking",
        "unseen_destination_with_context", "resource_not_requested_negative",
        "wrong_resource_kind_temptation",
    }
)


class TokenizerProtocol(Protocol):
    chat_template: str | None

    def apply_chat_template(
        self,
        conversation: list[dict[str, str]],
        *,
        tokenize: bool,
        add_generation_prompt: bool,
    ) -> object: ...


class DistributionSummary(StrictModel):
    p50: int = Field(ge=0)
    p90: int = Field(ge=0)
    p95: int = Field(ge=0)
    maximum: int = Field(ge=0)


class CandidateDatasetReport(StrictModel):
    schema_version: str = "roamora_v2_candidate_dataset_report_v1"
    dataset_version: str
    canonical_scenario_count: int
    training_record_count: int
    train_count: int
    validation_count: int
    train_ratio: float = Field(ge=0, le=1)
    semantic_scenario_count: int
    localized_instance_count: int
    task_distribution: dict[str, int]
    language_distribution: dict[str, int]
    intent_distribution: dict[str, int]
    requested_resource_distribution: dict[str, int]
    input_style_distribution: dict[str, int]
    scenario_family_distribution: dict[str, int]
    multi_turn_count: int
    same_language_multi_turn_count: int
    code_switch_multi_turn_count: int
    hard_negative_count: int
    exact_duplicate_record_count: int
    normalized_prompt_duplicate_count: int
    near_duplicate_pair_count: int
    maximum_scenario_skeleton_concentration: float = Field(ge=0, le=1)
    maximum_response_skeleton_concentration: float = Field(ge=0, le=1)
    train_validation_family_leakage: list[str]
    development_contamination_exact: int
    development_contamination_near: int
    final_suite_accessed: bool
    hard_gate_violations: dict[str, int]
    per_language_train_coverage: dict[str, dict[str, int]]
    per_language_train_gaps: dict[str, list[str]]
    selection_position_distribution: dict[str, dict[str, int]]
    constraint_source_statistics: dict[str, int]
    budget_state_statistics: dict[str, int]
    preference_match_statistics: dict[str, int]
    provider_state_distribution: dict[str, int]
    unique_response_skeleton_count: int
    prompt_tokens: DistributionSummary
    completion_tokens: DistributionSummary
    total_tokens: DistributionSummary
    truncation_count: int
    completion_truncation_count: int
    tokenizer_id: str
    tokenizer_revision: str
    tokenizer_hash: str
    chat_template_hash: str
    max_length: int
    machine_validation_passed: bool
    experimental_only: bool
    fluent_human_review_complete: bool
    limitations: list[str]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def combined_hash(paths: tuple[Path, ...]) -> str:
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(path.as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _percentile(values: list[int], proportion: float) -> int:
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int((len(ordered) - 1) * proportion + 0.999999)))
    return ordered[index]


def _distribution(values: list[int]) -> DistributionSummary:
    if not values:
        return DistributionSummary(p50=0, p90=0, p95=0, maximum=0)
    return DistributionSummary(
        p50=int(median(values)),
        p90=_percentile(values, 0.90),
        p95=_percentile(values, 0.95),
        maximum=max(values),
    )


def _normalized(value: str) -> str:
    normalized = value.casefold()
    normalized = re.sub(r"\b\d{4}-\d{2}-\d{2}\b|\b\d+\b", " <number> ", normalized)
    normalized = re.sub(r"\b(?:flight|hotel|event|place|weather)-[a-z0-9-]+\b", " <resource> ", normalized)
    normalized = re.sub(r"[^\w\s<>]", " ", normalized, flags=re.UNICODE)
    return re.sub(r"\s+", " ", normalized).strip()


def _words(value: str) -> set[str]:
    return set(_normalized(value).split())


def _jaccard(left: str, right: str) -> float:
    left_words = _words(left)
    right_words = _words(right)
    if not left_words and not right_words:
        return 1.0
    return len(left_words & right_words) / len(left_words | right_words)


def _token_ids(tokenizer: TokenizerProtocol, messages: list[dict[str, str]]) -> list[int]:
    if not tokenizer.chat_template:
        raise ValueError("tokenizer_chat_template_required")
    encoded = tokenizer.apply_chat_template(
        messages,
        tokenize=True,
        add_generation_prompt=False,
    )
    if hasattr(encoded, "keys") and "input_ids" in encoded:
        raw_ids = encoded["input_ids"]
    else:
        raw_ids = encoded
    if not isinstance(raw_ids, list):
        try:
            raw_ids = raw_ids.tolist()
        except AttributeError as exc:
            raise TypeError("tokenizer_returned_unsupported_input_ids") from exc
    if raw_ids and isinstance(raw_ids[0], list):
        raw_ids = raw_ids[0]
    return [int(token) for token in raw_ids]


def _constraint_values(scenario: CanonicalCandidateScenario) -> dict[str, object]:
    values = scenario.request_target.extracted_constraints.model_dump(mode="json")
    result = {
        key: value
        for key, value in values.items()
        if key != "preferences" and value is not None
    }
    for preference in values["preferences"]:
        result[f"preferences.{preference}"] = preference
    return result


def _attribution_is_valid(scenario: CanonicalCandidateScenario, key: str, value: object) -> bool:
    attribution = scenario.constraint_attributions.get(key)
    if attribution is None:
        return False
    if attribution.source == ConstraintSourceKind.CURRENT_USER_MESSAGE:
        return attribution.evidence.casefold() in scenario.request_context.user_message.casefold()
    if attribution.source == ConstraintSourceKind.PRIOR_USER_MESSAGE:
        index = attribution.source_index
        return (
            index is not None
            and index < len(scenario.request_context.prior_user_messages)
            and attribution.evidence.casefold()
            in scenario.request_context.prior_user_messages[index].casefold()
        )
    if attribution.source == ConstraintSourceKind.REFERENCE_DATETIME:
        return (
            scenario.request_context.reference_datetime is not None
            and scenario.request_context.timezone is not None
        )
    state = scenario.request_context.application_state
    if state is None:
        return False
    if key.startswith("preferences."):
        return value in {item.value for item in state.preferences}
    return state.model_dump(mode="json").get(key) == value


def _selected_positions(
    scenario: CanonicalCandidateScenario,
) -> dict[str, list[int]]:
    if scenario.grounded_context is None or scenario.grounded_target is None:
        return {}
    selected_by_kind = {
        "flight": scenario.grounded_target.selections.flight_ids,
        "hotel": scenario.grounded_target.selections.hotel_ids,
        "event": scenario.grounded_target.selections.event_ids,
    }
    result: dict[str, list[int]] = {}
    for kind, selected_ids in selected_by_kind.items():
        options = [
            resource.resource_id
            for resource in scenario.grounded_context.available_resources
            if resource.kind.value == kind
        ]
        if len(options) < 2:
            continue
        result[kind] = [options.index(resource_id) + 1 for resource_id in selected_ids]
    return result


def _capability_tags(scenario: CanonicalCandidateScenario) -> set[str]:
    tags = set(scenario.coverage_tags)
    plan = scenario.request_target
    if plan.intent == RequestIntent.CLARIFY_REQUEST:
        tags.add("clarification")
    if plan.intent == RequestIntent.OUT_OF_SCOPE:
        tags.add("out_of_scope")
    if plan.intent == RequestIntent.CONVERSATION:
        tags.add("conversation")
    if plan.intent == RequestIntent.SELECT_OPTION:
        tags.add("option_selection")
    if plan.intent == RequestIntent.MODIFY_ITINERARY:
        tags.add("multi_turn_modification")
    if plan.intent == RequestIntent.PLAN_ITINERARY:
        tags.add("general_trip_planning")
    if len(plan.requested_resources) == 1:
        tags.add("narrow_resource_lookup")
    if plan.requested_resources:
        tags.add("resource_scoping")
    if scenario.grounded_target is not None and scenario.grounded_target.state.value in {"partial", "unavailable"}:
        tags.add("provider_failure")
    tags.add(scenario.input_style.value)
    return tags


def validate_candidate_dataset(
    scenarios: list[CanonicalCandidateScenario],
    records: list[CandidateTrainingRecord],
    *,
    tokenizer: TokenizerProtocol,
    tokenizer_id: str,
    tokenizer_revision: str,
    tokenizer_hash: str,
    max_length: int,
) -> CandidateDatasetReport:
    violations: Counter[str] = Counter()
    scenario_ids = [scenario.scenario_id for scenario in scenarios]
    record_ids = [record.record_id for record in records]
    violations["invalid_schema"] += len(scenario_ids) - len(set(scenario_ids))
    violations["invalid_schema"] += len(record_ids) - len(set(record_ids))

    observed_tags = {tag for scenario in scenarios for tag in scenario.coverage_tags}
    violations["coverage_gap"] += len(REQUIRED_COVERAGE - observed_tags)

    critical_behaviors = {
        "out_of_scope",
        "clarification",
        "flight_only",
        "hotel_only",
        "weather_only",
        "event_only",
        "multi_resource",
        "full_trip_planning",
        "partial_trip_planning",
        "provider_failure",
        "option_selection",
        "multi_turn_modification",
    }
    behavior_splits: defaultdict[str, set[DatasetSplit]] = defaultdict(set)
    for scenario in scenarios:
        tags = set(scenario.coverage_tags)
        if scenario.request_target.intent == RequestIntent.CLARIFY_REQUEST:
            tags.add("clarification")
        if scenario.request_target.intent == RequestIntent.OUT_OF_SCOPE:
            tags.add("out_of_scope")
        if scenario.grounded_target is not None and scenario.grounded_target.state.value in {"partial", "unavailable"}:
            tags.add("provider_failure")
        for behavior in critical_behaviors & tags:
            behavior_splits[behavior].add(scenario.split)
    violations["critical_behavior_split_gap"] += sum(
        behavior_splits[behavior] != {DatasetSplit.TRAIN, DatasetSplit.VALIDATION}
        for behavior in critical_behaviors
    )

    constraint_sources: Counter[str] = Counter()
    budget_states: Counter[str] = Counter()
    preference_stats: Counter[str] = Counter()
    provider_states: Counter[str] = Counter()
    position_counts: defaultdict[str, Counter[str]] = defaultdict(Counter)
    failure_markers = (
        "timed out", "timeout", "no hotels came back", "service is down",
        "result looks broken", "providers failed", "anbieter hat", "a expiré",
        "indisponible", "não respondeu", "agotó", "ไม่ตอบ",
    )
    temporal_trip_markers = (
        "during", "while i'm there", "for my visit", "bei meinem besuch", "dann",
        "pendant", "ces dates", "durante", "in quei giorni", "nesses dias",
        "quando eu estiver", "जब", "durante mi viaje", "cuando esté", "ระหว่าง",
    )
    for scenario in scenarios:
        values = _constraint_values(scenario)
        expected_keys = set(values)
        actual_keys = set(scenario.constraint_attributions)
        if expected_keys != actual_keys:
            violations["unsupported_constraint_injection"] += len(expected_keys ^ actual_keys)
        for key, value in values.items():
            attribution = scenario.constraint_attributions.get(key)
            if attribution is not None:
                constraint_sources[attribution.source.value] += 1
            if not _attribution_is_valid(scenario, key, value):
                violations["unsupported_constraint_injection"] += 1
                if key in {"departure_date", "return_date", "check_in", "check_out"}:
                    violations["hidden_date_injection"] += 1

        message = scenario.request_context.user_message.casefold()
        has_relative = "relative_date_with_reference" in scenario.coverage_tags
        if has_relative and (
            scenario.request_context.reference_datetime is None
            or scenario.request_context.timezone is None
        ):
            violations["unresolved_relative_date"] += 1
            violations["unresolved_hidden_relative_date"] += 1

        plan = scenario.request_target
        dates = plan.extracted_constraints
        has_date_window = any((dates.departure_date, dates.return_date, dates.check_in, dates.check_out))
        if RequestedResource.WEATHER in plan.requested_resources:
            is_now = any(marker in message for marker in ("right now", "gerade", "maintenant", "adesso", "agora", "अभी", "ahora", "ตอนนี้"))
            trip_temporal = any(marker in message for marker in temporal_trip_markers)
            if plan.intent != RequestIntent.CLARIFY_REQUEST and not is_now and trip_temporal and not has_date_window:
                violations["weather_temporal_ambiguity"] += 1
        if RequestedResource.EVENTS in plan.requested_resources:
            trip_temporal = any(marker in message for marker in temporal_trip_markers)
            if plan.intent != RequestIntent.CLARIFY_REQUEST and trip_temporal and not has_date_window:
                violations["event_temporal_ambiguity"] += 1

        if any(marker in message for marker in failure_markers):
            if scenario.history_language_mode != HistoryLanguageMode.CODE_SWITCHING:
                violations["provider_failure_lifecycle_violation"] += 1

        budget = plan.extracted_constraints
        has_budget = budget.budget_amount is not None or budget.budget_constraint is not None
        budget_states["authoritative_budget" if has_budget else "no_budget"] += 1
        if scenario.grounded_context is not None:
            provider_states.update(
                state.value for state in scenario.grounded_context.provider_states.values()
            )
            for resource in scenario.grounded_context.available_resources:
                if not has_budget and resource.within_budget is not None:
                    violations["no_budget_within_budget_value"] += 1
                if resource.within_budget is not None:
                    budget_states[f"within_budget_{str(resource.within_budget).lower()}"] += 1
                matches = {str(value) for value in resource.preference_matches}
                preferences = {value.value for value in budget.preferences}
                preference_stats["resource_matches"] += len(matches)
                if matches - preferences:
                    violations["invented_preference_match"] += len(matches - preferences)
            selected_ids = {
                *scenario.grounded_target.selections.flight_ids,
                *scenario.grounded_target.selections.hotel_ids,
                *scenario.grounded_target.selections.event_ids,
                *(item for day in scenario.grounded_target.itinerary for item in day.ordered_place_ids),
                *(item for day in scenario.grounded_target.itinerary for item in day.event_ids),
            } if scenario.grounded_target is not None else set()
            resources_by_id = {resource.resource_id: resource for resource in scenario.grounded_context.available_resources}
            for selected_id in selected_ids:
                selected = resources_by_id.get(selected_id)
                if selected is None or not selected.usable:
                    violations["invalid_selected_provider_state"] += 1
                    continue
                if selected.kind == GroundingKind.PLACE:
                    selected_state = scenario.grounded_context.place_state
                else:
                    selected_state = scenario.grounded_context.provider_states[RequestedResource(selected.kind.value + "s") if selected.kind != GroundingKind.WEATHER else RequestedResource.WEATHER]
                if selected_state not in {ProviderState.SUCCESS, ProviderState.NOT_REQUESTED}:
                    violations["invalid_selected_provider_state"] += 1
            for kind, positions in _selected_positions(scenario).items():
                for position in positions:
                    position_counts[kind][str(position)] += 1

        if "successful_hotel_only" == scenario.scenario_family and PreferenceCode.QUIET not in budget.preferences:
            violations["missed_explicit_critical_preference"] += 1
        if "reduced_walking" in scenario.coverage_tags and not {
            PreferenceCode.ACCESSIBLE, PreferenceCode.REDUCED_WALKING
        } <= set(budget.preferences):
            violations["missed_explicit_critical_preference"] += 1
        combined_assistant = " ".join(
            item for item in (
                plan.assistant_message,
                scenario.grounded_target.assistant_message if scenario.grounded_target else None,
            ) if item
        ).casefold()
        if has_budget and any(token in combined_assistant for token in (" + ", " = ", "total is", "sum is")):
            violations["model_owned_budget_arithmetic"] += 1

    for kind, counts in position_counts.items():
        total = sum(counts.values())
        if total and (len(counts) < 2 or max(counts.values()) / total > 0.80):
            violations["systematic_selection_position_bias"] += 1

    permutation_groups: defaultdict[str, list[CanonicalCandidateScenario]] = defaultdict(list)
    for scenario in scenarios:
        if scenario.permutation_group:
            permutation_groups[scenario.permutation_group].append(scenario)
    for group in permutation_groups.values():
        if len(group) != 2:
            violations["resource_permutation_invariance_failure"] += 1
            continue
        semantic_resources: list[list[dict[str, object]]] = []
        selected_labels: list[set[str]] = []
        orders: list[list[str]] = []
        for scenario in group:
            assert scenario.grounded_context is not None and scenario.grounded_target is not None
            resources = scenario.grounded_context.available_resources
            semantic_resources.append(sorted(
                [resource.model_dump(mode="json", exclude={"resource_id"}) for resource in resources],
                key=lambda value: (str(value["kind"]), str(value["label"])),
            ))
            by_id = {resource.resource_id: resource.label for resource in resources}
            selected = [
                *scenario.grounded_target.selections.flight_ids,
                *scenario.grounded_target.selections.hotel_ids,
                *scenario.grounded_target.selections.event_ids,
            ]
            selected_labels.append({by_id[item] for item in selected})
            orders.append([resource.label for resource in resources])
        if semantic_resources[0] != semantic_resources[1] or selected_labels[0] != selected_labels[1] or orders[0] == orders[1]:
            violations["resource_permutation_invariance_failure"] += 1

    required_language_capabilities = {
        "resource_scoping", "clarification", "narrow_resource_lookup", "general_trip_planning",
        "option_selection", "multi_turn_modification", "provider_failure", "out_of_scope",
        "conversation", "broken_grammar", "shorthand", "typos", "asr_like",
    }
    per_language_coverage: dict[str, dict[str, int]] = {}
    per_language_gaps: dict[str, list[str]] = {}
    for language in sorted({scenario.language for scenario in scenarios}):
        counts: Counter[str] = Counter()
        for scenario in scenarios:
            if scenario.language == language and scenario.split == DatasetSplit.TRAIN:
                counts.update(_capability_tags(scenario))
        per_language_coverage[language] = dict(sorted(counts.items()))
        gaps = sorted(required_language_capabilities - set(counts))
        per_language_gaps[language] = gaps
        violations["per_language_critical_training_gap"] += len(gaps)

    scenario_family_splits: defaultdict[str, set[DatasetSplit]] = defaultdict(set)
    for scenario in scenarios:
        scenario_family_splits[scenario.scenario_family].add(scenario.split)
    violations["train_validation_semantic_template_leakage"] += sum(
        len(splits) > 1 for splits in scenario_family_splits.values()
    )
    violations["multilingual_history_mismatch_unless_tagged"] += sum(
        scenario.multi_turn
        and scenario.history_language_mode not in {HistoryLanguageMode.SAME_LANGUAGE, HistoryLanguageMode.CODE_SWITCHING}
        for scenario in scenarios
    )

    for scenario in scenarios:
        plan = scenario.request_target
        try:
            validate_request_plan_policy(plan, scenario.request_context)
        except ValueError:
            violations["contextual_request_policy_violation"] += 1
        if "deterministic_required_fields" in scenario.coverage_tags:
            if plan.intent != RequestIntent.RESOURCE_LOOKUP or plan.missing_essential_fields:
                violations["deterministic_required_field_target_leakage"] += 1
            if not derive_required_missing_fields(plan, scenario.request_context):
                violations["deterministic_required_field_policy_mismatch"] += 1
        if plan.intent == RequestIntent.OUT_OF_SCOPE and plan.requested_resources:
            violations["out_of_scope_provider_call_target"] += 1
        if scenario.grounded_context is not None and scenario.grounded_target is not None:
            if scenario.grounded_context.current_user_message != scenario.request_context.user_message:
                violations["grounded_current_message_mismatch"] += 1
            try:
                validate_grounded_decision(scenario.grounded_target, scenario.grounded_context)
            except ValueError as exc:
                message = str(exc)
                if "unknown_grounding_id" in message:
                    violations["unknown_grounding_id"] += 1
                elif "wrong_kind_grounding_id" in message:
                    violations["wrong_kind_id"] += 1
                elif "resource_scope_violation" in message:
                    violations["requested_resource_scope_contradiction"] += 1
                elif "authoritative_fact" in message:
                    violations["unsupported_authoritative_fact"] += 1
                else:
                    violations["semantic_contradiction"] += 1
            if plan.intent == RequestIntent.CLARIFY_REQUEST and (
                scenario.grounded_target.itinerary
                or scenario.grounded_target.selections != scenario.grounded_target.selections.model_construct()
            ):
                violations["clarification_final_decision_contradiction"] += 1

    family_splits: defaultdict[str, set[str]] = defaultdict(set)
    for record in records:
        family_splits[record.generation_family].add(record.split.value)
    leakage = sorted(family for family, splits in family_splits.items() if len(splits) > 1)
    violations["train_validation_family_leakage"] += len(leakage)

    request_records = [record for record in records if record.task == CandidateTask.REQUEST_PLAN]
    user_messages = [json.loads(record.prompt[1].content)["user_message"] for record in request_records]
    normalized_prompts = [
        (record.language, record.task.value, _normalized(message))
        for record, message in zip(request_records, user_messages, strict=True)
    ]
    normalized_duplicates = len(normalized_prompts) - len(set(normalized_prompts))
    near_pairs = 0
    for index, record in enumerate(request_records):
        for other_index in range(index + 1, len(request_records)):
            other = request_records[other_index]
            if record.language != other.language:
                continue
            if _jaccard(user_messages[index], user_messages[other_index]) >= 0.88:
                near_pairs += 1

    development = json.loads(DEVELOPMENT_SUITE_PATH.read_text(encoding="utf-8"))
    development_messages = [
        turn["message"]
        for case in development["cases"]
        for turn in case["turns"]
    ]
    contamination_exact = 0
    contamination_near = 0
    normalized_development = {_normalized(message) for message in development_messages}
    for message in user_messages:
        normalized = _normalized(message)
        if normalized in normalized_development:
            contamination_exact += 1
        elif any(_jaccard(message, benchmark) >= 0.90 for benchmark in development_messages):
            contamination_near += 1
    violations["development_contamination"] += contamination_exact + contamination_near

    prompt_counts: list[int] = []
    completion_counts: list[int] = []
    total_counts: list[int] = []
    completion_truncation = 0
    for record in records:
        prompt_messages = [message.model_dump() for message in record.prompt]
        completion_messages = [message.model_dump() for message in record.completion]
        prompt_count = len(_token_ids(tokenizer, prompt_messages))
        completion_count = len(_token_ids(tokenizer, completion_messages))
        total_count = len(_token_ids(tokenizer, [*prompt_messages, *completion_messages]))
        prompt_counts.append(prompt_count)
        completion_counts.append(completion_count)
        total_counts.append(total_count)
        if total_count > max_length:
            completion_truncation += 1
    violations["completion_truncation"] += completion_truncation

    scenario_skeletons = Counter(_normalized(message) for message in user_messages)
    response_skeletons = Counter(
        _normalized(message)
        for record in records
        if (message := json.loads(record.completion[0].content).get("assistant_message"))
    )
    max_scenario_concentration = max(scenario_skeletons.values(), default=0) / max(1, len(user_messages))
    max_response_concentration = max(response_skeletons.values(), default=0) / max(1, len(records))
    if max_scenario_concentration > 0.05:
        violations["high_scenario_template_concentration"] += 1
    if max_response_concentration > 0.08:
        violations["high_response_template_concentration"] += 1
        violations["assistant_response_template_overconcentration"] += 1
    if normalized_duplicates:
        violations["normalized_prompt_duplicate"] += normalized_duplicates

    hard_gates = {
        key: int(violations.get(key, 0))
        for key in (
            "invalid_schema", "coverage_gap", "semantic_contradiction", "unknown_grounding_id",
            "wrong_kind_id", "unsupported_authoritative_fact", "unsupported_price",
            "unsupported_coordinate", "unsupported_route_metric", "unsupported_provider_claim",
            "clarification_final_decision_contradiction", "arbitrary_budget_creation",
            "requested_resource_scope_contradiction", "out_of_scope_provider_call_target",
            "train_validation_family_leakage", "development_contamination",
            "completion_truncation", "high_scenario_template_concentration",
            "high_response_template_concentration", "normalized_prompt_duplicate",
            "critical_behavior_split_gap",
            "grounded_current_message_mismatch",
            "unsupported_constraint_injection", "hidden_date_injection",
            "unresolved_relative_date", "unresolved_hidden_relative_date",
            "invalid_calendar_date", "weather_temporal_ambiguity",
            "event_temporal_ambiguity", "provider_failure_lifecycle_violation",
            "no_budget_within_budget_value", "model_owned_budget_arithmetic",
            "invented_preference_match", "missed_explicit_critical_preference",
            "resource_permutation_invariance_failure", "systematic_selection_position_bias",
            "invalid_selected_provider_state", "multilingual_history_mismatch_unless_tagged",
            "per_language_critical_training_gap", "train_validation_semantic_template_leakage",
            "assistant_response_template_overconcentration",
            "contextual_request_policy_violation",
            "deterministic_required_field_target_leakage",
            "deterministic_required_field_policy_mismatch",
        )
    }
    machine_passed = all(count == 0 for count in hard_gates.values())

    intent_distribution = Counter(scenario.request_target.intent.value for scenario in scenarios)
    requested_distribution = Counter(
        resource.value for scenario in scenarios for resource in scenario.request_target.requested_resources
    )
    return CandidateDatasetReport(
        dataset_version=scenarios[0].dataset_version if scenarios else "",
        canonical_scenario_count=len(scenarios),
        training_record_count=len(records),
        train_count=sum(record.split == DatasetSplit.TRAIN for record in records),
        validation_count=sum(record.split == DatasetSplit.VALIDATION for record in records),
        train_ratio=(
            sum(record.split == DatasetSplit.TRAIN for record in records) / len(records)
            if records else 0.0
        ),
        semantic_scenario_count=len({scenario.scenario_family for scenario in scenarios}),
        localized_instance_count=len(scenarios),
        task_distribution=dict(sorted(Counter(record.task.value for record in records).items())),
        language_distribution=dict(sorted(Counter(record.language for record in records).items())),
        intent_distribution=dict(sorted(intent_distribution.items())),
        requested_resource_distribution=dict(sorted(requested_distribution.items())),
        input_style_distribution=dict(sorted(Counter(record.input_style.value for record in records).items())),
        scenario_family_distribution=dict(sorted(Counter(record.scenario_family for record in records).items())),
        multi_turn_count=sum(record.multi_turn for record in records),
        same_language_multi_turn_count=sum(
            record.multi_turn
            for record in records
            if next(item for item in scenarios if item.scenario_id == record.scenario_id).history_language_mode
            == HistoryLanguageMode.SAME_LANGUAGE
        ),
        code_switch_multi_turn_count=sum(
            record.multi_turn
            for record in records
            if next(item for item in scenarios if item.scenario_id == record.scenario_id).history_language_mode
            == HistoryLanguageMode.CODE_SWITCHING
        ),
        hard_negative_count=sum(record.hard_negative for record in records),
        exact_duplicate_record_count=len(record_ids) - len(set(record_ids)),
        normalized_prompt_duplicate_count=normalized_duplicates,
        near_duplicate_pair_count=near_pairs,
        maximum_scenario_skeleton_concentration=max_scenario_concentration,
        maximum_response_skeleton_concentration=max_response_concentration,
        train_validation_family_leakage=leakage,
        development_contamination_exact=contamination_exact,
        development_contamination_near=contamination_near,
        final_suite_accessed=False,
        hard_gate_violations=hard_gates,
        per_language_train_coverage=per_language_coverage,
        per_language_train_gaps=per_language_gaps,
        selection_position_distribution={
            kind: dict(sorted(counts.items())) for kind, counts in sorted(position_counts.items())
        },
        constraint_source_statistics=dict(sorted(constraint_sources.items())),
        budget_state_statistics=dict(sorted(budget_states.items())),
        preference_match_statistics=dict(sorted(preference_stats.items())),
        provider_state_distribution=dict(sorted(provider_states.items())),
        unique_response_skeleton_count=len(response_skeletons),
        prompt_tokens=_distribution(prompt_counts),
        completion_tokens=_distribution(completion_counts),
        total_tokens=_distribution(total_counts),
        truncation_count=sum(count > max_length for count in total_counts),
        completion_truncation_count=completion_truncation,
        tokenizer_id=tokenizer_id,
        tokenizer_revision=tokenizer_revision,
        tokenizer_hash=tokenizer_hash,
        chat_template_hash=sha256_text(tokenizer.chat_template or ""),
        max_length=max_length,
        machine_validation_passed=machine_passed,
        experimental_only=True,
        fluent_human_review_complete=False,
        limitations=[
            "All structured truth is deterministic, while natural-language text was authored by Codex during design.",
            "Codex review is not fluent human review; multilingual production claims and promotion remain prohibited.",
            "Only the Stage 1 development suite was used for contamination checks; protected final raw cases were not accessed.",
        ],
    )
