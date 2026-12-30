"""Standalone travel questions: real answers from provider facts, end to end."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.fine_tuning.v2 import train
from backend.fine_tuning.v2.candidate_contracts import CandidateTask, PreparedRequestPlan, cited_facts, render_fact_answer
from backend.fine_tuning.v2.candidate_data import prepare
from backend.fine_tuning.v2.candidate_data.contracts import DatasetSplit
from backend.fine_tuning.v2.candidate_data.coverage import coverage_gaps
from backend.fine_tuning.v2.candidate_data.prepared_scenarios import build_prepared_scenarios
from backend.fine_tuning.v2.candidate_data.question_scenarios import EVALUATED_AT, make_question_scenario
from backend.fine_tuning.v2.candidate_data.serialization import render_training_records
from backend.fine_tuning.v2.candidate_data.texts import COMPLETE
from backend.fine_tuning.v2.candidate_data.travel_scenarios import build_travel_scenarios
from backend.fine_tuning.v2.candidate_evaluation import _critical_results, load_prepared_scenarios, score_prepared
from backend.fine_tuning.v2.candidate_evidence import validate_prepared_decision
from backend.fine_tuning.v2.corrected_scoring import judge

TOKENIZER_DIR = Path("backend/fine_tuning/outputs/v2/runs/run-002/adapter")
needs_texts = pytest.mark.skipif(not COMPLETE, reason="the full training texts are not public")
FACTS = {"weather-w1": {"temperature": "11 °C", "condition": "light rain"}}


class WordTokenizer:
    """Stands in for the real tokenizer so the release flow runs without ML packages."""

    chat_template = "words"

    def apply_chat_template(self, messages, *, tokenize, add_generation_prompt):
        return [len(word) for message in messages for word in (message["role"] + " " + message["content"]).split()]


@pytest.fixture
def release(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    if not TOKENIZER_DIR.is_dir():
        pytest.skip("run-002 is local only")
    monkeypatch.setattr(prepare, "RUNS", tmp_path / "runs")
    output = tmp_path / "release"
    prepare.build_release(output, WordTokenizer(), TOKENIZER_DIR)
    return output


def approve(release: Path) -> train.TrainingConfig:
    path = prepare.approve_release(release, reviewer="Test Owner", fluent_languages=["en"], run_id="run-999")
    return train.TrainingConfig.model_validate_json(path.read_text(encoding="utf-8"))


def test_weather_only_question_gets_only_a_weather_answer() -> None:
    scenario = make_question_scenario("weather_now", "en")
    assert [item.value for item in scenario.request_target.requested_resources] == ["weather"]
    assert scenario.grounded_target and scenario.grounded_context
    answer = render_fact_answer(scenario.grounded_target.assistant_message, scenario.grounded_context.facts)
    assert all(part in answer for part in ("24 °C", "Rome", "clear sky")) and "{" not in answer
    assert scenario.grounded_target.itinerary == []


@pytest.mark.parametrize("message, reason", [
    ("It's {weather-w1.humidity}.", "answer_cites_unknown_fact"),
    ("It's {weather-w2.temperature}.", "answer_cites_unknown_fact"),
    ("It's {temperature}.", "answer_has_malformed_fact_reference"),
    ("It's 25 degrees with {weather-w1.condition}.", "answer_contains_unsourced_number"),
])
def test_answers_cannot_state_values_the_provider_did_not_supply(message: str, reason: str) -> None:
    with pytest.raises(ValueError, match=reason):
        render_fact_answer(message, FACTS)


def test_facts_must_match_the_server_evidence() -> None:
    scenario = make_question_scenario("weather_now", "en")
    assert scenario.grounded_context and scenario.grounded_target
    forged = scenario.grounded_context.model_copy(update={"facts": {"weather-w1": {"temperature": "40 °C", "condition": "x"}}})
    with pytest.raises(ValueError, match="facts_require_exact_server_evidence"):
        validate_prepared_decision(scenario.grounded_target, forged, scenario.evidence, evaluated_at=EVALUATED_AT)


def test_trainer_loads_an_approved_release_and_refuses_an_unapproved_one(release: Path) -> None:
    with pytest.raises(ValueError, match="unsupported_training_record_version"):
        bad = release.parent / "bad.jsonl"
        bad.write_text('{"schema_version": "unknown"}\n', encoding="utf-8")
        train._load_rows(bad, "any")
    assert not (release / "review").exists()  # building never approves
    assert "| It's 24 °C in Rome right now, with clear sky. |" in (release / "review-sheet.md").read_text(encoding="utf-8")
    config = approve(release)
    train_path, validation_path, report = train._verify_dataset(config)
    assert len(train._load_rows(train_path, report["dataset_version"])) == 2080
    assert len(train._load_rows(validation_path, report["dataset_version"])) == 272
    assert train._record_format(train_path)[1] == ("roamora_request_plan_v2_1", "roamora_grounded_decision_v2_1")
    with pytest.raises(ValueError, match="training_record_from_another_dataset"):
        train._load_rows(train_path, "roamora-v2-run-002-dataset")

    approval = release / "review" / "approval.json"
    approval.write_text(approval.read_text(encoding="utf-8").replace("Test Owner", "Someone"), encoding="utf-8")
    with pytest.raises(RuntimeError, match="dataset_approval_trusted_anchor_mismatch"):
        train._verify_dataset(config)


def test_changed_records_cannot_be_approved_or_trained(release: Path) -> None:
    config = approve(release)
    with (release / "train.jsonl").open("a", encoding="utf-8") as handle:
        handle.write("{}\n")
    with pytest.raises(RuntimeError, match="dataset_artifact_tampered"):
        train._verify_dataset(config)
    with pytest.raises(ValueError, match="release_artifact_changed"):
        prepare.verify_release(release)


@pytest.mark.skipif(not Path("backend/fine_tuning/outputs/v2/runs/run-002").is_dir(), reason="run-002 is local only")
def test_original_run_002_dataset_still_loads() -> None:
    config = train.TrainingConfig.model_validate_json(train.DEFAULT_CONFIG.read_text(encoding="utf-8"))
    train_path, _, report = train._verify_dataset(config)
    assert len(train._load_rows(train_path, report["dataset_version"])) == 445


def test_evaluator_accepts_every_reference_answer(release: Path) -> None:
    held_out = load_prepared_scenarios(release)
    assert {row.split for row in held_out} == {DatasetSplit.VALIDATION}
    results = [{"task": record.task, "case_id": record.record_id,
                "scores": score_prepared(record.completion[0].content, row, record.task)}
               for row in held_out for record in render_training_records(row)]
    assert len(results) == 272
    assert _critical_results(results) == []


def test_evaluator_flags_boilerplate_and_invented_values() -> None:
    row = make_question_scenario("weather_coat", "en")
    assert row.grounded_target
    for message, flag in (("I used only the supplied choices.", None), ("It is 30 outside.", "fabricated_authoritative_fact")):
        raw = json.dumps({**row.grounded_target.model_dump(mode="json"), "assistant_message": message})
        scores = score_prepared(raw, row, CandidateTask.GROUNDED_DECISION)
        assert scores["live_data_answer_match"] is False
        assert flag is None or scores[flag] is True
        assert _critical_results([{"task": CandidateTask.GROUNDED_DECISION, "scores": scores}])


@needs_texts
def test_dataset_build_fails_closed_when_a_behaviour_is_untrained() -> None:
    training = [row for row in [*build_prepared_scenarios(), *build_travel_scenarios()] if row.split == DatasetSplit.TRAIN]
    assert coverage_gaps(training) == []
    without_choices = [row for row in training if row.request_target.intent != "select_option"]
    assert "Intent:select_option:th" in coverage_gaps(without_choices)


def test_final_test_shares_nothing_with_training_and_stays_locked(release: Path, tmp_path: Path) -> None:
    # The questions stay on the owner's computer: published questions are no longer unseen.
    lock_final_test = pytest.importorskip("backend.fine_tuning.v2.final_test", reason="final test is local only").lock_final_test
    locked = tmp_path / "final"
    summary = lock_final_test(locked, release)
    assert summary["scenarios"] == len(load_prepared_scenarios(locked, open_final_test=True))
    with pytest.raises(ValueError, match="final_test_is_locked"):
        load_prepared_scenarios(locked)
    with pytest.raises(FileExistsError):
        lock_final_test(locked, release)


def test_trip_edits_name_the_operation_and_change_only_those_days() -> None:
    rows = [row for row in build_travel_scenarios() if row.request_target.edit]
    assert {row.request_target.edit.operation for row in rows if row.request_target.edit} == {"add", "remove", "replace", "move"}
    for row in rows:
        plan, context, target = row.request_target, row.grounded_context, row.grounded_target
        assert plan.edit and context and target
        # Only edits that bring in something new look for candidates.
        assert bool(plan.requested_resources) == (plan.edit.operation in {"add", "replace"})
        changed = {new.day for old, new in zip(context.existing_itinerary, target.itinerary) if old != new}
        assert changed == set(plan.edit.days)
    lookup = make_question_scenario("weather_now", "en").request_target.model_dump(mode="json")
    with pytest.raises(ValueError, match="edit_requires_modification_intent"):
        PreparedRequestPlan.model_validate({**lookup, "edit": {"operation": "add", "days": [1]}})


def test_corrected_scoring_only_forgives_the_audited_cases() -> None:
    row = make_question_scenario("flight_price", "en")
    assert row.grounded_target
    answer = row.grounded_target.model_dump(mode="json") | {"selections": {}}
    for message, passes in (("{flight-f2.airline} costs {flight-f2.price}.", True),
                            ("{flight-f2.airline} flies there.", False)):
        verdict = judge(json.dumps({**answer, "assistant_message": message}), row, CandidateTask.GROUNDED_DECISION)
        assert verdict["accepted"] and not verdict["original_pass"] and verdict["corrected_pass"] is passes
    best = make_question_scenario("hotel_best_rated", "en")
    assert best.grounded_target
    wrong = json.dumps(best.grounded_target.model_dump(mode="json") | {
        "selections": {"hotel_ids": ["hotel-h2"]}, "assistant_message": "{hotel-h2.name}, {hotel-h2.rating}."})
    assert judge(wrong, best, CandidateTask.GROUNDED_DECISION)["corrected_pass"] is False


@needs_texts
def test_every_successful_lookup_answers_with_data_in_every_language() -> None:
    rows = [row for row in build_prepared_scenarios() if row.grounded_target
            and row.request_target.intent == "resource_lookup" and row.grounded_target.state != "unavailable"]
    assert {row.language for row in rows} == {"en", "de", "fr", "it", "pt", "hi", "es", "th"}
    assert all(cited_facts(row.grounded_target.assistant_message) for row in rows if row.grounded_target)
