"""Build an immutable dataset release, then record a person's approval of it.

``build`` never approves. ``approve`` rechecks the exact bytes on disk and writes
the approval and training config that train.py requires. Neither one trains.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from difflib import SequenceMatcher
import hashlib
import json
from pathlib import Path

from backend.fine_tuning.v2.candidate_contracts import (
    CandidateTask, DecisionState, PreparedGroundedContext, PreparedGroundedDecision,
    PreparedRequestContext, PreparedRequestPlan, RequestIntent,
    cited_facts, prepared_required_fields, render_fact_answer, validate_request_plan_policy,
)
from backend.fine_tuning.v2.candidate_data.contracts import DatasetSplit, PreparedScenario, PREPARED_DATASET_VERSION
from backend.fine_tuning.v2.candidate_data.coverage import coverage_gaps, coverage_markdown
from backend.fine_tuning.v2.candidate_data.independent_audit import _audit_source
from backend.fine_tuning.v2.candidate_data.prepared_scenarios import (
    EVALUATED_AT, OUTCOMES, build_prepared_scenarios,
)
from backend.fine_tuning.v2.candidate_data.serialization import render_all_training_records
from backend.fine_tuning.v2.candidate_data.texts import COMPLETE
from backend.fine_tuning.v2.candidate_data.travel_scenarios import build_travel_scenarios
from backend.fine_tuning.v2.candidate_data.validation import TokenizerProtocol, _token_ids
from backend.fine_tuning.v2.candidate_evidence import RESOURCE_PROVIDER, validate_prepared_decision
from backend.fine_tuning.v2.candidate_data.languages import LANGUAGE_ORDER
from backend.fine_tuning.v2.contracts import ProviderState

HISTORICAL = Path("backend/fine_tuning/outputs/v2/runs/run-002/dataset")
TOKENIZER_SHA256 = "6b9e4e7fb171f92fd137b777cc2714bf87d11576700a1dcd7a399e7bbe39537b"
MAX_LENGTH = 1280
MODEL_REVISION = "19846d3f624f3eb96f3bdd275620c6bc7e21e1f8"
# Evaluation and serving stop generating here, so longer targets are unusable.
GENERATION_CAPS = {CandidateTask.REQUEST_PLAN: 384, CandidateTask.GROUNDED_DECISION: 512}
RUNS = Path("backend/fine_tuning/outputs/v2/runs")
BASE_CONFIG = RUNS / "run-002/config.json"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_scenario(scenario: PreparedScenario) -> None:
    """Policy/semantic invariants; not a fluent-human review certificate."""
    validate_request_plan_policy(scenario.request_target, scenario.request_context)
    if _audit_source(scenario):
        raise ValueError("unsupported_constraint_source")
    if scenario.grounded_context is not None and scenario.grounded_target is not None:
        validate_prepared_decision(scenario.grounded_target, scenario.grounded_context,
                                   scenario.evidence, evaluated_at=EVALUATED_AT)
    target = scenario.grounded_target
    context = scenario.grounded_context
    if (scenario.request_target.intent == RequestIntent.RESOURCE_LOOKUP
            and (target is None) != bool(prepared_required_fields(scenario.request_target, scenario.request_context))):
        raise ValueError("lookup_is_answered_exactly_when_inputs_are_complete")
    if (target is not None and context is not None and target.intent == RequestIntent.RESOURCE_LOOKUP
            and target.state != DecisionState.UNAVAILABLE):
        kinds = {resource.resource_id: resource.kind for resource in context.available_resources}
        answered = {RESOURCE_PROVIDER[kinds[resource_id]] for resource_id, _ in cited_facts(target.assistant_message)}
        succeeded = {provider for provider, state in context.provider_states.items() if state == ProviderState.SUCCESS}
        if answered != succeeded:
            raise ValueError("lookup_answer_must_use_data_from_every_successful_provider")
    if scenario.outcome in {"budget", "failure"} and (
        target is None or target.state != DecisionState.UNAVAILABLE
    ):
        raise ValueError("unusable_or_unpriced_case_must_not_certify_result")
    if scenario.outcome == "clarification" and scenario.request_target.intent != RequestIntent.CLARIFY_REQUEST:
        raise ValueError("ambiguous_case_requires_clarification")


def cross_split_overlaps(scenarios: list[PreparedScenario]) -> list[str]:
    """Validation questions that repeat, or nearly repeat, a training question."""
    training = [(row.language, row.request_context.user_message.casefold())
                for row in scenarios if row.split == DatasetSplit.TRAIN]
    return sorted(
        row.scenario_id for row in scenarios if row.split == DatasetSplit.VALIDATION
        and any(language == row.language
                and SequenceMatcher(None, message, row.request_context.user_message.casefold()).ratio() >= 0.9
                for language, message in training))


def review_sheet(scenarios: list[PreparedScenario]) -> str:
    """Every question and its rendered answer, readable without opening JSON."""
    lines = ["# Review sheet", "", "Check meaning, wording and facts. Values are synthetic examples.", ""]
    for language in LANGUAGE_ORDER:
        lines += [f"## {language}", "", "| Set | Asked before | Question | Uses | Answer |", "| --- | --- | --- | --- | --- |"]
        for row in scenarios:
            if row.language != language:
                continue
            plan, context, target = row.request_target, row.grounded_context, row.grounded_target
            if target is not None and context is not None:
                answer = render_fact_answer(target.assistant_message, context.facts)
                if target.itinerary:
                    answer += f" ({len(target.itinerary)}-day plan)"
            else:
                missing = prepared_required_fields(plan, row.request_context)
                answer = plan.assistant_message or "(app asks for: " + ", ".join(missing) + ")"
            uses = ", ".join(plan.requested_resources) or "-"
            before = " / ".join(row.request_context.prior_user_messages) or "-"
            lines.append(f"| {row.split.value} | {before} | {row.request_context.user_message} | {uses} | {answer} |")
        lines.append("")
    return "\n".join(lines)


def write_json(path: Path, value: object) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def build_release(output: Path, tokenizer: TokenizerProtocol, tokenizer_directory: Path) -> dict[str, object]:
    if output.exists():
        raise FileExistsError("dataset_release_already_exists")
    if not COMPLETE:
        raise ValueError("dataset_release_needs_the_full_training_texts")
    if digest(tokenizer_directory / "tokenizer.json") != TOKENIZER_SHA256:
        raise ValueError("protected_tokenizer_hash_mismatch")
    historical_manifest = json.loads((HISTORICAL / "manifest.json").read_text(encoding="utf-8"))
    historical_hashes = {name: digest(HISTORICAL / name) for name in historical_manifest["artifacts"]}
    if historical_hashes != historical_manifest["artifacts"]:
        raise ValueError("historical_dataset_integrity_failed")
    scenarios = [*build_prepared_scenarios(), *build_travel_scenarios()]
    training = [row for row in scenarios if row.split == DatasetSplit.TRAIN]
    development = [row for row in scenarios if row.split == DatasetSplit.VALIDATION]
    for scenario in scenarios:
        validate_scenario(scenario)
    records = render_all_training_records(scenarios)
    lengths: list[int] = []
    overlength: list[str] = []
    prefix_failures: list[str] = []
    over_cap: list[str] = []
    for record in records:
        if record.task == CandidateTask.REQUEST_PLAN:
            context = PreparedRequestContext.model_validate_json(record.prompt[1].content)
            target = PreparedRequestPlan.model_validate_json(record.completion[0].content)
            validate_request_plan_policy(target, context)
        else:
            PreparedGroundedContext.model_validate_json(record.prompt[1].content)
            PreparedGroundedDecision.model_validate_json(record.completion[0].content)
        messages = [message.model_dump() for message in [*record.prompt, *record.completion]]
        full = _token_ids(tokenizer, messages)
        prefix = _token_ids(tokenizer, [message.model_dump() for message in record.prompt])
        if full[:len(prefix)] != prefix or len(full) <= len(prefix):
            prefix_failures.append(record.record_id)
        lengths.append(len(full))
        if len(full) - len(prefix) > GENERATION_CAPS[record.task]:
            over_cap.append(record.record_id)
        if len(full) > MAX_LENGTH:
            overlength.append(record.record_id)
    family_splits: dict[str, set[str]] = defaultdict(set)
    coverage: dict[str, Counter[str]] = defaultdict(Counter)
    for scenario in scenarios:
        family_splits[scenario.scenario_family].add(scenario.split.value)
        coverage[scenario.outcome][f"{scenario.language}:{scenario.split.value}"] += 1
    leakage = sorted(family for family, splits in family_splits.items() if len(splits) > 1)
    if leakage or len({record.record_id for record in records}) != len(records):
        raise ValueError("split_leakage_or_duplicate_record")
    if set(coverage) != {*OUTCOMES, "question"} or any(len(cells) != 16 for cells in coverage.values()):
        raise ValueError("missing_outcome_language_split_cell")
    gates = {
        "completion_truncation": len(overlength), "prefix_alignment": len(prefix_failures),
        "completion_over_generation_cap": len(over_cap),
        "cross_split_question_overlap": len(cross_split_overlaps(scenarios)),
        "training_coverage_gaps": len(coverage_gaps(training)),
    }
    chat_template_sha256 = hashlib.sha256((tokenizer.chat_template or "").encode()).hexdigest()
    summary: dict[str, object] = {
        "machine_validation_passed": not any(gates.values()), "hard_gate_violations": gates,
        "tokenizer_revision": MODEL_REVISION, "tokenizer_hash": TOKENIZER_SHA256,
        "chat_template_hash": chat_template_sha256, "max_length": MAX_LENGTH,
        "final_suite_accessed": False,
        "live_provider_status": {
            "weather": "implemented (current only; forecast exists but chat does not call it)",
            "hotels": "implemented", "events": "implemented",
            "flights": "no provider implemented", "places": "no provider implemented",
        },
        "dataset_version": PREPARED_DATASET_VERSION,
        "scenarios": len(scenarios), "records": len(records),
        "distinct_training_questions_by_language": {language: len({
            row.request_context.user_message.casefold() for row in training if row.language == language})
            for language in LANGUAGE_ORDER},
        "record_split": dict(Counter(record.split.value for record in records)),
        "records_by_language": dict(Counter(record.language for record in records)),
        "scenarios_by_outcome": dict(Counter(scenario.outcome for scenario in scenarios)),
        "records_by_outcome": dict(Counter(scenario.outcome for scenario in scenarios for _ in range(1 + int(scenario.grounded_target is not None)))),
        "coverage_outcome_language_split": {key: dict(value) for key, value in coverage.items()},
        "schema_policy_semantic_invariants_pass": len(records), "schema_policy_semantic_invariants_fail": 0,
        "independent_content_reviews_complete": 0, "fluent_human_reviews_complete": 0,
        "review_pending_records": len(records), "family_split_leakage": leakage,
        "maximum_total_tokens": max(lengths), "max_sequence_length": MAX_LENGTH,
        "overlength_record_ids": overlength, "prefix_alignment_failure_ids": prefix_failures,
        "trainer_completion_mask_verified": False,
        "training_approved": False, "training_eligible_records": 0,
        "historical_records_selected": 0, "historical_hashes": historical_hashes,
        "final_holdout_accessed": False,
        "limitations": [
            "Synthetic evidence only; no live provider or authenticated integration validation.",
            "Family separation and exact hashes are not semantic near-duplicate review.",
            "Independent multilingual content/fluent review remains required for every proposed record.",
            "Tokenizer prefix/length check is not an executed TRL completion-only collator test.",
            "The application does not yet supply facts in this shape or load a V2 adapter.",
            "No GPU preflight, inference, Kaggle execution or model deployment performed.",
        ],
    }
    current_hashes = {name: digest(HISTORICAL / name) for name in historical_hashes}
    if current_hashes != historical_hashes:
        raise ValueError("historical_artifact_changed_during_build")
    output.mkdir(parents=True, exist_ok=False)
    for name, rows in (
        ("canonical-scenarios.jsonl", scenarios),
        ("train.jsonl", [record for record in records if record.split == DatasetSplit.TRAIN]),
        ("validation.jsonl", [record for record in records if record.split == DatasetSplit.VALIDATION]),
    ):
        with (output / name).open("x", encoding="utf-8", newline="\n") as handle:
            for row in rows:
                handle.write(row.model_dump_json() + "\n")
    (output / "review-sheet.md").write_text(review_sheet(scenarios), encoding="utf-8", newline="\n")
    (output / "coverage-matrix.md").write_text(
        coverage_markdown({"Training": training, "Development": development}), encoding="utf-8", newline="\n")
    write_json(output / "dataset-report.json", summary)
    write_json(output / "review-status.json", {
        "training_approved": False,
        "records": [{"record_id": record.record_id,
                     "content_sha256": hashlib.sha256(record.model_dump_json().encode()).hexdigest(),
                     "machine_invariants": "pass", "independent_content_review": "pending",
                     "fluent_human_review": "pending", "training_eligible": False}
                    for record in records],
    })
    source_paths = [*Path("backend/fine_tuning/v2/candidate_data").glob("*.py"),
                    Path("backend/fine_tuning/v2/candidate_contracts.py"),
                    Path("backend/fine_tuning/v2/candidate_evidence.py"),
                    Path("backend/fine_tuning/v2/candidate_prompting.py"),
                    Path("backend/tests/test_v2_prepared_contracts.py"),
                    Path("backend/tests/test_v2_prepared_dataset.py"),
                    Path("backend/tests/test_v2_travel_questions.py")]
    source_hashes = {path.as_posix(): digest(path) for path in sorted(set(source_paths))}
    write_json(output / "manifest.json", {
        "schema_version": "roamora_v2_prepared_dataset_manifest_v1",
        "dataset_version": summary["dataset_version"], "training_approved": False,
        "artifacts": {path.name: digest(path) for path in sorted(output.iterdir()) if path.is_file()},
        "source_sha256": source_hashes,
        "tokenizer_sha256": TOKENIZER_SHA256,
        "chat_template_sha256": chat_template_sha256,
        "historical_artifacts_preserved": True, "final_holdout_accessed": False,
    })
    return {key: value for key, value in summary.items() if key not in {
        "historical_hashes", "coverage_outcome_language_split", "limitations", "overlength_record_ids",
        "prefix_alignment_failure_ids",
    }} | {"overlength_records": len(overlength), "prefix_alignment_failures": len(prefix_failures)}


def verify_release(release: Path) -> dict[str, object]:
    """Recheck a release from its bytes, not from the generator's own report."""
    manifest = json.loads((release / "manifest.json").read_text(encoding="utf-8"))
    if any(digest(release / name) != expected for name, expected in manifest["artifacts"].items()):
        raise ValueError("release_artifact_changed")
    report = json.loads((release / "dataset-report.json").read_text(encoding="utf-8"))
    if report["machine_validation_passed"] is not True or any(report["hard_gate_violations"].values()):
        raise ValueError("release_hard_gate_failed")
    scenarios = [PreparedScenario.model_validate_json(line) for line in
                 (release / "canonical-scenarios.jsonl").read_text(encoding="utf-8").splitlines()]
    for scenario in scenarios:
        validate_scenario(scenario)
    records = render_all_training_records(scenarios)
    for split in DatasetSplit:
        expected = [record.model_dump_json() for record in records if record.split == split]
        if (release / f"{split.value}.jsonl").read_text(encoding="utf-8").splitlines() != expected:
            raise ValueError("release_records_do_not_match_scenarios")
    agrees = report["records"] == len(records) and report["scenarios"] == len(scenarios)
    return {
        "schema_version": "roamora_v2_prepared_release_audit_v1", "passed": agrees,
        "generator_report_agrees": agrees, "manifest_sha256": digest(release / "manifest.json"),
        "records": len(records), "scenarios": len(scenarios), "final_suite_accessed": False,
    }


