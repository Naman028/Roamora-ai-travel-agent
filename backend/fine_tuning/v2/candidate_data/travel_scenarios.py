"""Scenarios for the run-004 training questions and the separate final test.

Labels follow from the slots in a question, so wording can vary freely. Ranks
("cheapest", "best rated") are supplied by the backend; the model never sorts.
All provider values are synthetic fixtures.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from random import Random
import re
import unicodedata

from backend.fine_tuning.v2.candidate_contracts import (
    DecisionState, GroundedResource, GroundingKind, MissingEssentialField, PlaceSearch, PreferenceCode,
    PreparedApplicationState, PreparedConstraints, PreparedGroundedContext, PreparedGroundedDecision,
    PreparedItineraryDay, PreparedRequestContext, PreparedRequestPlan, RequestIntent,
    ResourceSelections, TripCalendar, TripEdit,
)
from backend.fine_tuning.v2.candidate_data.contracts import (
    PREPARED_DATASET_VERSION, AuthorshipKind, ConstraintAttribution, ConstraintSourceKind,
    DatasetSplit, HistoryLanguageMode, HumanReviewStatus, InputStyle, PreparedScenario, Provenance,
)
from backend.fine_tuning.v2.candidate_data.languages import (
    CITIES, CLEAR, DAY_FORMAT, LANGUAGE_ORDER, MONTHS, MORE_CITIES, RAIN, TOMORROW,
)
from backend.fine_tuning.v2.candidate_data.question_scenarios import EVALUATED_AT, TODAY, expand_fact_references
from backend.fine_tuning.v2.candidate_data.texts import TRAIN
from backend.fine_tuning.v2.candidate_evidence import RESOURCE_PROVIDER, ProviderEvidence
from backend.fine_tuning.v2.contracts import LanguageCode, ProviderName, ProviderState

W, F, H, E, P = (ProviderName.WEATHER, ProviderName.FLIGHTS, ProviderName.HOTELS,
                 ProviderName.EVENTS, ProviderName.PLACES)


@dataclass(frozen=True)
class Cell:
    providers: tuple[ProviderName, ...] = ()
    place: str = ""
    best: str = ""  # which backend rank or feature picks the winner
    answer: str = ""  # shared answer name, when it differs from the cell
    now: bool = False
    saved_trip: bool = False
    failed: tuple[tuple[ProviderName, ProviderState], ...] = ()
    missing_input: bool = False
    intent: RequestIntent = RequestIntent.RESOURCE_LOOKUP
    edit: str = ""
    style: InputStyle = InputStyle.CLEAN


GENERAL, OUT, CLARIFY, CHAT = (RequestIntent.GENERAL_TRAVEL_QUESTION, RequestIntent.OUT_OF_SCOPE,
                               RequestIntent.CLARIFY_REQUEST, RequestIntent.CONVERSATION)
MODIFY, PLAN, SELECT = RequestIntent.MODIFY_ITINERARY, RequestIntent.PLAN_ITINERARY, RequestIntent.SELECT_OPTION
CELLS: dict[str, Cell] = {
    "w_now": Cell((W,), now=True),
    "w_day": Cell((W,)),
    "w_trip": Cell((W,), saved_trip=True),
    "f_cheap": Cell((F,), best="price"),
    "f_list": Cell((F,)),
    "h_best": Cell((H,), best="suitability"),
    "h_cheap": Cell((H,), best="price"),
    "h_list": Cell((H,)),
    "h_budget": Cell((H,), best="budget", saved_trip=True),
    "e_find": Cell((E,)),
    "p_see": Cell((P,), place="attraction", answer="places"),
    "p_eat": Cell((P,), place="restaurant", answer="places"),
    "p_trip": Cell((P,), place="restaurant", answer="places", saved_trip=True),
    "c_we": Cell((W, E)),
    "c_he": Cell((H, P), place="restaurant"),
    "m_flight": Cell((F,), missing_input=True),
    "m_hotel": Cell((H,), missing_input=True),
    "m_events": Cell((E,), missing_input=True),
    "fix_city": Cell((W,), answer="w_now", now=True),
    "follow_h": Cell((H,), answer="h_list"),
    "x_weather": Cell((W,), now=True, failed=((W, ProviderState.TIMEOUT),)),
    "x_hotels": Cell((H,), failed=((H, ProviderState.EMPTY),)),
    "x_flights": Cell((F,), failed=((F, ProviderState.UNAVAILABLE),)),
    "x_partial": Cell((W, E), failed=((E, ProviderState.UNAVAILABLE),)),
    "plan": Cell((P,), place="attraction", saved_trip=True, intent=PLAN),
    "ed_replace": Cell((P,), place="attraction", saved_trip=True, intent=MODIFY, edit="replace"),
    "ed_add": Cell((P,), place="attraction", saved_trip=True, intent=MODIFY, edit="add"),
    "ed_remove": Cell(saved_trip=True, intent=MODIFY, edit="remove"),
    "ed_move": Cell(saved_trip=True, intent=MODIFY, edit="move"),
    "sel_name": Cell(best="named", saved_trip=True, intent=SELECT),
    "sel_cheap": Cell(best="price", answer="sel_name", saved_trip=True, intent=SELECT),
    "h_full": Cell((H,), best="budget", answer="h_budget"),
    "f_direct": Cell((F,), best="nonstop"),
    "h_quiet": Cell((H,), best="quiet"),
    "fol_w": Cell((W,), answer="w_now", now=True),
    "fol_e": Cell((E,), answer="e_find"),
    "fol_h": Cell((H,), best="price", answer="h_cheap"),
    "fol_f": Cell((F,), best="price", answer="f_cheap"),
    "fol_p": Cell((P,), place="restaurant", answer="places"),
    "x_noflight": Cell((F,), failed=((F, ProviderState.EMPTY),)),
    "x_places": Cell((P,), place="restaurant", failed=((P, ProviderState.TIMEOUT),)),
    "x_garbled": Cell((W,), answer="x_weather", now=True, failed=((W, ProviderState.MALFORMED),)),
    "ty_now": Cell((W,), answer="w_now", now=True, style=InputStyle.TYPOS),
    "sh_flight": Cell((F,), best="price", answer="f_cheap", style=InputStyle.SHORTHAND),
    "br_hotel": Cell((H,), best="price", answer="h_cheap", style=InputStyle.BROKEN_GRAMMAR),
    "asr_eat": Cell((P,), place="restaurant", answer="places", style=InputStyle.ASR_LIKE),
}
_PREFIX_INTENT = {"u_": GENERAL, "g_": GENERAL, "o_": OUT, "q_": CLARIFY, "t_": CHAT}


@dataclass(frozen=True)
class World:
    """Names used by one suite; the two suites share none of them."""

    origin: tuple[str, dict[LanguageCode, str]]
    cities: dict[str, dict[LanguageCode, str]]
    airlines: tuple[tuple[str, str], ...]
    hotels: tuple[str, ...]
    events: tuple[tuple[str, str], ...]
    sights: tuple[str, ...]
    tables: tuple[str, ...]


TRAIN_WORLD = World(
    ("Munich", CITIES["Munich"]),
    {**{name: CITIES[name] for name in ("Rome", "Lisbon", "Vienna", "Tokyo", "Prague")}, **MORE_CITIES},
    (("Aurel Air", "AU"), ("Nordwind Jet", "NJ"), ("Solvia", "SV"), ("Kestrel Lines", "KL"), ("Blue Heron", "BH")),
    ("Casa Marea", "Pension Alma", "Hotel Regent", "The Copper Lamp", "Villa Serein", "Garden Inn Mira"),
    (("Lantern Nights", "Riverside Hall"), ("Jazz at Dusk", "Old Depot"), ("Street Opera", "Market Square"),
     ("Winter Lights", "Harbour Stage")),
    ("Moss Garden", "Clock Tower", "Glass Museum", "River Walk", "Old Castle", "Hill Chapel", "City Gallery",
     "Botanic House", "Stone Bridge", "Sea Fort", "Craft Market", "Star Dome"),
    ("Corte Verde", "Old Mill House", "Garden Table", "Blue Spoon", "Nonna Lia", "Ember Grill"),
)
# Asked again with other cities, names, days and winners: the skill is reading the
# supplied data, which one example per wording does not teach.
REPEATED = ("f_cheap", "h_best", "h_cheap", "h_budget", "plan", "ed_replace", "ed_add", "ed_remove", "ed_move",
            "sel_name", "sel_cheap", "h_full", "f_direct", "h_quiet",
            "fix_city", "follow_h", "fol_w", "fol_e", "fol_h", "fol_f", "fol_p")


@dataclass
class _Builder:
    language: LanguageCode
    request_id: str
    destination: str
    evidence: list[ProviderEvidence]

    def supply(self, kind: GroundingKind, name: str, facts: dict[str, str], dates: list[date],
               category: str = "", quote: int | None = None, **features: object) -> str:
        resource_id = f"{kind.value}-{name}"
        self.evidence.append(ProviderEvidence.model_validate({
            "resource": GroundedResource.model_validate(
                {"resource_id": resource_id, "kind": kind, "label": name, **features}),
            "provider": RESOURCE_PROVIDER[kind], "provider_record_id": f"synthetic-{resource_id}",
            "request_id": self.request_id, "snapshot_id": "travel-snapshot", "destination": self.destination,
            "retrieved_at": EVALUATED_AT - timedelta(minutes=1), "expires_at": EVALUATED_AT + timedelta(minutes=5),
            "eligible_dates": dates, "place_category": category or None,
            "quote_amount": None if quote is None else Decimal(quote),
            "quote_currency": None if quote is None else "EUR", "facts": facts,
        }))
        return resource_id


def _casual(text: str, language: LanguageCode) -> str:
    """How people type on a phone: no capitals, accents or closing punctuation."""
    text = text.rstrip(".!?？。।").lstrip("¿¡").strip()
    if language in ("hi", "th"):
        return text
    plain = unicodedata.normalize("NFKD", text.replace("ß", "ss"))
    return "".join(char for char in plain if not unicodedata.combining(char)).lower()


def make_travel_scenario(
    cell: str, language: LanguageCode, question: str, extra: tuple[str, ...], *, number: int, index: int,
    world: World, suite: str, split: DatasetSplit,
) -> PreparedScenario:
    spec = CELLS.get(cell) or Cell(intent=_PREFIX_INTENT[cell[:2]])
    answers = TRAIN[language][1]
    rng = Random(f"{suite}:{language}:{cell}:{number}")
    names = list(world.cities)
    city = names[(index + LANGUAGE_ORDER.index(language) * 2) % len(names)]
    other = names[(names.index(city) + 1) % len(names)]
    local, origin = world.cities[city][language], world.origin[1][language]
    month, first = rng.choice((11, 12)), rng.randint(3, 18)
    start = date(2026, month, first)
    end = start + timedelta(days=rng.randint(1, 5))
    casual = index % 6 == 5 and spec.style == InputStyle.CLEAN
    winner = rng.randint(1, 2)
    hotels = rng.sample(world.hotels, 2)
    limit = rng.randrange(200, 600, 50)
    people = rng.randint(2, 6)

    def written(day: date) -> str:
        return day.isoformat() if index % 5 == 4 else DAY_FORMAT[language].format(day.day, MONTHS[day.month][language])

    # A saved trip with two activities on most days, for edits and plans.
    days = rng.randint(3, 4) if spec.edit else rng.randint(2, 6)
    source = rng.randint(1, days)
    goal = rng.choice([day for day in range(1, days + 1) if day != source])
    sights = rng.sample(world.sights, 12)
    schedule: dict[int, list[str]] = {}
    if spec.edit:
        for day in range(1, days + 1):
            single = spec.edit == "add" and day == source or spec.edit == "move" and day == goal
            schedule[day] = [f"p{day}a"] if single else [f"p{day}a", f"p{day}b"]
    place_names = dict(zip([name for row in schedule.values() for name in row], sights))
    victim = rng.choice(schedule[source]) if schedule else ""
    slots = {"<city>": local, "<city2>": world.cities[other][language], "<origin>": origin,
             "<date>": written(start), "<out>": written(end), "<tomorrow>": TOMORROW[language],
             "<hotel>": hotels[winner - 1], "<people>": str(people), "<budget>": f"€{limit}",
             "<day>": str(source), "<day2>": str(goal), "<place>": place_names.get(victim, "")}

    def fill(text: str) -> str:
        if language == "fr" and local[0] in "AEIOU":
            text = text.replace("de <city>", "d'<city>")
        for slot, value in slots.items():
            text = text.replace(slot, value)
        text = text.replace("[", "").replace("]", "")
        return text if spec.style != InputStyle.CLEAN else text[:1].upper() + text[1:]

    def typed(text: str) -> str:
        return _casual(text, language) if casual else text

    *earlier, current_question = [part.strip() for part in question.split(">>")]
    message, history = typed(fill(current_question)), [typed(fill(part)) for part in earlier]
    found: dict[str, object] = {}
    sources: dict[str, ConstraintAttribution] = {}

    def extract(field: str, value: object, slot: str) -> None:
        in_message = slot in current_question
        if slot == "<tomorrow>":
            kind = ConstraintSourceKind.REFERENCE_DATETIME
        else:
            kind = ConstraintSourceKind.CURRENT_USER_MESSAGE if in_message else ConstraintSourceKind.PRIOR_USER_MESSAGE
        found[field] = value
        sources[field] = ConstraintAttribution(
            source=kind, evidence=typed(slots[slot]),
            source_index=0 if kind == ConstraintSourceKind.PRIOR_USER_MESSAGE else None)

    if spec.providers and "<city>" in question:
        extract("destination", city, "<city>")
    if "<origin>" in question:
        extract("origin", world.origin[0], "<origin>")
    first_day, last_day = TODAY, TODAY
    if "<tomorrow>" in question:
        first_day = last_day = TODAY + timedelta(days=1)
        for field in ("departure_date", "return_date"):
            extract(field, first_day, "<tomorrow>")
    elif "<out>" in question:
        first_day, last_day = start, end
        extract("check_in", start, "<date>")
        extract("check_out", end, "<out>")
    elif "<date>" in question:
        first_day = last_day = start
        extract("departure_date", start, "<date>")
        if F not in spec.providers:
            extract("return_date", start, "<date>")
    if "<people>" in question:
        extract("travellers", people, "<people>")
        extract("budget_amount", limit, "<budget>")
        extract("budget_currency", "EUR", "<budget>")
    stated = re.search(r"\[(.+?)\]", current_question)
    if stated:
        found["preferences"] = [PreferenceCode(spec.best)]
        sources[f"preferences.{spec.best}"] = ConstraintAttribution(
            source=ConstraintSourceKind.CURRENT_USER_MESSAGE, evidence=typed(stated[1]))
    state: PreparedApplicationState | None = None
    if spec.saved_trip:
        first_day, last_day = start, start + timedelta(days=days - 1)
        state = PreparedApplicationState(
            destination=city, departure_date=first_day, return_date=last_day, check_in=first_day,
            check_out=first_day + timedelta(days=days),
            budget_amount=limit if spec.best == "budget" else None,
            budget_currency="EUR" if spec.best == "budget" else None)

    direct = extra[-1] if extra and spec.intent in _PREFIX_INTENT.values() else None
    missing: list[MissingEssentialField] = []
    if spec.intent == CLARIFY:
        missing = [MissingEssentialField(extra[0])]
        if len(extra) == 1:  # the final test scores the field, not the wording
            direct = next(row[2][1] for row in TRAIN[language][0] if row[0] == cell)
    elif spec.intent in _PREFIX_INTENT.values() and direct is None:
        direct = next(row[2][0] for row in TRAIN[language][0] if row[0][:2] == cell[:2])
    plan = PreparedRequestPlan(
        schema_version="roamora_request_plan_v2_1", intent=spec.intent, requested_resources=list(spec.providers),
        response_language=language, extracted_constraints=PreparedConstraints.model_validate(found),
        place_search=PlaceSearch.model_validate({"category": spec.place}) if spec.place else None,
        weather_scope=("current" if spec.now else "trip") if W in spec.providers else None,
        missing_essential_fields=missing, assistant_message=direct,
        edit=TripEdit.model_validate({
            "operation": spec.edit, "days": [source, goal] if spec.edit == "move" else [source],
        }) if spec.edit else None,
    )
    tag = cell.replace("_", "-")
    request_id = f"{suite}-{language}-{tag}-{number}"
    request = PreparedRequestContext(
        schema_version="roamora_request_planning_context_v2_1", request_id=request_id, user_message=message,
        prior_user_messages=history, application_state=state,
        reference_datetime=datetime(2026, 10, 18, 9, tzinfo=UTC), timezone="Europe/London")

    build = _Builder(language, request_id, city, [])
    context: PreparedGroundedContext | None = None
    target: PreparedGroundedDecision | None = None
    if direct is None and not spec.missing_input:
        failed = dict(spec.failed)
        span = [first_day + timedelta(days=offset) for offset in range((last_day - first_day).days + 1)]
        answer_name = spec.answer or cell
        best = ""
        chosen: dict[str, list[str]] = {"flight_ids": [], "hotel_ids": [], "event_ids": []}
        place_ids: list[str] = []
        itinerary: list[PreparedItineraryDay] = []
        existing: list[PreparedItineraryDay] = []
        old = new = ""
        # A choice is made from hotels already on screen; nothing new is fetched.
        for provider in (H,) if spec.intent == SELECT else spec.providers:
            if provider in failed or spec.intent not in (RequestIntent.RESOURCE_LOOKUP, SELECT):
                continue
            if provider == W:
                wet = rng.random() < 0.5
                if cell in ("w_day", "w_trip"):
                    answer_name = f"{cell}_{'wet' if wet else 'dry'}"
                build.supply(GroundingKind.WEATHER, "w1", {
                    "temperature": f"{rng.randint(4, 13) if wet else rng.randint(17, 29)} °C",
                    "condition": (RAIN if wet else CLEAR)[language],
                    "humidity": f"{rng.randint(70, 95) if wet else rng.randint(30, 60)}%"}, span[:14])
            elif provider == E:
                name, venue = rng.choice(world.events)
                chosen["event_ids"].append(build.supply(GroundingKind.EVENT, "e1", {
                    "name": name, "venue": venue, "time": f"{rng.randint(18, 21)}:{rng.choice(('00', '15', '30'))}"},
                    span))
            elif provider == P:
                pool = world.tables if spec.place == "restaurant" else world.sights
                picks = rng.sample(pool, 1 if H in spec.providers else 2)
                place_ids = [build.supply(GroundingKind.PLACE, f"p{position}", {
                    "name": name, "rating": f"{rng.randint(38, 49) / 10}"}, span[:14], spec.place)
                    for position, name in enumerate(picks, 1)]
            else:
                low = rng.randint(45, 110)
                prices = [low, low + rng.randint(20, 90)]
                # For "best rated", price must not hint at the answer.
                if spec.best not in ("price", "budget", ""):
                    rng.shuffle(prices)
                elif winner == 2:
                    prices.reverse()
                kind = GroundingKind.FLIGHT if provider == F else GroundingKind.HOTEL
                options = rng.sample(world.airlines, 2) if provider == F else hotels[:1 if P in spec.providers else 2]
                for position, option in enumerate(options, 1):
                    won, price = position == winner, prices[position - 1]
                    features: dict[str, object] = {}
                    if spec.best in ("price", "suitability"):
                        features[f"{spec.best}_rank"] = 1 if won else 2
                    if spec.best == "nonstop":
                        features["stops"] = 0 if won else 1
                    if spec.best in ("nonstop", "quiet") and won:
                        features["preference_matches"] = [PreferenceCode(spec.best)]
                    quote = None
                    if provider == F:
                        facts = {"airline": option[0], "flight_number": f"{option[1]} {rng.randint(100, 999)}",
                                 "price": f"€{price}"}
                    else:
                        rating = rng.randint(86, 97) if won == (spec.best == "suitability") else rng.randint(68, 84)
                        facts = {"name": str(option), "price_per_night": f"€{price}", "rating": f"{rating / 10}"}
                        if spec.best == "budget":
                            quote = limit - rng.randint(5, 80) if won else limit + rng.randint(20, 200)
                            features["within_budget"] = won
                            facts = {"name": str(option), "price_total": f"€{quote}"}
                    resource_id = build.supply(kind, f"{kind.value[0]}{position}", facts, [first_day], quote=quote, **features)
                    if spec.best and won or P in spec.providers:
                        best = resource_id
                        chosen[f"{kind.value}_ids"] = [resource_id]
        if spec.intent == PLAN:
            for offset, name in enumerate(sights[:days]):
                resource_id = build.supply(GroundingKind.PLACE, f"p{offset + 1}", {"name": name}, [span[offset]], spec.place)
                itinerary.append(PreparedItineraryDay(day=offset + 1, date=span[offset], ordered_place_ids=[resource_id]))
        elif spec.edit:
            ids = {key: build.supply(GroundingKind.PLACE, key, {"name": name}, span, "attraction")
                   for key, name in place_names.items()}
            before = {day: [ids[key] for key in row] for day, row in schedule.items()}
            after = {day: list(row) for day, row in before.items()}
            if spec.edit in ("replace", "add"):
                fresh = sights[len(place_names):len(place_names) + 2]
                offers = [build.supply(GroundingKind.PLACE, f"n{position}", {"name": name}, span, "attraction",
                                       suitability_rank=1 if position == winner else 2)
                          for position, name in enumerate(fresh, 1)]
                new = offers[winner - 1]
            if spec.edit != "add":
                old = ids[victim]
            if spec.edit == "replace":
                after[source][after[source].index(old)] = new
            elif spec.edit == "add":
                after[source].append(new)
            else:
                after[source].remove(old)
                if spec.edit == "move":
                    after[goal].append(old)
            existing, itinerary = ([PreparedItineraryDay(day=day, date=span[day - 1], ordered_place_ids=row)
                                    for day, row in version.items()] for version in (before, after))
        states = {provider: failed.get(provider, ProviderState.SUCCESS) if provider in spec.providers
                  else ProviderState.NOT_REQUESTED for provider in ProviderName}
        if spec.providers and all(provider in failed for provider in spec.providers):
            result = DecisionState.UNAVAILABLE
        elif failed:
            result = DecisionState.PARTIAL
        else:
            result = (DecisionState.READY if itinerary or place_ids or any(chosen.values())
                      else DecisionState.ANSWERED)
        context = PreparedGroundedContext(
            schema_version="roamora_grounded_context_v2_1", request_id=request_id, snapshot_id="travel-snapshot",
            current_user_message=message, request_plan=plan, prior_user_messages=history, application_state=state,
            provider_states=states, failure_reasons={key: value.value for key, value in failed.items()},
            available_resources=[item.resource for item in build.evidence],
            facts={item.resource.resource_id: item.facts for item in build.evidence},
            trip=TripCalendar(start_date=first_day, days=days) if itinerary else None, existing_itinerary=existing,
            modified_days=sorted(plan.edit.days) if plan.edit else [])
        text = answers[answer_name].replace("{old.", "{" + old + ".").replace("{new.", "{" + new + ".")
        target = PreparedGroundedDecision(
            schema_version="roamora_grounded_decision_v2_1", intent=spec.intent, state=result,
            response_language=language, assistant_message=expand_fact_references(fill(text), best),
            selections=ResourceSelections.model_validate(chosen), place_ids=place_ids, itinerary=itinerary)
    family = f"{suite}_{cell}"
    return PreparedScenario(
        schema_version="roamora_v2_candidate_scenario_v2_1", dataset_version=PREPARED_DATASET_VERSION,
        scenario_id=f"c3-{suite}-{language}-{tag}-{number}", scenario_family=family, generation_family=family,
        split=split, language=language, input_style=InputStyle.CASUAL if casual else spec.style,
        coverage_tags=["travel", cell],
        hard_negative=bool(spec.failed or spec.missing_input or spec.intent in (OUT, CLARIFY)),
        multi_turn=bool(history),
        history_language_mode=HistoryLanguageMode.SAME_LANGUAGE if history else HistoryLanguageMode.NONE,
        constraint_attributions=sources, request_context=request, request_target=plan,
        grounded_context=context, grounded_target=target, evidence=build.evidence, outcome="question",
        provenance=Provenance(
            structured_truth_authorship=AuthorshipKind.DETERMINISTIC_GENERATED,
            language_authorship=AuthorshipKind.LLM_AUTHORED_DURING_DESIGN,
            authoring_agent="llm", authoring_version=PREPARED_DATASET_VERSION,
            generated_utc="2026-12-28T18:00:00Z", human_review_status=HumanReviewStatus.NOT_REVIEWED))


def build_suite(rows: dict[LanguageCode, list[tuple[str, str, tuple[str, ...]]]], *, world: World, suite: str,
                split: DatasetSplit, cells: tuple[str, ...] = (), shift: int = 0) -> list[PreparedScenario]:
    scenarios = []
    for language in LANGUAGE_ORDER:
        counts: dict[str, int] = {}
        for index, (cell, question, extra) in enumerate(rows[language]):
            if cells and cell not in cells:
                continue
            counts[cell] = counts.get(cell, 0) + 1
            scenarios.append(make_travel_scenario(cell, language, question, extra, number=counts[cell],
                                                  index=index + shift, world=world, suite=suite, split=split))
    return scenarios


def build_travel_scenarios() -> list[PreparedScenario]:
    rows = {language: TRAIN[language][0] for language in LANGUAGE_ORDER}
    return [*build_suite(rows, world=TRAIN_WORLD, suite="run4", split=DatasetSplit.TRAIN),
            *build_suite(rows, world=TRAIN_WORLD, suite="run4b", split=DatasetSplit.TRAIN, cells=REPEATED, shift=7)]
