from __future__ import annotations

from collections import defaultdict
import hashlib
import json
from pathlib import Path

import pytest

from backend.fine_tuning.v2.candidate_contracts import (
    CandidateTask, PreparedGroundedContext, PreparedGroundedDecision,
    PreparedRequestContext, PreparedRequestPlan,
)
from backend.fine_tuning.v2.candidate_data.contracts import DatasetSplit
from backend.fine_tuning.v2.candidate_data.prepare import validate_scenario
from backend.fine_tuning.v2.candidate_data.prepared_scenarios import OUTCOMES, build_prepared_scenarios
from backend.fine_tuning.v2.candidate_data.languages import LANGUAGE_ORDER
from backend.fine_tuning.v2.candidate_data.serialization import render_all_training_records
from backend.fine_tuning.v2.candidate_data.texts import COMPLETE


@pytest.mark.skipif(not COMPLETE, reason="the full training texts are not public")
def test_corrected_release_has_all_outcome_language_split_cells_and_no_family_leakage() -> None:
    scenarios = build_prepared_scenarios()
    records = render_all_training_records(scenarios)
    assert len(scenarios) == 384
    assert len({record.record_id for record in records}) == len(records) == 656
    cells = {(scenario.outcome, scenario.language, scenario.split) for scenario in scenarios}
    assert cells == {(outcome, language, split) for outcome in (*OUTCOMES, "question") for language in LANGUAGE_ORDER for split in DatasetSplit}
    families: dict[str, set[DatasetSplit]] = defaultdict(set)
    for scenario in scenarios:
        families[scenario.scenario_family].add(scenario.split)
        validate_scenario(scenario)
    assert all(len(splits) == 1 for splits in families.values())
    assert all(record.provenance.human_review_status.value == "not_reviewed" for record in records)


def test_compact_new_wire_records_round_trip_without_losing_defaults_or_truth() -> None:
    scenarios = build_prepared_scenarios()
    by_id = {scenario.scenario_id: scenario for scenario in scenarios}
    for record in render_all_training_records(scenarios):
        scenario = by_id[record.scenario_id]
        if record.task == CandidateTask.REQUEST_PLAN:
            assert PreparedRequestContext.model_validate_json(record.prompt[1].content) == scenario.request_context
            assert PreparedRequestPlan.model_validate_json(record.completion[0].content) == scenario.request_target
        else:
            assert PreparedGroundedContext.model_validate_json(record.prompt[1].content) == scenario.grounded_context
            assert PreparedGroundedDecision.model_validate_json(record.completion[0].content) == scenario.grounded_target


@pytest.mark.skipif(not Path("backend/fine_tuning/outputs/v2/runs/run-002").is_dir(), reason="run-002 is local only")
def test_original_563_artifacts_and_record_serialization_remain_unchanged() -> None:
    from backend.fine_tuning.v2.candidate_data.contracts import CanonicalCandidateScenario

    original = Path("backend/fine_tuning/outputs/v2/runs/run-002/dataset")
    manifest = json.loads((original / "manifest.json").read_text(encoding="utf-8"))
    assert all(hashlib.sha256((original / name).read_bytes()).hexdigest() == expected
               for name, expected in manifest["artifacts"].items())
    scenarios = [CanonicalCandidateScenario.model_validate_json(line) for line in
                 (original / "canonical-scenarios.jsonl").read_text(encoding="utf-8").splitlines()]
    expected = {json.loads(line)["record_id"]: json.loads(line) for name in ("train.jsonl", "validation.jsonl")
                for line in (original / name).read_text(encoding="utf-8").splitlines()}
    rendered = render_all_training_records(scenarios)
    assert len(rendered) == len(expected) == 563
    assert all(record.model_dump(mode="json") == expected[record.record_id] for record in rendered)
