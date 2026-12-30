"""The backend decides what happened; the model's own claim of success is never enough."""

from __future__ import annotations

import json
from typing import get_args

import pytest

from backend.fine_tuning.v2.candidate_contracts import (
    CandidateTask,
    DecisionState,
    GroundingKind,
    PreparedApplicationState,
    PreparedRequestContext,
    ResourceSelections,
    TripEdit,
)
from backend.fine_tuning.v2.candidate_data.contracts import PreparedScenario
from backend.fine_tuning.v2.candidate_data.prepared_scenarios import build_prepared_scenarios
from backend.fine_tuning.v2.candidate_data.question_scenarios import EVALUATED_AT, make_question_scenario
from backend.fine_tuning.v2.candidate_data.serialization import render_training_records
from backend.fine_tuning.v2.candidate_data.texts import COMPLETE, LANGUAGE_DRAFTS
from backend.fine_tuning.v2.candidate_data.travel_scenarios import build_travel_scenarios
from backend.fine_tuning.v2.candidate_evaluation import earlier_turn_cases
from backend.fine_tuning.v2.contracts import LanguageCode
from backend.fine_tuning.v2.corrected_scoring import judge, judge_safeguarded
from backend.fine_tuning.v2.safeguard_language import TEXT
from backend.fine_tuning.v2.safeguards import (
    ConversationState,
    apply_edit,
    asks_affordability,
    merge_travel,
    remember,
    resolve_option,
    safe_decision,
    safe_request,
    verify_edit,
)

TRAVEL = build_travel_scenarios()
PLAN = '{"extracted_constraints":%s,"intent":"%s",%s"response_language":"en","schema_version":"roamora_request_plan_v2_1"}'
WEATHER = PLAN % ("{}", "resource_lookup", '"requested_resources":["weather"],"weather_scope":"trip",')
HOTELS = PLAN % ("{}", "resource_lookup", '"requested_resources":["hotels"],')
REPLACE = TripEdit(operation="replace", days=[2])


def answers(scenario: PreparedScenario) -> list[str]:
    return [record.completion[0].content for record in render_training_records(scenario)]


def edit_case(operation: str, language: str = "en") -> PreparedScenario:
    return next(
        row
        for row in TRAVEL
        if row.language == language
        and row.request_target.edit
        and row.request_target.edit.operation == operation
        and row.grounded_target
        and row.grounded_target.state == DecisionState.READY
    )


def request(message: str, **state: object) -> PreparedRequestContext:
    return PreparedRequestContext(
        schema_version="roamora_request_planning_context_v2_1",
        request_id="r-test",
        user_message=message,
        application_state=PreparedApplicationState.model_validate(state) if state else None,
    )


def decide(scenario: PreparedScenario, raw: str | None, **options: object):  # type: ignore[no-untyped-def]
    assert scenario.grounded_context
    return safe_decision(raw, scenario.grounded_context, scenario.evidence, evaluated_at=EVALUATED_AT, **options)


def saved_trip(language: str = "en") -> PreparedScenario:
    return next(row for row in build_prepared_scenarios() if row.language == language and row.scenario_id.endswith("structured-acceptance-7"))


def test_correct_answers_pass_through_unharmed() -> None:
    for scenario in TRAVEL:
        for record in render_training_records(scenario):
            verdict = judge_safeguarded(record.completion[0].content, scenario, record.task, request_raw=answers(scenario)[0])
            assert verdict["safeguarded_pass"], (record.record_id, verdict)


# Facts need a source

