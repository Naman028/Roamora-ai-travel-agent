"""Constrained output: every correct answer stays reachable, invented structure does not."""
from __future__ import annotations

import pytest

from backend.fine_tuning.v2.candidate_contracts import CandidateTask
from backend.fine_tuning.v2.candidate_data.contracts import PreparedScenario
from backend.fine_tuning.v2.candidate_data.prepared_scenarios import build_prepared_scenarios
from backend.fine_tuning.v2.candidate_data.question_scenarios import EVALUATED_AT, make_question_scenario
from backend.fine_tuning.v2.candidate_data.serialization import render_training_records
from backend.fine_tuning.v2.candidate_data.travel_scenarios import build_travel_scenarios
from backend.fine_tuning.v2.constrained_decoding import ConstrainedGreedy, Grammar, grammar_for

REQUEST = '{"extracted_constraints":{},"intent":"resource_lookup",'
END = 999


def grammar(scenario: PreparedScenario, task: CandidateTask) -> Grammar:
    context = scenario.request_context if task == CandidateTask.REQUEST_PLAN else scenario.grounded_context
    assert context is not None
    return grammar_for(context, scenario.evidence, evaluated_at=EVALUATED_AT)


def choose(checker: Grammar, written: str, *ranked: str) -> tuple[str, ConstrainedGreedy]:
    """Pick from the model's ranking; ``""`` means it stopped."""
    decoder = ConstrainedGreedy(checker, [piece.encode() for piece in ranked], 0, END)
    token = decoder.choose(written.encode(), list(range(len(ranked))))
    return "" if token == END else ranked[token], decoder


def test_every_reference_answer_is_reachable() -> None:
    for scenario in build_prepared_scenarios():
        for record in render_training_records(scenario):
            checker, text = grammar(scenario, record.task), record.completion[0].content
            assert checker.check(text) == "complete", record.record_id
            cuts = range(len(text)) if scenario.language in ("en", "th") and len(text) < 500 else range(0, len(text), 41)
            assert all(checker.check(text[:cut]) == "partial" for cut in cuts), record.record_id


def test_every_run_004_answer_is_reachable() -> None:
    for scenario in build_travel_scenarios():
        for record in render_training_records(scenario):
            assert grammar(scenario, record.task).check(record.completion[0].content) == "complete", record.record_id


@pytest.mark.parametrize("text", [
    REQUEST + '"itinerary_day":2',
    REQUEST + '"missing_essential_fields":["price"]',
    REQUEST + '"requested_resources":["weather"],"response_language":"en","schema_version":"roamora_request_plan_v2_1"}',
    '{"extracted_constraints":{"departure_date":"2026-13',
    '{"extracted_constraints":{"budget_amount":100}',
    '{"extracted_constraints":{"departure_date":"2026-02-30"',
    '{"extracted_constraints":{"travellers":99',
    REQUEST + '"requested_resources":["weather","weather"',
])
def test_invalid_request_structure_is_blocked(text: str) -> None:
    assert grammar(make_question_scenario("weather_now", "en"), CandidateTask.REQUEST_PLAN).check(text) == "invalid"


@pytest.mark.parametrize("message", ["It is 2", "It is {weather-w1.hu_", "It is {weather-w2", "It is {weather-w2.temperature}", "It is {temp"])
def test_answers_cannot_start_an_unsupplied_value(message: str) -> None:
    checker = grammar(make_question_scenario("weather_now", "en"), CandidateTask.GROUNDED_DECISION)
    assert checker.check('{"assistant_message":"It is {weather-w1.te') == "partial"
    assert checker.check('{"assistant_message":"' + message) == "invalid"


def test_model_choice_is_kept_when_valid_and_replaced_when_not() -> None:
    checker = grammar(make_question_scenario("weather_now", "en"), CandidateTask.REQUEST_PLAN)
    written = REQUEST + '"requested_resources":["flight'
    assert choose(checker, written, 's"', ' prices"')[0] == 's"'
    assert choose(checker, written, ' prices"', 's"')[0] == 's"'


def test_low_ranked_continuation_is_still_found() -> None:
    checker = grammar(make_question_scenario("weather_now", "en"), CandidateTask.REQUEST_PLAN)
    decoder = ConstrainedGreedy(checker, [b"xyz", b"sponse", b"quested"], 0, END)
    assert decoder.choose(b'{"extracted_constraints":{},"intent":"resource_lookup","re', [0], lambda: [1, 2]) == 1
    assert decoder.choose(b'{"extracted_constraints":{},"intent":"resource_lookup","re', [0], lambda: [0]) == END
    assert decoder.outcome == "dead_end"


def test_unknown_tool_is_declined_not_swapped_for_a_registered_one() -> None:
    checker = grammar(make_question_scenario("weather_now", "en"), CandidateTask.REQUEST_PLAN)
    token, decoder = choose(checker, REQUEST + '"requested_resources":["', "train", "flights")
    assert (token, decoder.outcome) == ("", "unsupported_request")


def test_days_the_user_did_not_change_are_copied_exactly() -> None:
    scenario = next(row for row in build_prepared_scenarios() if row.grounded_context
                    and row.grounded_context.modified_days and row.language == "en")
    assert scenario.grounded_target
    target = render_training_records(scenario)[1].completion[0].content
    untouched = next(day for day in scenario.grounded_target.itinerary
                     if scenario.grounded_context and day.day not in scenario.grounded_context.modified_days)
    changed = target.replace(untouched.ordered_place_ids[0], "place-other", 1)
    assert grammar(scenario, CandidateTask.GROUNDED_DECISION).check(changed) == "invalid"


def test_an_itinerary_cannot_be_left_incomplete_or_use_an_unfit_place() -> None:
    scenario = next(row for row in build_prepared_scenarios() if row.grounded_context
                    and row.grounded_context.modified_days == [2] and row.language == "en")
    text = render_training_records(scenario)[1].completion[0].content
    start, first = text[:text.index("[{") + 1], text[text.index("[{") + 1:text.index(",{")]
    day = first + ',{"date":"2026-12-28","day":2,"ordered_place_ids":["'
    checker = grammar(scenario, CandidateTask.GROUNDED_DECISION)
    assert checker.check(start + day + 'place-replacement"]}]') == "partial"
    assert checker.check(start + first + "]") == "invalid"
    assert checker.check(start + first + ',{"date":"2026-12-28","ordered_place_ids":["place-replacement"]}') == "invalid"
    # Open on both days, but already planned for the first one; then not usable at all.
    everywhere = [item.model_copy(update={"eligible_dates": [day.date for day in scenario.grounded_context.existing_itinerary]})
                  for item in scenario.evidence]
    assert grammar(scenario.model_copy(update={"evidence": everywhere}), CandidateTask.GROUNDED_DECISION).check(start + day + "place-p1") == "invalid"
    closed = scenario.grounded_context.model_copy(update={"available_resources": [
        item.model_copy(update={"usable": item.resource_id != "place-replacement"}) for item in scenario.grounded_context.available_resources]})
    assert grammar(scenario.model_copy(update={"grounded_context": closed}), CandidateTask.GROUNDED_DECISION).check(start + day + "place-r") == "invalid"


def test_half_written_characters_are_allowed_only_in_free_text() -> None:
    checker = grammar(make_question_scenario("tipping", "th"), CandidateTask.REQUEST_PLAN)
    decoder = ConstrainedGreedy(checker, [], 0, END)
    half = "ไ".encode()[:2]
    assert decoder._check(b'{"assistant_message":"' + half) == "partial"
    assert decoder._check(b'{"' + half) == "invalid"
