"""Corrected dataset release in the canonical V2 path; synthetic evidence only."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from backend.fine_tuning.v2.candidate_contracts import (
    DecisionState, GroundedResource, GroundingKind, MissingEssentialField,
    PlaceSearch, PreparedApplicationState, PreparedConstraints,
    PreparedGroundedContext, PreparedGroundedDecision, PreparedItineraryDay,
    PreparedRequestContext, PreparedRequestPlan, RequestIntent, ResourceSelections,
    TripCalendar, PreferenceCode,
)
from backend.fine_tuning.v2.candidate_data.contracts import (
    AuthorshipKind, ConstraintAttribution, ConstraintSourceKind, DatasetSplit,
    HistoryLanguageMode, HumanReviewStatus, InputStyle, PreparedScenario, Provenance,
    PREPARED_DATASET_VERSION,
)
from backend.fine_tuning.v2.candidate_data.texts import LANGUAGE_DRAFTS, QUESTIONS
from backend.fine_tuning.v2.candidate_data.question_scenarios import (
    EVALUATED_AT, build_question_scenarios, expand_fact_references, weather_facts,
)
from backend.fine_tuning.v2.candidate_evidence import ProviderEvidence
from backend.fine_tuning.v2.contracts import LanguageCode, ProviderName, ProviderState

Outcome = Literal["conversation", "routing", "grounding", "context", "clarification", "budget", "failure", "structured"]
OUTCOMES: tuple[Outcome, ...] = ("conversation", "routing", "grounding", "context", "clarification", "budget", "failure", "structured")


def make_prepared_scenario(
    outcome: Outcome, language: LanguageCode, split: DatasetSplit, *, duration: int = 2,
) -> PreparedScenario:
    words = LANGUAGE_DRAFTS[language]
    validation = split == DatasetSplit.VALIDATION
    index = int(validation)
    family = f"{outcome}_{'acceptance' if validation else 'teaching'}"
    scenario_id = f"c3-prep-{language}-{family.replace('_', '-')}-{duration}"
    request_id = f"r-{language}-{OUTCOMES.index(outcome)}-{duration}-{index}"
    start = date(2026, 12, 27) if validation else date(2026, 11, 2)
    destination = "Oslo" if validation else "Munich"
    state = PreparedApplicationState(
        origin="Munich" if outcome == "grounding" and validation else None, destination=destination, departure_date=start, return_date=start + timedelta(days=duration - 1),
        check_in=start, check_out=start + timedelta(days=duration), budget_amount=100,
        budget_currency="EUR",
    )
    messages = {
        "conversation": words.conversation, "routing": words.places,
        "grounding": words.grounding, "context": words.weather,
        "clarification": words.clarification, "budget": words.budget,
        "failure": words.failure, "structured": words.planning,
    }
    constraints = PreparedConstraints()
    attributions: dict[str, ConstraintAttribution] = {}
    history: list[str] = []
    intent = RequestIntent.RESOURCE_LOOKUP
    providers: list[ProviderName] = []
    category: PlaceSearch | None = None
    missing: list[MissingEssentialField] = []
    direct: str | None = None
    if outcome == "conversation":
        intent = RequestIntent.GENERAL_TRAVEL_QUESTION if validation else RequestIntent.CONVERSATION
        direct = words.help
        if not validation:
            constraints = PreparedConstraints(preferences=[PreferenceCode.QUIET])
            quiet_words = {"en": "quiet", "de": "ruhig", "fr": "calme", "it": "tranquilli",
                           "pt": "tranquilas", "hi": "शांत", "es": "tranquilos", "th": "เงียบสงบ"}
            attributions["preferences.quiet"] = ConstraintAttribution(
                source=ConstraintSourceKind.CURRENT_USER_MESSAGE, evidence=quiet_words[language],
            )
    elif outcome == "clarification":
        intent = RequestIntent.CLARIFY_REQUEST
        missing = [MissingEssentialField.REQUESTED_SCOPE if validation else MissingEssentialField.DESTINATION]
        direct = words.question[index]
    elif outcome == "routing":
        providers = [ProviderName.PLACES]
        category = PlaceSearch(category="attraction" if validation else "restaurant")
    elif outcome == "grounding":
        providers = [ProviderName.FLIGHTS if validation else ProviderName.HOTELS]
    elif outcome == "context":
        providers = [ProviderName.WEATHER]
        if validation:
            history = [f"{destination}, {start.isoformat()} / {(start + timedelta(days=duration - 1)).isoformat()}"]
            state = state.model_copy(update={"destination": None})
            constraints = PreparedConstraints(destination=destination)
            attributions["destination"] = ConstraintAttribution(
                source=ConstraintSourceKind.PRIOR_USER_MESSAGE, source_index=0, evidence=destination,
            )
    elif outcome == "budget":
        providers = [ProviderName.HOTELS]
        if not validation:
            constraints = PreparedConstraints(budget_amount=0, budget_currency="EUR")
            attributions = {field: ConstraintAttribution(
                source=ConstraintSourceKind.CURRENT_USER_MESSAGE, evidence="EUR 0",
            ) for field in ("budget_amount", "budget_currency")}
    elif outcome == "failure":
        providers = [ProviderName.WEATHER if validation else ProviderName.PLACES]
        category = None if validation else PlaceSearch(category="restaurant")
    elif outcome == "structured":
        intent = RequestIntent.MODIFY_ITINERARY if validation else RequestIntent.PLAN_ITINERARY
        providers = [] if validation else [ProviderName.PLACES]
        category = None if validation else PlaceSearch(category="attraction")

    plan = PreparedRequestPlan(
        schema_version="roamora_request_plan_v2_1", intent=intent,
        requested_resources=providers, response_language=language, extracted_constraints=constraints,
        place_search=category, missing_essential_fields=missing, assistant_message=direct,
        weather_scope="trip" if ProviderName.WEATHER in providers else None,
    )
    request = PreparedRequestContext(
        schema_version="roamora_request_planning_context_v2_1", request_id=request_id,
        user_message=messages[outcome][index], application_state=state,
        prior_user_messages=history,
    )
    evidence: list[ProviderEvidence] = []
    resources: list[GroundedResource] = []
    states = {provider: ProviderState.NOT_REQUESTED for provider in ProviderName}
    for provider in providers:
        states[provider] = ProviderState.SUCCESS
    selections = ResourceSelections()
    selected_places: list[str] = []
    itinerary: list[PreparedItineraryDay] = []
    existing: list[PreparedItineraryDay] = []
    failure_reasons: dict[ProviderName, Literal["unsupported", "empty", "timeout", "malformed", "stale", "forecast_horizon", "unavailable"]] = {}
    result = DecisionState.READY

    def add_resource(
        kind: GroundingKind, suffix: str, dates: list[date], *, quote: Decimal | None = None,
        within: bool | None = None, place_category: Literal["attraction", "restaurant"] | None = None,
        suitability: int | None = None, facts: dict[str, str] | None = None,
    ) -> str:
        resource_id = f"{kind.value}-{suffix}"
        resource = GroundedResource(
            resource_id=resource_id, kind=kind, label=suffix,
            within_budget=within, suitability_rank=suitability,
        )
        resources.append(resource)
        provider = {GroundingKind.PLACE: ProviderName.PLACES, GroundingKind.HOTEL: ProviderName.HOTELS,
                    GroundingKind.FLIGHT: ProviderName.FLIGHTS, GroundingKind.WEATHER: ProviderName.WEATHER,
                    GroundingKind.EVENT: ProviderName.EVENTS}[kind]
        evidence.append(ProviderEvidence(
            resource=resource, provider=provider, provider_record_id=f"synthetic-{resource_id}",
            request_id=request_id, snapshot_id="owned-snapshot-a", destination=destination,
            retrieved_at=EVALUATED_AT - timedelta(minutes=1), expires_at=EVALUATED_AT + timedelta(minutes=5),
            eligible_dates=dates, place_category=place_category, quote_amount=quote,
            quote_currency="EUR" if quote is not None else None, facts=facts or {},
        ))
        return resource_id

    answer = "no_data"
    best = ""
    if outcome == "routing":
        selected_places = [add_resource(GroundingKind.PLACE, f"p{number}", [start], place_category=category.category,
                                        facts={"name": name})
                           for number, name in ((1, "Garden Table"), (2, "Harbour Yard"))]
        answer = "attractions" if validation else "restaurants"
    elif outcome == "grounding":
        answer = "pick"
        if validation:
            add_resource(GroundingKind.FLIGHT, "f1", [start], suitability=2, facts={"airline": "Fjord Air"})
            best = add_resource(GroundingKind.FLIGHT, "f2", [start], suitability=1, facts={"airline": "Polar Wings"})
            selections = ResourceSelections(flight_ids=[best])
        else:
            best = add_resource(GroundingKind.HOTEL, "h1", [start], quote=Decimal(20), within=True,
                                facts={"name": "Pension Alma", "price_total": "€20"})
            add_resource(GroundingKind.HOTEL, "h2", [start], quote=Decimal(120), within=False,
                         facts={"name": "Hotel Regent", "price_total": "€120"})
            selections = ResourceSelections(hotel_ids=[best])
    elif outcome == "context":
        add_resource(GroundingKind.WEATHER, "w1", [start + timedelta(days=number) for number in range(duration)],
                     facts=weather_facts(language, wet=validation))
        answer, result = "trip_weather", DecisionState.ANSWERED
    elif outcome == "budget":
        add_resource(GroundingKind.HOTEL, "h1", [start], quote=None if validation else Decimal(10),
                     within=None if validation else False)
        result = DecisionState.UNAVAILABLE
    elif outcome == "failure":
        states[providers[0]] = ProviderState.UNAVAILABLE
        failure_reasons[providers[0]] = "forecast_horizon" if validation else "unsupported"
        result = DecisionState.UNAVAILABLE
    elif outcome == "structured":
        answer = "plan_changed" if validation else "plan_ready"
        for number in range(1, duration + 1):
            calendar_date = start + timedelta(days=number - 1)
            resource_id = add_resource(GroundingKind.PLACE, f"p{number}", [calendar_date], place_category="attraction")
            itinerary.append(PreparedItineraryDay(day=number, date=calendar_date, ordered_place_ids=[resource_id]))
        if validation:
            existing = list(itinerary)
            replacement = add_resource(GroundingKind.PLACE, "replacement", [start + timedelta(days=1)], place_category="attraction")
            itinerary[1] = PreparedItineraryDay(day=2, date=start + timedelta(days=1), ordered_place_ids=[replacement])

    grounded_context = None
    grounded_target = None
    if direct is None:
        # Routing answers name places in the traveller's saved destination.
        text = QUESTIONS[language][answer][1]
        if best.startswith("flight-"):
            text = text.replace("{best.name}", "{best.airline}")
        grounded_context = PreparedGroundedContext(
            schema_version="roamora_grounded_context_v2_1", request_id=request_id,
            snapshot_id="owned-snapshot-a", current_user_message=request.user_message,
            request_plan=plan, application_state=state, prior_user_messages=history,
            provider_states=states, failure_reasons=failure_reasons, available_resources=resources,
            facts={item.resource.resource_id: item.facts for item in evidence if item.facts},
            trip=TripCalendar(start_date=start, days=duration) if outcome == "structured" else None,
            existing_itinerary=existing, modified_days=[2] if existing else [],
        )
        grounded_target = PreparedGroundedDecision(
            schema_version="roamora_grounded_decision_v2_1", intent=intent, state=result,
            response_language=language, assistant_message=expand_fact_references(text, best),
            selections=selections, place_ids=selected_places, itinerary=itinerary,
        )
    return PreparedScenario(
        schema_version="roamora_v2_candidate_scenario_v2_1", dataset_version=PREPARED_DATASET_VERSION,
        scenario_id=scenario_id, scenario_family=family, generation_family=family,
        split=split, language=language, input_style=InputStyle.CLEAN, coverage_tags=[outcome],
        hard_negative=outcome in {"budget", "failure", "clarification"}, multi_turn=bool(history),
        history_language_mode=HistoryLanguageMode.SAME_LANGUAGE if history else HistoryLanguageMode.NONE,
        constraint_attributions=attributions, request_context=request, request_target=plan,
        grounded_context=grounded_context, grounded_target=grounded_target, evidence=evidence, outcome=outcome,
        provenance=Provenance(
            structured_truth_authorship=AuthorshipKind.DETERMINISTIC_GENERATED,
            language_authorship=AuthorshipKind.LLM_AUTHORED_DURING_DESIGN,
            authoring_agent="codex", authoring_version=PREPARED_DATASET_VERSION,
            generated_utc="2026-10-18T12:00:00Z", human_review_status=HumanReviewStatus.NOT_REVIEWED,
        ),
    )


def build_prepared_scenarios() -> list[PreparedScenario]:
    scenarios: list[PreparedScenario] = []
    for language in LANGUAGE_DRAFTS:
        for split in DatasetSplit:
            for outcome in OUTCOMES:
                # Sampled lengths keep multi-day plans from crowding out questions;
                # contract tests still cover every 1-14 day length.
                durations = ((2, 7, 14) if split == DatasetSplit.VALIDATION else (1, 3, 7, 14)) if outcome == "structured" else (2,)
                for duration in durations:
                    scenarios.append(make_prepared_scenario(outcome, language, split, duration=duration))
    return [*scenarios, *build_question_scenarios()]