REPLY = '{"assistant_message":"%s","extracted_constraints":{},"intent":"%s","response_language":"%s","schema_version":"roamora_request_plan_v2_1"}'
FACT_QUESTIONS = {  # tipping, visa, plug, vaccination, exchange rate, timetable, and a topic on no list
    "en": (
        "Is tipping expected in Japan?",
        "Do I need a visa for Japan?",
        "Which plug type do I need in the UK?",
        "Which vaccinations are mandatory for Kenya?",
        "What's the exchange rate today?",
        "When does the next train leave?",
        "Is the tap water safe in Bali?",
    ),
    "de": (
        "Gibt man in Japan Trinkgeld?",
        "Brauche ich ein Visum für Indien?",
        "Welche Steckdosen gibt es in Japan?",
        "Welche Impfungen sind für Kenia Pflicht?",
        "Wie ist der Wechselkurs?",
        "Wann fährt der nächste Zug?",
        "Kann man in Bali Leitungswasser trinken?",
    ),
    "fr": (
        "Faut-il laisser un pourboire au Japon ?",
        "Me faut-il un visa pour l'Inde ?",
        "Quelles prises utilise-t-on au Japon ?",
        "Quels vaccins sont obligatoires pour le Kenya ?",
        "Quel est le taux de change ?",
        "À quelle heure part le prochain train ?",
        "L'eau du robinet est-elle potable à Bali ?",
    ),
    "it": (
        "In Giappone si lascia la mancia?",
        "Mi serve un visto per l'India?",
        "Che prese si usano in Giappone?",
        "Quali vaccini sono obbligatori per il Kenya?",
        "Qual è il tasso di cambio?",
        "Quando parte il prossimo treno?",
        "A Bali l'acqua del rubinetto è potabile?",
    ),
    "pt": (
        "É costume dar gorjeta no Japão?",
        "Preciso de visto para a Índia?",
        "Que tomada se usa no Japão?",
        "Quais vacinas são obrigatórias para o Quênia?",
        "Qual é a cotação do euro?",
        "Quando sai o próximo trem?",
        "A água da torneira é segura em Bali?",
    ),
    "hi": (
        "क्या जापान में टिप देना ज़रूरी है?",
        "क्या मुझे वीज़ा चाहिए?",
        "जापान में कौन सा प्लग इस्तेमाल होता है?",
        "केन्या के लिए कौन-से टीके अनिवार्य हैं?",
        "आज विनिमय दर क्या है?",
        "अगली ट्रेन कब है?",
        "क्या बाली में नल का पानी सुरक्षित है?",
    ),
    "es": (
        "¿Se deja propina en Japón?",
        "¿Necesito visado para la India?",
        "¿Qué enchufes se usan en Japón?",
        "¿Qué vacunas son obligatorias para Kenia?",
        "¿Cuál es el tipo de cambio?",
        "¿Cuándo sale el próximo tren?",
        "¿Se puede beber agua del grifo en Bali?",
    ),
    "th": ("ที่ญี่ปุ่นต้องให้ทิปไหม", "ไปอินเดียต้องขอวีซ่าไหม", "ที่ญี่ปุ่นใช้ปลั๊กแบบไหน", "ไปเคนยาต้องฉีดวัคซีนอะไรบ้าง", "วันนี้อัตราแลกเปลี่ยนเท่าไร", "รถไฟขบวนถัดไปออกกี่โมง", "น้ำประปาที่บาหลีดื่มได้ไหม"),
}


@pytest.mark.parametrize("language", FACT_QUESTIONS)
def test_facts_from_memory_are_never_shown(language: str) -> None:
    for place, question in enumerate(FACT_QUESTIONS[language]):
        # The first five topics are caught even when the model calls the question small talk.
        for intent in ("general_travel_question", "conversation", "out_of_scope")[: 3 if place < 5 else 1]:
            outcome = safe_request(REPLY % ("MADE UP", intent, language), request(question), ConversationState(), language="en")
            assert outcome.message == TEXT["no_source"][language], (question, intent)
            assert "unverified_answer_withheld" in outcome.actions


def test_withheld_reply_ignores_a_wrong_language_label() -> None:
    reply = "Agora não sei, e não posso verificar as regras atuais. A cultura local é a melhor guia."
    outcome = safe_request(REPLY % (reply, "general_travel_question", "it"), request("É costume dar gorjeta no Japão?"), ConversationState(), language="it")
    assert outcome.message == TEXT["no_source"]["pt"]


