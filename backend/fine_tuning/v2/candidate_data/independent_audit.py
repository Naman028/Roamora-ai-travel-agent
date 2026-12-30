from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median
from typing import Any

from backend.fine_tuning.v2.candidate_contracts import (
    CandidateTask,
    GroundedDecisionContext,
    GroundedDecisionV2,
    RequestIntent,
    RequestPlanV2,
    derive_required_missing_fields,
    validate_request_plan_policy,
)
from backend.fine_tuning.v2.candidate_data.contracts import (
    CandidateTrainingRecord,
    CanonicalCandidateScenario,
)


DEFAULT_DATASET = Path("backend/fine_tuning/outputs/v2/runs/run-002/dataset")
DEFAULT_OUTPUT = DEFAULT_DATASET / "review" / "independent-audit.json"
CRITICAL_CAPABILITIES = {
    "resource_scoping", "clarification", "narrow_resource_lookup", "general_trip_planning",
    "option_selection", "multi_turn_modification", "provider_failure", "out_of_scope",
    "conversation", "broken_grammar", "shorthand", "typos", "asr_like",
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _jsonl(path: Path) -> list[dict[str, Any]]:
    values: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.endswith("\n") or not line.strip():
                raise ValueError(f"invalid_jsonl_line:{path.name}:{line_number}")
            value = json.loads(line)
            if not isinstance(value, dict):
                raise TypeError(f"jsonl_object_required:{path.name}:{line_number}")
            values.append(value)
    return values


def _percentiles(values: list[int]) -> dict[str, int]:
    ordered = sorted(values)
    def at(fraction: float) -> int:
        index = min(len(ordered) - 1, int((len(ordered) - 1) * fraction + 0.999999))
        return ordered[index]
    return {
        "p50": int(median(ordered)), "p90": at(0.90), "p95": at(0.95), "maximum": max(ordered)
    }


def _skeleton(value: str) -> str:
    value = value.casefold()
    value = re.sub(r"\b\d{4}-\d{2}-\d{2}\b|\b\d+\b", " <n> ", value)
    value = re.sub(r"\b(?:flight|hotel|event|place)-[a-z0-9-]+\b", " <id> ", value)
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s<>]", " ", value)).strip()


def _capabilities(row: CanonicalCandidateScenario) -> set[str]:
    result = set(row.coverage_tags)
    plan = row.request_target
    result.add(row.input_style.value)
    if plan.requested_resources:
        result.add("resource_scoping")
    if len(plan.requested_resources) == 1:
        result.add("narrow_resource_lookup")
    if plan.intent == RequestIntent.CLARIFY_REQUEST:
        result.add("clarification")
    if plan.intent == RequestIntent.PLAN_ITINERARY:
        result.add("general_trip_planning")
    if plan.intent == RequestIntent.SELECT_OPTION:
        result.add("option_selection")
    if plan.intent == RequestIntent.MODIFY_ITINERARY:
        result.add("multi_turn_modification")
    if plan.intent == RequestIntent.OUT_OF_SCOPE:
        result.add("out_of_scope")
    if plan.intent == RequestIntent.CONVERSATION:
        result.add("conversation")
    if row.grounded_target and row.grounded_target.state.value in {"partial", "unavailable"}:
        result.add("provider_failure")
    return result


def _audit_source(row: CanonicalCandidateScenario) -> int:
    constraints = row.request_target.extracted_constraints.model_dump(mode="json")
    values = {key: value for key, value in constraints.items() if key != "preferences" and value is not None}
    values.update({f"preferences.{value}": value for value in constraints["preferences"]})
    if set(values) != set(row.constraint_attributions):
        return len(set(values) ^ set(row.constraint_attributions)) or 1
    failures = 0
    state = row.request_context.application_state
    state_json = state.model_dump(mode="json") if state else {}
    for key, value in values.items():
        source = row.constraint_attributions[key]
        if source.source.value == "current_user_message":
            valid = source.evidence.casefold() in row.request_context.user_message.casefold()
        elif source.source.value == "prior_user_message":
            valid = (
                source.source_index is not None
                and source.source_index < len(row.request_context.prior_user_messages)
                and source.evidence.casefold()
                in row.request_context.prior_user_messages[source.source_index].casefold()
            )
        elif source.source.value == "reference_datetime":
            valid = row.request_context.reference_datetime is not None and row.request_context.timezone is not None
        elif key.startswith("preferences."):
            valid = value in state_json.get("preferences", [])
        else:
            valid = state_json.get(key) == value
        failures += not valid
    return failures


def _token_count(tokenizer: Any, messages: list[dict[str, str]]) -> int:
    encoded = tokenizer.apply_chat_template(messages, tokenize=True, add_generation_prompt=False)
    if hasattr(encoded, "keys") and "input_ids" in encoded:
        encoded = encoded["input_ids"]
    if hasattr(encoded, "tolist"):
        encoded = encoded.tolist()
    if encoded and isinstance(encoded[0], list):
        encoded = encoded[0]
    return len(encoded)


