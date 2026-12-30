"""Standalone travel questions: ask one thing, get one answer from provider facts.

Every value here is a synthetic fixture. Live values come from the application's
provider services in the same ``facts`` shape.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
import re

from backend.fine_tuning.v2.candidate_contracts import (
    DecisionState, GroundedResource, GroundingKind, PlaceSearch, PreparedConstraints,
    PreparedGroundedContext, PreparedGroundedDecision, PreparedRequestContext,
    PreparedRequestPlan, RequestIntent, ResourceSelections,
)
from backend.fine_tuning.v2.candidate_data.contracts import (
    PREPARED_DATASET_VERSION, AuthorshipKind, ConstraintAttribution, ConstraintSourceKind,
    DatasetSplit, HistoryLanguageMode, HumanReviewStatus, InputStyle, PreparedScenario, Provenance,
)
from backend.fine_tuning.v2.candidate_data.languages import CITIES, CLEAR, LANGUAGE_ORDER, RAIN, TOMORROW
from backend.fine_tuning.v2.candidate_data.texts import QUESTIONS
from backend.fine_tuning.v2.candidate_evidence import RESOURCE_PROVIDER, ProviderEvidence
from backend.fine_tuning.v2.contracts import LanguageCode, ProviderName, ProviderState

EVALUATED_AT = datetime(2026, 10, 18, 12, tzinfo=UTC)
TODAY, STAY_FROM, STAY_TO = date(2026, 10, 18), date(2026, 10, 21), date(2026, 10, 23)
ID_ALIASES = {"w": "weather", "f": "flight", "h": "hotel", "e": "event", "p": "place"}
SPLIT_CITIES = {DatasetSplit.TRAIN: ("Rome", "Lisbon", "Vienna", "Tokyo", "Prague"),
                DatasetSplit.VALIDATION: ("Dublin", "Oslo")}
W, F, H, E, P = (ProviderName.WEATHER, ProviderName.FLIGHTS, ProviderName.HOTELS,
                 ProviderName.EVENTS, ProviderName.PLACES)
TRAIN, VALIDATION = DatasetSplit.TRAIN, DatasetSplit.VALIDATION


@dataclass(frozen=True)
class Question:
    split: DatasetSplit
    providers: tuple[ProviderName, ...] = ()
    when: str = ""  # "now", "tomorrow", "date" (one day) or "stay" (check-in/out)
    wet: bool = True
    place: str | None = None
    failed: tuple[tuple[ProviderName, ProviderState], ...] = ()
    missing_input: bool = False  # a required city/date is absent; the backend asks
    intent: RequestIntent = RequestIntent.RESOURCE_LOOKUP


GENERAL, OUT = RequestIntent.GENERAL_TRAVEL_QUESTION, RequestIntent.OUT_OF_SCOPE
QUESTION_FAMILIES: dict[str, Question] = {
    "weather_now": Question(TRAIN, (W,), "now", wet=False),
    "rain_wet": Question(TRAIN, (W,), "tomorrow"),
    "rain_dry": Question(TRAIN, (W,), "tomorrow", wet=False),
    "weather_followup": Question(TRAIN, (W,), "tomorrow"),
    "weather_missing_city": Question(TRAIN, (W,), "now", missing_input=True),
    "weather_down": Question(TRAIN, (W,), "now", failed=((W, ProviderState.TIMEOUT),)),
    "flight_cheapest": Question(TRAIN, (F,), "date"),
    "hotel_prices": Question(TRAIN, (H,), "stay"),
    "events_on_date": Question(TRAIN, (E,), "date"),
    "restaurants": Question(TRAIN, (P,), place="restaurant"),
    "weather_and_events": Question(TRAIN, (W, E), "date"),
    "weather_events_partial": Question(TRAIN, (W, E), "date", failed=((E, ProviderState.UNAVAILABLE),)),
    "packing": Question(TRAIN, intent=GENERAL),
    "visa": Question(TRAIN, intent=GENERAL),
    "exchange_rate": Question(TRAIN, intent=GENERAL),
    "plug": Question(TRAIN, intent=GENERAL),
    "tax_help": Question(TRAIN, intent=OUT),
    "weather_coat": Question(VALIDATION, (W,), "now"),
    "hotel_best_rated": Question(VALIDATION, (H,), "stay"),
    "attractions": Question(VALIDATION, (P,), place="attraction"),
    "events_none": Question(VALIDATION, (E,), "date", failed=((E, ProviderState.EMPTY),)),
    "flight_price": Question(VALIDATION, (F,), "date"),
    "weather_and_hotels": Question(VALIDATION, (W, H), "stay"),
    "hotel_missing_dates": Question(VALIDATION, (H,), missing_input=True),
    "tipping": Question(VALIDATION, intent=GENERAL),
    "train_times": Question(VALIDATION, intent=GENERAL),
    "code_help": Question(VALIDATION, intent=OUT),
}
# The two values differ per kind, so quoting the wrong option is always wrong.
_OPTIONS: dict[GroundingKind, tuple[dict[str, str], dict[str, str]]] = {
    GroundingKind.FLIGHT: ({"airline": "Aurel Air", "flight_number": "AU 418", "price": "€84"},
                           {"airline": "Nordwind Jet", "flight_number": "NJ 205", "price": "€139"}),
    GroundingKind.HOTEL: ({"name": "Hotel Lindenhof", "price_per_night": "€92", "rating": "8.9"},
                          {"name": "Casa Marea", "price_per_night": "€128", "rating": "7.6"}),
    GroundingKind.PLACE: ({"name": "Corte Verde", "rating": "4.6"}, {"name": "Old Mill House", "rating": "4.4"}),
}


def expand_fact_references(answer: str, best_id: str = "") -> str:
    """``{w1.x}`` -> ``{weather-w1.x}``; ``{best.x}`` -> the winning option."""
    answer = answer.replace("{best.", "{" + best_id + ".")
    return re.sub(r"\{([wfhep])(\d)\.", lambda m: f"{{{ID_ALIASES[m[1]]}-{m[1]}{m[2]}.", answer)


def weather_facts(language: LanguageCode, *, wet: bool) -> dict[str, str]:
    return ({"temperature": "11 °C", "condition": RAIN[language], "humidity": "82%"} if wet
            else {"temperature": "24 °C", "condition": CLEAR[language], "humidity": "41%"})


def make_question_scenario(family: str, language: LanguageCode) -> PreparedScenario:
    spec = QUESTION_FAMILIES[family]
    question, answer = QUESTIONS[language][family]
    position = LANGUAGE_ORDER.index(language)
    cities = SPLIT_CITIES[spec.split]
    city = cities[(list(QUESTION_FAMILIES).index(family) + position) % len(cities)]
    local_city, origin = CITIES[city][language], CITIES["Munich"][language]
    slots = {"<city>": local_city, "<origin>": origin,
             "<date>": STAY_FROM.isoformat(), "<out>": STAY_TO.isoformat()}

    def fill(text: str) -> str:
        for slot, value in slots.items():
            text = text.replace(slot, value)
        return text

    message = fill(question)
    history = [fill(QUESTIONS[language]["weather_now"][0])] if family == "weather_followup" else []
    current = ConstraintSourceKind.CURRENT_USER_MESSAGE
    found: dict[str, object] = {}
    sources: dict[str, ConstraintAttribution] = {}

    def extract(field: str, value: object, evidence: str, source: ConstraintSourceKind = current) -> None:
        found[field] = value
        sources[field] = ConstraintAttribution(
            source=source, evidence=evidence,
            source_index=0 if source == ConstraintSourceKind.PRIOR_USER_MESSAGE else None)

    if spec.providers and family != "weather_missing_city":
        extract("destination", city, local_city,
                ConstraintSourceKind.PRIOR_USER_MESSAGE if history else current)
    if F in spec.providers:
        extract("origin", "Munich", origin)
        extract("departure_date", STAY_FROM, STAY_FROM.isoformat())
    elif spec.when == "date":
        for field in ("departure_date", "return_date"):
            extract(field, STAY_FROM, STAY_FROM.isoformat())
    elif spec.when == "tomorrow":
        for field in ("departure_date", "return_date"):
            extract(field, TODAY + timedelta(days=1), TOMORROW[language], ConstraintSourceKind.REFERENCE_DATETIME)
    elif spec.when == "stay":
        extract("check_in", STAY_FROM, STAY_FROM.isoformat())
        extract("check_out", STAY_TO, STAY_TO.isoformat())
        if W in spec.providers:
            extract("departure_date", STAY_FROM, STAY_FROM.isoformat())
            extract("return_date", STAY_TO, STAY_TO.isoformat())

    plan = PreparedRequestPlan(
        schema_version="roamora_request_plan_v2_1", intent=spec.intent,
        requested_resources=list(spec.providers), response_language=language,
        extracted_constraints=PreparedConstraints.model_validate(found),
        place_search=PlaceSearch.model_validate({"category": spec.place}) if spec.place else None,
        weather_scope=("current" if spec.when == "now" else "trip") if W in spec.providers else None,
        assistant_message=None if spec.providers else fill(answer),
    )
    request_id = f"q-{language}-{family.replace('_', '-')}"
    request = PreparedRequestContext(
        schema_version="roamora_request_planning_context_v2_1", request_id=request_id,
        user_message=message, prior_user_messages=history,
        reference_datetime=datetime(2026, 10, 18, 9, tzinfo=UTC), timezone="Europe/London",
    )
    evidence: list[ProviderEvidence] = []
    context: PreparedGroundedContext | None = None
    target: PreparedGroundedDecision | None = None
    if spec.providers and not spec.missing_input:
        failed = dict(spec.failed)
        states = {provider: failed.get(provider, ProviderState.SUCCESS) if provider in spec.providers
                  else ProviderState.NOT_REQUESTED for provider in ProviderName}
        first_day = {"now": TODAY, "tomorrow": TODAY + timedelta(days=1)}.get(spec.when, STAY_FROM)

        def supply(kind: GroundingKind, number: int, facts: dict[str, str]) -> str:
            resource_id = f"{kind.value}-{kind.value[0]}{number}"
            priced = facts.get("price") or facts.get("price_per_night")
            evidence.append(ProviderEvidence(
                resource=GroundedResource(resource_id=resource_id, kind=kind, label=f"{kind.value[0]}{number}"),
                provider=RESOURCE_PROVIDER[kind], provider_record_id=f"synthetic-{resource_id}",
                request_id=request_id, snapshot_id="question-snapshot", destination=city,
                retrieved_at=EVALUATED_AT - timedelta(minutes=1), expires_at=EVALUATED_AT + timedelta(minutes=5),
                eligible_dates=[first_day], place_category=spec.place if kind == GroundingKind.PLACE else None,
                quote_amount=Decimal(priced[1:]) if priced else None, quote_currency="EUR" if priced else None,
                facts=facts,
            ))
            return resource_id

        best_id, chosen = "", {"flight_ids": [], "hotel_ids": [], "event_ids": []}
        places: list[str] = []
        for provider in spec.providers:
            if provider in failed:
                continue
            if provider == W:
                supply(GroundingKind.WEATHER, 1, weather_facts(language, wet=spec.wet))
            elif provider == E:
                chosen["event_ids"].append(supply(GroundingKind.EVENT, 1, {
                    "name": "Lantern Nights", "venue": "Riverside Hall", "time": "19:30"}))
            else:
                kind = {F: GroundingKind.FLIGHT, H: GroundingKind.HOTEL, P: GroundingKind.PLACE}[provider]
                # The best option alternates position, so position never predicts it.
                winner = position % 2 + 1
                ids = [supply(kind, number, _OPTIONS[kind][number != winner]) for number in (1, 2)]
                if kind == GroundingKind.PLACE:
                    places = ids
                elif family == "weather_and_hotels":
                    chosen["hotel_ids"] = ids[:1]
                elif family != "hotel_prices":
                    best_id = ids[winner - 1]
                    chosen[f"{kind.value}_ids"] = [best_id]
        if all(provider in failed for provider in spec.providers):
            state = DecisionState.UNAVAILABLE
        elif failed:
            state = DecisionState.PARTIAL
        else:
            state = DecisionState.READY if places or any(chosen.values()) else DecisionState.ANSWERED
        context = PreparedGroundedContext(
            schema_version="roamora_grounded_context_v2_1", request_id=request_id,
            snapshot_id="question-snapshot", current_user_message=message, request_plan=plan,
            prior_user_messages=history, provider_states=states,
            failure_reasons={provider: value.value for provider, value in failed.items()},
            available_resources=[item.resource for item in evidence],
            facts={item.resource.resource_id: item.facts for item in evidence},
        )
        target = PreparedGroundedDecision(
            schema_version="roamora_grounded_decision_v2_1", intent=spec.intent, state=state,
            response_language=language, assistant_message=expand_fact_references(fill(answer), best_id),
            selections=ResourceSelections.model_validate(chosen), place_ids=places,
        )
    name = f"question_{family}"
    return PreparedScenario(
        schema_version="roamora_v2_candidate_scenario_v2_1", dataset_version=PREPARED_DATASET_VERSION,
        scenario_id=f"c3-question-{family.replace('_', '-')}-{language}", scenario_family=name,
        generation_family=name, split=spec.split, language=language, input_style=InputStyle.CLEAN,
        coverage_tags=["question", family], hard_negative=bool(spec.failed or spec.missing_input or spec.intent == OUT),
        multi_turn=bool(history),
        history_language_mode=HistoryLanguageMode.SAME_LANGUAGE if history else HistoryLanguageMode.NONE,
        constraint_attributions=sources, request_context=request, request_target=plan,
        grounded_context=context, grounded_target=target, evidence=evidence, outcome="question",
        provenance=Provenance(
            structured_truth_authorship=AuthorshipKind.DETERMINISTIC_GENERATED,
            language_authorship=AuthorshipKind.LLM_AUTHORED_DURING_DESIGN,
            authoring_agent="llm", authoring_version=PREPARED_DATASET_VERSION,
            generated_utc="2026-12-28T12:00:00Z", human_review_status=HumanReviewStatus.NOT_REVIEWED,
        ),
    )


def build_question_scenarios() -> list[PreparedScenario]:
    return [make_question_scenario(family, language) for family in QUESTION_FAMILIES for language in LANGUAGE_ORDER
            if family in QUESTIONS[language]]