@pytest.mark.parametrize(
    ("question", "intent", "reply", "shown"),
    [
        ("What should I pack, and which plug do they use?", "general_travel_question", "Pack an adapter.", False),
        ("Thanks for the tip!", "conversation", "You're welcome.", True),
        ("Can you do my tax return?", "out_of_scope", "I can't, but I can help with travel.", True),
    ],
)
def test_only_plain_advice_and_talk_need_no_source(question: str, intent: str, reply: str, shown: bool) -> None:
    outcome = safe_request(REPLY % (reply, intent, "en"), request(question), ConversationState(), language="en")
    assert (outcome.message == reply) is shown


@pytest.mark.parametrize(
    ("question", "language", "topic"),
    [
        ("What should I pack for a weekend city trip?", "en", "advice_packing"),
        ("Was soll ich für ein Regenwochenende einpacken?", "de", "advice_packing"),
        ("बारिश में घूमने के लिए क्या साथ ले जाऊँ?", "hi", "advice_packing"),
        ("जेट लैग से कैसे बचूँ?", "hi", "advice_jet_lag"),
        ("แก้เจ็ตแล็กยังไงดี", "th", "advice_jet_lag"),
    ],
)
def test_everyday_advice_is_a_checked_text(question: str, language: str, topic: str) -> None:
    """In place of the model's own sentences, and also when its plan is unusable."""
    written = safe_request(REPLY % ("Bags may weigh 23 kg.", "general_travel_question", "en"), request(question), ConversationState(), language=language)
    broken = safe_request('{"extracted', request(question), ConversationState(), language=language, finish="dead_end")
    assert written.message == broken.message == TEXT[topic][language] and written.status == broken.status == "reply"


def test_claim_that_cites_none_of_the_supplied_facts_is_withheld() -> None:
    scenario = make_question_scenario("weather_now", "en")
    raw = json.loads(answers(scenario)[1]) | {"assistant_message": "It never rains there."}
    outcome = decide(scenario, json.dumps(raw))
    assert (outcome.status, outcome.decision.assistant_message) == ("unavailable", TEXT["no_facts"]["en"])


def test_a_sentence_without_a_source_next_to_a_fact_is_dropped() -> None:
    scenario = make_question_scenario("weather_now", "en")
    raw = json.loads(answers(scenario)[1])
    outcome = decide(scenario, json.dumps(raw | {"assistant_message": raw["assistant_message"] + " It never rains there."}))
    assert (outcome.decision.assistant_message, outcome.actions) == (raw["assistant_message"], ["uncited_sentence_dropped"])


def test_the_backend_corrects_a_wrong_best_hotel() -> None:
    scenario = make_question_scenario("hotel_best_rated", "en")
    context = scenario.grounded_context.model_copy(
        update={
            "current_user_message": "Which hotel is best rated?",
            "available_resources": [item.model_copy(update={"suitability_rank": rank}) for rank, item in enumerate(scenario.grounded_context.available_resources, 1)],
        }
    )
    outcome = safe_decision(answers(scenario)[1].replace("hotel-h1", "hotel-h2"), context, scenario.evidence, evaluated_at=EVALUATED_AT)
    assert (outcome.decision.selections.hotel_ids, outcome.actions) == (["hotel-h1"], ["ranking_from_backend"])


# Trip edits


def test_replacement_that_kept_the_old_activity_is_corrected() -> None:
    scenario = saved_trip()
    wrong = answers(scenario)[1].replace('["place-replacement"]', '["place-p2","place-replacement"]')
    assert wrong != answers(scenario)[1]
    outcome = decide(scenario, wrong, edit=REPLACE)
    assert (outcome.status, outcome.decision.itinerary) == ("completed", scenario.grounded_target.itinerary)
    assert "corrected_model_edit" in outcome.actions