def run_audit(dataset: Path, model_snapshot: Path, output: Path) -> dict[str, Any]:
    dataset = dataset.resolve(strict=True)
    manifest_path = dataset / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != "roamora_v2_candidate_dataset_manifest_v2":
        raise ValueError("run_002_manifest_v2_required")
    artifact_hashes = manifest.get("artifacts", {})
    manifest_mismatches = [
        name for name, digest in artifact_hashes.items()
        if not (dataset / name).is_file() or _sha256(dataset / name) != digest
    ]

    canonical_raw = _jsonl(dataset / "canonical-scenarios.jsonl")
    train_raw = _jsonl(dataset / "train.jsonl")
    validation_raw = _jsonl(dataset / "validation.jsonl")
    scenarios = [CanonicalCandidateScenario.model_validate(value) for value in canonical_raw]
    records_by_split = {
        "train": [CandidateTrainingRecord.model_validate(value) for value in train_raw],
        "validation": [CandidateTrainingRecord.model_validate(value) for value in validation_raw],
    }
    records = [*records_by_split["train"], *records_by_split["validation"]]
    violations: Counter[str] = Counter()
    violations["manifest_hash_mismatch"] += len(manifest_mismatches)
    violations["record_count_mismatch"] += int(manifest["record_counts"] != {
        "canonical": len(scenarios), "train": len(train_raw), "validation": len(validation_raw)
    })

    scenario_by_id = {row.scenario_id: row for row in scenarios}
    if len(scenario_by_id) != len(scenarios):
        violations["duplicate_scenario_id"] += 1
    if len({row.record_id for row in records}) != len(records):
        violations["duplicate_record_id"] += 1
    task_distribution: Counter[str] = Counter()
    language_distribution: Counter[str] = Counter()
    style_distribution: Counter[str] = Counter()
    intent_distribution = Counter(row.request_target.intent.value for row in scenarios)
    resource_distribution = Counter(
        resource.value for row in scenarios for resource in row.request_target.requested_resources
    )
    for split, split_records in records_by_split.items():
        for record in split_records:
            violations["split_file_mismatch"] += record.split.value != split
            scenario = scenario_by_id.get(record.scenario_id)
            if scenario is None:
                violations["unknown_record_scenario"] += 1
                continue
            task_distribution[record.task.value] += 1
            language_distribution[record.language] += 1
            style_distribution[record.input_style.value] += 1
            context = json.loads(record.prompt[1].content)
            completion = json.loads(record.completion[0].content)
            if record.task == CandidateTask.REQUEST_PLAN:
                RequestPlanV2.model_validate(completion)
                violations["serialized_context_mismatch"] += context != scenario.request_context.model_dump(mode="json")
                violations["serialized_target_mismatch"] += completion != scenario.request_target.model_dump(mode="json")
            else:
                GroundedDecisionContext.model_validate(context)
                GroundedDecisionV2.model_validate(completion)
                violations["serialized_context_mismatch"] += context != scenario.grounded_context.model_dump(mode="json")
                violations["serialized_target_mismatch"] += completion != scenario.grounded_target.model_dump(mode="json")

    source_failures = sum(_audit_source(row) for row in scenarios)
    violations["unsupported_constraint_injection"] += source_failures
    for row in scenarios:
        plan = row.request_target
        try:
            validate_request_plan_policy(plan, row.request_context)
        except ValueError:
            violations["contextual_request_policy_violation"] += 1
        if "deterministic_required_fields" in row.coverage_tags:
            violations["deterministic_required_field_target_leakage"] += int(
                plan.intent != RequestIntent.RESOURCE_LOOKUP or bool(plan.missing_essential_fields)
            )
            violations["deterministic_required_field_policy_mismatch"] += int(
                not derive_required_missing_fields(plan, row.request_context)
            )
        preferences = {item.value for item in plan.extracted_constraints.preferences}
        has_budget = plan.extracted_constraints.budget_amount is not None or plan.extracted_constraints.budget_constraint is not None
        if "relative_date_with_reference" in row.coverage_tags and (
            row.request_context.reference_datetime is None or row.request_context.timezone is None
        ):
            violations["unresolved_relative_date"] += 1
        if row.grounded_context:
            for resource in row.grounded_context.available_resources:
                violations["no_budget_within_budget_value"] += not has_budget and resource.within_budget is not None
                violations["invented_preference_match"] += len(
                    {item.value for item in resource.preference_matches} - preferences
                )

    family_splits: defaultdict[str, set[str]] = defaultdict(set)
    language_capabilities: defaultdict[str, Counter[str]] = defaultdict(Counter)
    position_distribution: defaultdict[str, Counter[str]] = defaultdict(Counter)
    response_skeletons: Counter[str] = Counter()
    for row in scenarios:
        family_splits[row.scenario_family].add(row.split.value)
        if row.split.value == "train":
            language_capabilities[row.language].update(_capabilities(row))
        if row.request_target.assistant_message:
            response_skeletons[_skeleton(row.request_target.assistant_message)] += 1
        if row.grounded_target and row.grounded_context:
            response_skeletons[_skeleton(row.grounded_target.assistant_message)] += 1
            selected = {
                "flight": row.grounded_target.selections.flight_ids,
                "hotel": row.grounded_target.selections.hotel_ids,
                "event": row.grounded_target.selections.event_ids,
            }
            for kind, ids in selected.items():
                options = [item.resource_id for item in row.grounded_context.available_resources if item.kind.value == kind]
                if len(options) > 1:
                    for resource_id in ids:
                        position_distribution[kind][str(options.index(resource_id) + 1)] += 1
    violations["train_validation_semantic_template_leakage"] += sum(len(value) > 1 for value in family_splits.values())
    language_gaps = {
        language: sorted(CRITICAL_CAPABILITIES - set(language_capabilities[language]))
        for language in sorted(language_capabilities)
    }
    violations["per_language_critical_training_gap"] += sum(map(len, language_gaps.values()))
    for counts in position_distribution.values():
        total = sum(counts.values())
        violations["systematic_selection_position_bias"] += len(counts) < 2 or max(counts.values()) / total > 0.80

    from transformers import AutoTokenizer
    tokenizer = AutoTokenizer.from_pretrained(model_snapshot.resolve(strict=True), local_files_only=True, trust_remote_code=False)
    prompt_lengths: list[int] = []
    completion_lengths: list[int] = []
    total_lengths: list[int] = []
    for record in records:
        prompt = [item.model_dump() for item in record.prompt]
        completion = [item.model_dump() for item in record.completion]
        prompt_lengths.append(_token_count(tokenizer, prompt))
        completion_lengths.append(_token_count(tokenizer, completion))
        total_lengths.append(_token_count(tokenizer, [*prompt, *completion]))
    violations["completion_truncation"] += sum(value > 1280 for value in total_lengths)

    generator_report = json.loads((dataset / "dataset-report.json").read_text(encoding="utf-8"))
    recomputed = {
        "task_distribution": dict(sorted(task_distribution.items())),
        "language_distribution": dict(sorted(language_distribution.items())),
        "intent_distribution": dict(sorted(intent_distribution.items())),
        "requested_resource_distribution": dict(sorted(resource_distribution.items())),
        "input_style_distribution": dict(sorted(style_distribution.items())),
    }
    for name, value in recomputed.items():
        violations["generator_independent_audit_disagreement"] += generator_report.get(name) != value
    violations["generator_independent_audit_disagreement"] += any(generator_report.get("hard_gate_violations", {}).values())
    passed = not any(violations.values())
    result = {
        "schema_version": "roamora_v2_candidate_independent_audit_v1",
        "dataset_version": "roamora-v2-run-002-dataset",
        "passed": passed,
        "manifest_sha256": _sha256(manifest_path),
        "auditor_sha256": _sha256(Path(__file__)),
        "artifact_hashes": {name: _sha256(dataset / name) for name in artifact_hashes},
        "record_counts": {"canonical": len(scenarios), "train": len(train_raw), "validation": len(validation_raw)},
        "distributions": recomputed,
        "constraint_source_failure_count": source_failures,
        "selection_position_distribution": {key: dict(value) for key, value in position_distribution.items()},
        "per_language_train_gaps": language_gaps,
        "response_skeletons": {
            "unique": len(response_skeletons),
            "maximum_concentration": max(response_skeletons.values(), default=0) / max(1, sum(response_skeletons.values())),
        },
        "token_lengths": {
            "prompt": _percentiles(prompt_lengths),
            "completion": _percentiles(completion_lengths),
            "total": _percentiles(total_lengths),
        },
        "violations": dict(sorted(violations.items())),
        "final_suite_accessed": False,
        "generator_report_agrees": violations["generator_independent_audit_disagreement"] == 0,
    }
    if not passed:
        raise RuntimeError(json.dumps(result, ensure_ascii=False, sort_keys=True))
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise FileExistsError("independent_audit_output_already_exists")
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    approval_path = dataset / "review" / "approval.json"
    approval = json.loads(approval_path.read_text(encoding="utf-8"))
    if approval.get("dataset_manifest_sha256") != result["manifest_sha256"]:
        raise RuntimeError("approval_manifest_anchor_mismatch")
    approval.update({
        "independent_exact_artifact_audit_sha256": _sha256(output),
        "independent_exact_artifact_audit_passed": True,
        "training_approved": True,
        "approval_state": "approved_for_bounded_preflight_and_single_experimental_training",
        "limitations": [
            "Codex content review is not fluent-human multilingual review.",
            "Approval is limited to the bounded preflight and one experimental Roamora V2 run-002 training run.",
        ],
    })
    temporary = approval_path.with_name(".approval.json.tmp")
    temporary.write_text(json.dumps(approval, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    os.replace(temporary, approval_path)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Independently audit the active Roamora V2 run dataset bytes.")
    parser.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--model-snapshot", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    result = run_audit(args.dataset_dir, args.model_snapshot, args.output)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
