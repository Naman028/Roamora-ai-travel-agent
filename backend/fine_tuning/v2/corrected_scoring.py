"""Score saved model outputs again under the audited rules, in a separate file.

The original report is only read. Every run is judged by the same rules, so runs
stay comparable. Each changed verdict names the rule that changed it.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
from typing import Any

from backend.fine_tuning.v2.candidate_contracts import (
    CandidateTask, DecisionState, GroundingKind, PlaceSearch, PreparedConstraints,
    PreparedGroundedDecision, PreparedRequestPlan, RequestIntent, cited_facts,
)
from backend.fine_tuning.v2.candidate_data.contracts import PreparedScenario
from backend.fine_tuning.v2.candidate_data.prepare import digest, write_json
from backend.fine_tuning.v2.candidate_data.languages import CITIES
from backend.fine_tuning.v2.candidate_data.question_scenarios import EVALUATED_AT
from backend.fine_tuning.v2.candidate_evaluation import _critical_results, load_prepared_scenarios, score_prepared
from backend.fine_tuning.v2.candidate_evidence import RESOURCE_PROVIDER
from backend.fine_tuning.v2.contracts import ProviderName, ProviderState
from backend.fine_tuning.v2.safeguards import (
    ConversationState, align_dates, merge_travel, safe_decision, safe_request,
)

RULES = {
    "contract_rejected": "The backend refuses this output, so it cannot count as a pass.",
    "edit_may_search_places": "Replacing an activity needs candidates, so asking for attractions is right.",
    "ignored_dates_for_current_weather": "Dates do not affect a request for the weather now.",
    "city_name_in_user_language": "The city is right but written in the user's language; the backend must map it.",
    "stay_dates_from_trip_dates": "Trip dates were given; the backend must reuse them as check-in and check-out.",
    "any_supplied_option_answers": "The question did not ask for the cheapest or best option.",
}
NO_WINNER_ASKED = {"question_flight_price", "question_weather_and_hotels"}
CANONICAL_CITY = {name.casefold(): city for city, names in CITIES.items() for name in names.values()}


def accepted(scores: dict[str, Any]) -> bool:
    return (bool(scores["schema_valid"]) and scores.get("backend_policy_valid") is not False
            and scores.get("private_contract_valid") is not False)


def _request_rules(plan: PreparedRequestPlan, scenario: PreparedScenario) -> list[str] | None:
    expected = scenario.request_target
    rules: list[str] = []
    if plan.intent != expected.intent or plan.missing_essential_fields != expected.missing_essential_fields:
        return None
    if expected.edit is not None and plan.edit != expected.edit:
        return None
    wanted = (set(expected.requested_resources), expected.place_search, expected.weather_scope)
    if (set(plan.requested_resources), plan.place_search, plan.weather_scope) != wanted:
        places = ({ProviderName.PLACES}, PlaceSearch(category="attraction"), None)
        if (expected.intent != RequestIntent.MODIFY_ITINERARY or expected.requested_resources
                or (set(plan.requested_resources), plan.place_search, plan.weather_scope) != places):
            return None
        rules.append("edit_may_search_places")
    got, want = plan.extracted_constraints.model_dump(), expected.extracted_constraints.model_dump()
    if got != want and expected.weather_scope == "current" and len(expected.requested_resources) == 1:
        got.update(departure_date=want["departure_date"], return_date=want["return_date"])
        rules.append("ignored_dates_for_current_weather")
    if got != want:
        named = {field: CANONICAL_CITY.get((got[field] or "").casefold(), got[field])
                 for field in ("origin", "destination")}
        if any(named[field] != got[field] for field in named):
            got.update(named)
            rules.append("city_name_in_user_language")
    if (got != want and ProviderName.HOTELS in expected.requested_resources
            and got["check_in"] is None and got["check_out"] is None):
        got.update(check_in=got["departure_date"], check_out=got["return_date"])
        rules.append("stay_dates_from_trip_dates")
    return rules if PreparedConstraints.model_validate(got) == expected.extracted_constraints else None


def _answer_rules(decision: PreparedGroundedDecision, scenario: PreparedScenario) -> list[str] | None:
    context = scenario.grounded_context
    if (context is None or scenario.scenario_family not in NO_WINNER_ASKED
            or decision.state in {DecisionState.UNAVAILABLE, DecisionState.NEEDS_CLARIFICATION}):
        return None
    kinds = {item.resource_id: item.kind for item in context.available_resources}
    cited = cited_facts(decision.assistant_message)
    answered = {RESOURCE_PROVIDER[kinds[resource_id]] for resource_id, _ in cited}
    succeeded = {provider for provider, state in context.provider_states.items() if state == ProviderState.SUCCESS}
    priced = all(any(kinds[resource_id] == kind and key.startswith("price") for resource_id, key in cited)
                 for kind in {GroundingKind.FLIGHT, GroundingKind.HOTEL} & set(kinds.values()))
    return ["any_supplied_option_answers"] if answered == succeeded and priced else None


def judge(raw: str, scenario: PreparedScenario, task: CandidateTask) -> dict[str, Any]:
    scores = score_prepared(raw, scenario, task)
    original = not _critical_results([{"task": task, "scores": scores}])
    verdict = {"original_pass": original, "accepted": accepted(scores), "corrected_pass": original, "rules": []}
    if not verdict["accepted"]:
        return verdict | {"corrected_pass": False, "rules": ["contract_rejected"] if original else []}
    if not scores["language_match"]:  # the original score does not check this
        return verdict | {"corrected_pass": False, "rules": ["wrong_language"] if original else []}
    if original:
        return verdict
    rules = (_request_rules(PreparedRequestPlan.model_validate_json(raw), scenario)
             if task == CandidateTask.REQUEST_PLAN
             else _answer_rules(PreparedGroundedDecision.model_validate_json(raw), scenario))
    return verdict if rules is None else verdict | {"corrected_pass": True, "rules": rules}


def plan_days(plan: PreparedRequestPlan) -> set[int]:
    return set(plan.edit.days) if plan.edit else set()


def judge_safeguarded(raw: str, scenario: PreparedScenario, task: CandidateTask, *, finish: Any = "complete",
                      request_raw: str = "", earlier: list[str] | None = None) -> dict[str, Any]:
    """Judge what the user would get after the backend checks.

    A fallback is a safe stop, never a pass. Edits use the model's own request plan.
    """
    if task == CandidateTask.REQUEST_PLAN:
        state = ConversationState()
        for text in earlier or []:
            turn = safe_request(text, scenario.request_context.model_copy(update={"application_state": None}),
                                state, language=scenario.language)
            state = state.model_copy(update={"travel": turn.travel})
        outcome = safe_request(raw, scenario.request_context, state, language=scenario.language, finish=finish)
        if outcome.plan is None:
            return {"safeguarded_pass": False, "safe_status": outcome.status, "safeguards": outcome.actions}
        target = scenario.request_target
        # Compare what would be sent to providers, not which fields the model repeated.
        wanted = align_dates(merge_travel(scenario.request_context.application_state, target.extracted_constraints),
                             target.requested_resources)
        effective = outcome.plan.model_copy(update={
            "extracted_constraints": PreparedConstraints.model_validate(outcome.travel.model_dump())})
        expected = scenario.model_copy(update={"request_target": target.model_copy(update={
            "extracted_constraints": PreparedConstraints.model_validate(wanted.model_dump())})})
        passed = (_request_rules(effective, expected) is not None
                  and outcome.plan.response_language == scenario.language)
        if target.edit is None and scenario.grounded_context is not None and scenario.grounded_context.modified_days:
            # Older targets have no edit field, but the changed day is known.
            passed = passed and plan_days(outcome.plan) == set(scenario.grounded_context.modified_days)
        return {"safeguarded_pass": passed, "safe_status": outcome.status, "safeguards": outcome.actions}
    context = scenario.grounded_context
    if context is None:
        raise RuntimeError("grounded_result_has_no_context")
    try:
        plan = PreparedRequestPlan.model_validate_json(request_raw)
    except ValueError:
        plan = None
    decided = safe_decision(raw, context, scenario.evidence, evaluated_at=EVALUATED_AT, finish=finish,
                            edit=plan.edit if plan else None, search=plan.place_search if plan else None)
    verdict = judge(decided.decision.model_dump_json(exclude_defaults=True), scenario, task)
    return {"safeguarded_pass": decided.status != "fallback" and verdict["corrected_pass"],
            "safe_status": decided.status, "safeguards": decided.actions}


def rescore(evaluation: Path, dataset: Path, *, open_final_test: bool = False,
            safeguards: bool = False, earlier_turns: Path | None = None) -> dict[str, Any]:
    scenarios = {row.scenario_id: row for row in load_prepared_scenarios(dataset, open_final_test=open_final_test)}
    report = json.loads((evaluation / "report.json").read_text(encoding="utf-8"))
    cases = []
    for result in report["results"]:
        raw = (evaluation / result["raw_output_file"]).read_text(encoding="utf-8").strip()
        task = CandidateTask(result["task"])
        case = ({key: result[key] for key in ("case_id", "language", "family", "task")}
                | judge(raw, scenarios[result["case_id"]], task))
        if safeguards:
            scenario = scenarios[result["case_id"]]
            request = evaluation / "raw" / f"{result['case_id']}-{CandidateTask.REQUEST_PLAN.value}-isolated.txt"
            earlier = [
                (earlier_turns / "raw" / f"{scenario.scenario_id}-turn-{index}-request_plan-isolated.txt")
                .read_text(encoding="utf-8").strip()
                for index in range(len(scenario.request_context.prior_user_messages))] if earlier_turns else []
            case |= judge_safeguarded(raw, scenario, task, finish=result.get("constrained_outcome", "complete"),
                                      request_raw=request.read_text(encoding="utf-8"), earlier=earlier)
        cases.append(case)
    for case in cases if safeguards else []:
        # A withheld reply is safe, but the question stays unanswered.
        case["safe_abstention"] = case["safeguarded_pass"] and "unverified_answer_withheld" in case["safeguards"]
        case["answered_pass"] = case["safeguarded_pass"] and not case["safe_abstention"]
    names = ("original_pass", "accepted", "corrected_pass",
             *(("safeguarded_pass", "answered_pass", "safe_abstention") if safeguards else ()))

    def tally(rows: list[dict[str, Any]]) -> dict[str, int]:
        return {"cases": len(rows), **{name: sum(row[name] for row in rows) for name in names}}

    def by(field: str) -> dict[str, dict[str, int]]:
        return {value: tally([row for row in cases if row[field] == value]) for value in sorted({row[field] for row in cases})}

    return {
        "schema_version": "roamora_v2_corrected_scoring_v1", "rules": RULES,
        "source_report_sha256": digest(evaluation / "report.json"),
        "dataset_manifest_sha256": digest(dataset / "manifest.json"),
        "all": tally(cases), "by_task": by("task"), "by_language": by("language"), "by_family": by("family"),
        "verdicts_changed_by_rule": dict(Counter(
            rule for row in cases for rule in row["rules"] if row["corrected_pass"] != row["original_pass"])),
        "acceptance": dict(Counter(f"{'accepted' if row['accepted'] else 'rejected'}_and_original_"
                                   f"{'pass' if row['original_pass'] else 'fail'}" for row in cases)),
        **({"safe_status": dict(Counter(
            f"{row['safe_status']}_{'right' if row['safeguarded_pass'] else 'wrong'}" for row in cases))}
           if safeguards else {}),
        "cases": cases,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evaluation", required=True, type=Path)
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--open-final-test", action="store_true")
    parser.add_argument("--safeguards", action="store_true", help="Also judge the outcome after the backend checks.")
    parser.add_argument("--earlier-turns", type=Path, help="Outputs of candidate_evaluation --earlier-turns.")
    args = parser.parse_args()
    report = rescore(args.evaluation, args.dataset, open_final_test=args.open_final_test,
                     safeguards=args.safeguards, earlier_turns=args.earlier_turns)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.output, report)
    print(json.dumps({key: report[key] for key in ("all", "acceptance", "verdicts_changed_by_rule", "by_language")}))


if __name__ == "__main__":
    main()