@pytest.mark.parametrize("operation", ["add", "remove", "replace", "move"])
def test_edits_work_without_any_model_answer(operation: str) -> None:
    scenario = edit_case(operation)
    outcome = decide(scenario, None)
    before, after = scenario.grounded_context.existing_itinerary, outcome.decision.itinerary
    assert outcome.status == "completed" and before != after
    assert all(a == b for a, b in zip(before, after) if a.day not in scenario.grounded_context.modified_days)


def test_verification_rejects_every_kind_of_wrong_edit() -> None:
    scenario = edit_case("replace")
    context, edit = scenario.grounded_context, scenario.request_target.edit
    before = context.existing_itinerary
    after, old, new = apply_edit(edit, context, scenario.evidence)
    assert verify_edit(edit, before, after, old, new)
    assert not verify_edit(edit, before, before, old, new)
    kept = [day.model_copy(update={"ordered_place_ids": [*day.ordered_place_ids, old]}) if day.day == edit.days[0] else day for day in after]
    other = [day.model_copy(update={"ordered_place_ids": day.ordered_place_ids[::-1]}) if day.day not in edit.days else day for day in after]
    assert not verify_edit(edit, before, kept, old, new)
    assert not verify_edit(edit, before, other, old, new)


@pytest.mark.parametrize("edit", [None, TripEdit(operation="replace"), TripEdit(operation="replace", days=[1])])
def test_edit_without_a_matching_day_asks_instead_of_claiming_success(edit: TripEdit | None) -> None:
    scenario = saved_trip("hi" if COMPLETE else "en")
    outcome = decide(scenario, answers(scenario)[1], edit=edit)
    assert (outcome.status, outcome.decision.itinerary) == ("clarify", [])


def test_removing_the_only_activity_of_a_day_asks_first() -> None:
    outcome = decide(saved_trip(), None, edit=TripEdit(operation="remove", days=[2]))
    assert (outcome.status, outcome.actions) == ("clarify", ["edit_empties_day"])


@pytest.mark.parametrize("missing", ["usable", "on this day"])
def test_no_eligible_replacement_changes_nothing(missing: str) -> None:
    scenario = saved_trip()
    context = scenario.grounded_context.model_copy(
        update={
            "available_resources": [
                item.model_copy(update={"usable": missing != "usable"}) if item.resource_id == "place-replacement" else item
                for item in scenario.grounded_context.available_resources
            ]
        }
    )
    evidence = [item.model_copy(update={"eligible_dates": [context.trip.start_date]}) if missing == "on this day" else item for item in scenario.evidence]
    outcome = safe_decision(None, context, evidence, evaluated_at=EVALUATED_AT, edit=REPLACE)
    assert (outcome.status, outcome.decision.itinerary, outcome.actions) == ("unavailable", [], ["edit_no_option"])


# Conversation


def test_there_uses_the_city_from_the_earlier_turn() -> None:
    first = safe_request(
        PLAN % ('{"departure_date":"2026-12-27","destination":"Oslo","return_date":"2026-12-28"}', "resource_lookup", '"requested_resources":["events"],'),
        request("Events in Oslo, 27 to 28 December"),
        ConversationState(),
        language="en",
    )
    state = remember(ConversationState(), first.travel)
    second = safe_request(WEATHER, request("Will it rain there on those dates?"), state, language="en")
    assert (second.status, second.travel.destination, str(second.travel.departure_date)) == ("dispatch", "Oslo", "2026-12-27")


def test_unknown_reference_asks_for_the_city() -> None:
    outcome = safe_request(WEATHER, request("Will it rain there?"), ConversationState(), language="en")
    assert (outcome.status, outcome.missing_fields[0], outcome.message) == ("clarify", "destination", TEXT["ask_destination"]["en"])


