from __future__ import annotations

import json

from backend.fine_tuning.v2.candidate_contracts import CandidateTask
from backend.fine_tuning.v2.candidate_data.contracts import (
    CandidateTrainingRecord,
    CanonicalCandidateScenario,
    PreparedScenario,
    PreparedTrainingRecord,
)
from backend.fine_tuning.v2.candidate_prompting import (
    GROUNDED_DECISION_SYSTEM_PROMPT,
    REQUEST_PLAN_SYSTEM_PROMPT,
    PREPARED_REQUEST_PROMPT,
    PREPARED_GROUNDED_PROMPT,
)
from backend.fine_tuning.v2.contracts import ChatMessage, StrictModel


def _compact_json(value: object) -> str:
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def prepared_payload(value: StrictModel) -> str:
    # Default omission is an explicit feature of the new private revision.
    # It keeps evidence/date context bounded without truncating model targets.
    return _compact_json(value.model_dump(mode="json", exclude_defaults=True, exclude_none=True))


def render_training_records(
    scenario: CanonicalCandidateScenario,
) -> list[CandidateTrainingRecord]:
    prepared = isinstance(scenario, PreparedScenario)
    record_type = PreparedTrainingRecord if prepared else CandidateTrainingRecord
    version = "roamora_v2_candidate_training_record_v2_1" if prepared else "roamora_v2_candidate_training_record_v1"
    request_prompt = PREPARED_REQUEST_PROMPT if prepared else REQUEST_PLAN_SYSTEM_PROMPT
    grounded_prompt = PREPARED_GROUNDED_PROMPT if prepared else GROUNDED_DECISION_SYSTEM_PROMPT

    payload = prepared_payload if prepared else _compact_json

    shared = {
        "dataset_version": scenario.dataset_version,
        "scenario_id": scenario.scenario_id,
        "scenario_family": scenario.scenario_family,
        "generation_family": scenario.generation_family,
        "split": scenario.split,
        "language": scenario.language,
        "input_style": scenario.input_style,
        "coverage_tags": scenario.coverage_tags,
        "hard_negative": scenario.hard_negative,
        "multi_turn": scenario.multi_turn,
        "provenance": scenario.provenance,
    }
    records = [
        record_type(
            schema_version=version,
            record_id=f"{scenario.scenario_id}-request-plan",
            task=CandidateTask.REQUEST_PLAN,
            prompt=[
                ChatMessage(role="system", content=request_prompt),
                ChatMessage(role="user", content=payload(scenario.request_context)),
            ],
            completion=[
                ChatMessage(role="assistant", content=payload(scenario.request_target))
            ],
            **shared,
        )
    ]
    if scenario.grounded_context is not None and scenario.grounded_target is not None:
        records.append(
            record_type(
                schema_version=version,
                record_id=f"{scenario.scenario_id}-grounded-decision",
                task=CandidateTask.GROUNDED_DECISION,
                prompt=[
                    ChatMessage(role="system", content=grounded_prompt),
                    ChatMessage(role="user", content=payload(scenario.grounded_context)),
                ],
                completion=[
                    ChatMessage(role="assistant", content=payload(scenario.grounded_target))
                ],
                **shared,
            )
        )
    return records


def render_all_training_records(
    scenarios: list[CanonicalCandidateScenario],
) -> list[CandidateTrainingRecord]:
    return [record for scenario in scenarios for record in render_training_records(scenario)]