def approve_release(release: Path, *, reviewer: str, fluent_languages: list[str], run_id: str,
                    content_reviewed: bool = True) -> Path:
    """Record a person's decision. Only the dataset owner should run this."""
    if not reviewer.strip() or set(fluent_languages) - set(LANGUAGE_ORDER) or (fluent_languages and not content_reviewed):
        raise ValueError("named_reviewer_and_known_languages_required")
    config_path = RUNS / run_id / "config.json"
    review = release / "review"
    if review.exists() or config_path.exists():
        raise FileExistsError("release_or_run_already_approved")
    audit = verify_release(release)
    if audit["passed"] is not True:
        raise ValueError("release_audit_failed")
    config = json.loads(BASE_CONFIG.read_text(encoding="utf-8"))
    review.mkdir()
    write_json(review / "independent-audit.json", audit)
    write_json(review / "approval.json", {
        "training_approved": True, "content_reviewed": content_reviewed,
        "approval_type": "dataset_owner_review" if content_reviewed else "owner_authorized_experiment_without_content_review",
        "reviewer": reviewer.strip(),
        "dataset_manifest_sha256": audit["manifest_sha256"],
        "independent_exact_artifact_audit_sha256": digest(review / "independent-audit.json"),
        "fluent_reviewed_languages": sorted(set(fluent_languages)),
        "fluent_human_review_complete": set(fluent_languages) == set(LANGUAGE_ORDER),
        "run_id": run_id,
    })
    config.update({
        "experiment_id": f"roamora-v2-{run_id}", "dataset_dir": release.as_posix(),
        "dataset_manifest_sha256": audit["manifest_sha256"],
        "dataset_approval_sha256": digest(review / "approval.json"),
        "independent_audit_sha256": digest(review / "independent-audit.json"),
    })
    config_path.parent.mkdir(parents=True, exist_ok=True)
    write_json(config_path, config)
    return config_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build")
    build.add_argument("--output-dir", required=True, type=Path)
    build.add_argument("--tokenizer-dir", required=True, type=Path)
    approve = commands.add_parser("approve")
    approve.add_argument("--release", required=True, type=Path)
    approve.add_argument("--reviewer", required=True)
    approve.add_argument("--fluent-languages", nargs="*", default=[])
    approve.add_argument("--run-id", required=True)
    approve.add_argument("--unreviewed", action="store_true",
                         help="Authorize an experiment although nobody has reviewed the answers.")
    args = parser.parse_args()
    if args.command == "approve":
        print(approve_release(args.release, reviewer=args.reviewer,
                              fluent_languages=args.fluent_languages, run_id=args.run_id,
                              content_reviewed=not args.unreviewed))
        return
    # Local tokenizer only: no model load, GPU use, remote call or auto-download.
    from transformers import AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(args.tokenizer_dir, local_files_only=True, trust_remote_code=False)
    print(json.dumps(build_release(args.output_dir, tokenizer, args.tokenizer_dir)))


if __name__ == "__main__":
    main()