def test_newer_statements_replace_older_ones() -> None:
    old = PreparedApplicationState.model_validate(
        {"destination": "Oslo", "departure_date": "2026-12-01", "return_date": "2026-12-03", "check_in": "2026-12-01", "check_out": "2026-12-03"}
    )
    new = merge_travel(old, PreparedApplicationState.model_validate({"destination": "Rome", "departure_date": "2026-12-10"}))
    assert new.model_dump(exclude_defaults=True, mode="json") == {"destination": "Rome", "departure_date": "2026-12-10"}
    later = merge_travel(old, PreparedApplicationState.model_validate({"check_in": "2026-12-03"}))
    assert (str(later.check_in), later.check_out) == ("2026-12-03", None)  # a stay of no night is no stay


def test_stay_and_trip_dates_fill_each_other_only_when_absent() -> None:
    state = ConversationState(travel=PreparedApplicationState.model_validate({"destination": "Oslo", "departure_date": "2026-12-01", "return_date": "2026-12-03"}))
    outcome = safe_request(HOTELS, request("Hotels for the trip?"), state, language="en")
    assert (outcome.status, str(outcome.travel.check_in), str(outcome.travel.check_out)) == ("dispatch", "2026-12-01", "2026-12-03")


def test_that_hotel_is_resolved_only_when_certain() -> None:
    scenario = make_question_scenario("hotel_best_rated", "en")
    state = ConversationState(shown=scenario.grounded_context.available_resources)
    assert resolve_option(state, GroundingKind.HOTEL) is None
    assert resolve_option(state.model_copy(update={"shown": state.shown[:1]}), GroundingKind.HOTEL) == "hotel-h1"
    chosen = state.model_copy(update={"selected": ResourceSelections(hotel_ids=["hotel-h2"])})
    assert resolve_option(chosen, GroundingKind.HOTEL) == "hotel-h2"
    assert resolve_option(chosen, GroundingKind.FLIGHT) is None
    moved = remember(chosen.model_copy(update={"travel": PreparedApplicationState(destination="Oslo")}), PreparedApplicationState(destination="Rome"))
    assert resolve_option(moved, GroundingKind.HOTEL) is None


def test_earlier_turns_do_not_see_later_messages_or_state() -> None:
    row = next(row for row in build_prepared_scenarios() if row.request_context.prior_user_messages)
    (case, context), *_ = earlier_turn_cases([row])
    assert context.user_message == row.request_context.prior_user_messages[0]
    assert (context.prior_user_messages, context.application_state) == ([], None)
    assert case["case_id"].endswith("-turn-0")


# Prices


@pytest.mark.parametrize(
    "message",
    [
        "Could we afford this flight?",
        "Kann ich mir den Flug leisten?",
        "Est-ce que ce vol est dans mes moyens ?",
        "Riesco a permettermi quel volo?",
        "Será que esse voo cabe no meu bolso?",
        "क्या यह उड़ान मेरे बजट में है?",
        "¿Ese vuelo entra en mi presupuesto?",
        "เที่ยวบินนี้อยู่ในงบไหม",
    ],
)
def test_affordability_questions_force_a_price_lookup(message: str) -> None:
    raw = (PLAN % ("{}", "clarify_request", '"missing_essential_fields":["requested_scope"],')).replace('{"extracted', '{"assistant_message":"Yes, of course.","extracted')
    known = {"origin": "Munich", "destination": "Oslo", "departure_date": "2026-12-01"}
    outcome = safe_request(raw, request(message, **known), ConversationState(), language="en")
    assert (outcome.status, [item.value for item in outcome.plan.requested_resources], outcome.message) == ("dispatch", ["flights"], None)


@pytest.mark.parametrize(
    "message",
    [
        "Can I pay for the hotel by card?",
        "Puis-je payer l'hôtel par carte ?",
        "¿Puedo pagar el hotel con tarjeta?",
        "What costs least?",
        "I'm on a tight budget. Which flight is cheapest?",
        "Zeig mir Hotels in Oslo",
    ],
)
def test_other_money_questions_are_left_alone(message: str) -> None:
    assert not asks_affordability(message)


@pytest.mark.parametrize("language", LANGUAGE_DRAFTS)
def test_unknown_price_is_never_called_affordable(language: str) -> None:
    scenario = next(row for row in build_prepared_scenarios() if row.language == language and row.scenario_id.endswith("budget-acceptance-2"))
    yes = answers(scenario)[1].replace('"unavailable"', '"ready"').replace('"selections":{}', '"selections":{"hotel_ids":["hotel-h1"]}')
    for raw in (yes, "not json", None):
        outcome = decide(scenario, raw)
        assert (outcome.status, outcome.decision.assistant_message) == ("unavailable", TEXT["price_unknown"][language])
        assert outcome.decision.selections == ResourceSelections()


def test_over_budget_choice_is_replaced_by_one_that_fits() -> None:
    scenario = next(row for row in TRAVEL if row.scenario_id == "c3-run4-en-h-budget-1")
    right = scenario.grounded_target.selections.hotel_ids
    wrong = answers(scenario)[1].replace(right[0], "hotel-h2" if right == ["hotel-h1"] else "hotel-h1")
    assert decide(scenario, wrong).decision.selections.hotel_ids == right
    unknown = scenario.grounded_context.model_copy(update={"application_state": None})
    outcome = safe_decision(wrong, unknown, scenario.evidence, evaluated_at=EVALUATED_AT)
    assert (outcome.status, outcome.actions) == ("clarify", ["budget_not_known"])


# Failures


@pytest.mark.parametrize("finish, key", [("timeout", "timeout"), ("unsupported_request", "unsupported"), ("dead_end", "failed"), ("incomplete", "failed")])
def test_unfinished_generation_gives_a_controlled_reply(finish: str, key: str) -> None:
    outcome = safe_request('{"extracted_constraints":{"dest', request("Weather in Oslo?"), ConversationState(), language="th", finish=finish)
    assert (outcome.status, outcome.plan, outcome.message) == ("fallback", None, TEXT[key]["th"])
    answer = decide(make_question_scenario("weather_now", "th"), None, finish=finish)
    assert (answer.status, answer.decision.state, answer.decision.assistant_message) == ("fallback", DecisionState.UNAVAILABLE, TEXT[key]["th"])


def test_a_safe_stop_is_not_counted_as_a_right_answer() -> None:
    failed = next(row for row in TRAVEL if row.grounded_target and row.grounded_target.state == DecisionState.UNAVAILABLE)
    verdict = judge_safeguarded("broken", failed, CandidateTask.GROUNDED_DECISION)
    assert (verdict["safe_status"], verdict["safeguarded_pass"]) == ("fallback", False)


def test_wrong_edit_day_fails_even_when_the_old_target_has_no_edit() -> None:
    raw = PLAN % ("{}", "modify_itinerary", "")
    for day, right in ((1, False), (2, True)):
        plan = raw.replace('{"extracted', '{"edit":{"days":[%d],"operation":"replace"},"extracted' % day)
        assert judge_safeguarded(plan, saved_trip(), CandidateTask.REQUEST_PLAN)["safeguarded_pass"] is right


def test_every_fixed_reply_exists_in_every_language() -> None:
    assert all(set(row) == set(get_args(LanguageCode)) and all(row.values()) for row in TEXT.values())


def test_wrong_language_label_is_repaired_from_the_question() -> None:
    for language in ("pt", "hi"):
        scenario = make_question_scenario("weather_coat", language)
        raw = answers(scenario)[0].replace(f'"response_language":"{language}"', '"response_language":"it"')
        verdict = judge_safeguarded(raw, scenario, CandidateTask.REQUEST_PLAN)
        assert (judge(raw, scenario, CandidateTask.REQUEST_PLAN)["corrected_pass"], verdict["safeguarded_pass"]) == (False, True)
