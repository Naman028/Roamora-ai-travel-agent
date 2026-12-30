"""Backend checks between the V2 model and the user.

The model says what the user wants; this module decides what is true. It carries
out trip edits, remembers the conversation, and answers affordability from
verified data. Private like the rest of V2: serving does not load it yet.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import Field, ValidationError

from backend.fine_tuning.v2.answer_language import ANSWER, CLOTHES
from backend.fine_tuning.v2.candidate_contracts import (
    DecisionState, GroundedResource, GroundingKind, PlaceSearch, PreparedApplicationState, PreparedGroundedContext, PreparedGroundedDecision, PreparedItineraryDay, PreparedRequestContext,
    PreparedRequestPlan, RequestIntent, ResourceSelections, TripCalendar, TripEdit, cited_facts,
    prepared_required_fields, validate_request_plan_policy,
)
from backend.fine_tuning.v2.candidate_evidence import (
    RESOURCE_PROVIDER, ProviderEvidence, validate_prepared_decision,
)
from backend.fine_tuning.v2.contracts import LanguageCode, ProviderName, ProviderState, StrictModel
from backend.app.features.chat.wording import only_a_length
from backend.fine_tuning.v2.safeguard_language import (
    ADVICE_TOPICS, AFFORDABILITY, BEST_RATED, CHEAPEST, COMMON_WORDS, COMPARISON, EUROS, FACT_TOPIC, FROM_TODAY, KIND_WORDS, NIGHTLY, PAYMENT_METHOD, TEXT, TOMORROW,
)

Finish = Literal["complete", "timeout", "unsupported_request", "dead_end", "incomplete"]
_TRIP_DATES, _STAY_DATES = ("departure_date", "return_date"), ("check_in", "check_out")
_LOOKUPS = {RequestIntent.RESOURCE_LOOKUP, RequestIntent.PLAN_ITINERARY}


class ConversationState(StrictModel):
    """What the backend knows about this conversation. Never written by the model."""

    travel: PreparedApplicationState = Field(default_factory=PreparedApplicationState)
    shown: list[GroundedResource] = Field(default_factory=list, max_length=28)
    selected: ResourceSelections = Field(default_factory=ResourceSelections)
    trip: TripCalendar | None = None
    itinerary: list[PreparedItineraryDay] = Field(default_factory=list, max_length=14)
    language: LanguageCode | None = None


class RequestOutcome(StrictModel):
    """``dispatch`` calls providers, ``reply`` and ``clarify`` answer now, ``fallback`` failed."""

    status: Literal["dispatch", "reply", "clarify", "fallback"]
    plan: PreparedRequestPlan | None = None
    travel: PreparedApplicationState
    missing_fields: list[str] = Field(default_factory=list)
    option_id: str | None = None
    message: str | None = None
    language: LanguageCode = "en"
    actions: list[str] = Field(default_factory=list)


class DecisionOutcome(StrictModel):
    """``completed`` is only ever set after the result has been checked."""

    status: Literal["completed", "clarify", "unavailable", "fallback"]
    decision: PreparedGroundedDecision
    actions: list[str] = Field(default_factory=list)


def merge_travel(known: PreparedApplicationState | None, said: Any) -> PreparedApplicationState:
    """Newer statements win; older values they contradict are dropped, not mixed."""
    old = (known or PreparedApplicationState()).model_dump()
    new = {key: value for key, value in said.model_dump().items() if value not in (None, [])}
    moved = any(old[field] and new.get(field, old[field]) != old[field] for field in ("destination", *_TRIP_DATES))
    if moved and not set(_STAY_DATES) & set(new):
        old.update(dict.fromkeys(_STAY_DATES))
    for start, end in (_TRIP_DATES, _STAY_DATES):
        first, last = new.get(start, old[start]), new.get(end, old[end])
        if first and last and (last < first or (start == "check_in" and last == first)):
            old.update({start: None, end: None})
    return PreparedApplicationState.model_validate({**old, **new})


def align_dates(travel: PreparedApplicationState, providers: list[ProviderName]) -> PreparedApplicationState:
    """A stay uses the trip dates, and trip lookups use the stay dates, when only one was given."""
    values = travel.model_dump()

    def copy(source: tuple[str, str], target: tuple[str, str]) -> None:
        if all(values[field] for field in source) and not any(values[field] for field in target):
            values.update(zip(target, (values[field] for field in source)))

    if ProviderName.HOTELS in providers and values["departure_date"] != values["return_date"]:
        copy(_TRIP_DATES, _STAY_DATES)
    if {ProviderName.WEATHER, ProviderName.EVENTS} & set(providers):
        copy(_STAY_DATES, _TRIP_DATES)
        if values["departure_date"] and not values["return_date"]:
            values["return_date"] = values["departure_date"]  # one date means that day
    return PreparedApplicationState.model_validate(values)


def remember(state: ConversationState, travel: PreparedApplicationState,
             context: PreparedGroundedContext | None = None,
             decision: PreparedGroundedDecision | None = None) -> ConversationState:
    """State after a turn. Options for another city are no longer "that hotel"."""
    changed = state.travel.destination and travel.destination != state.travel.destination
    update: dict[str, Any] = {"travel": travel}
    if changed:
        update |= {"shown": [], "selected": ResourceSelections()}
    if context is not None and decision is not None:
        update["shown"] = [item for item in context.available_resources if item.usable]
        if context.request_plan.intent == RequestIntent.SELECT_OPTION and decision.state == DecisionState.READY:
            update["selected"] = decision.selections
        if decision.itinerary and decision.state == DecisionState.READY:
            update |= {"trip": context.trip, "itinerary": decision.itinerary}
    return state.model_copy(update=update)


def resolve_option(state: ConversationState, kind: GroundingKind) -> str | None:
    """ID behind "that hotel", or ``None`` when it is not certain which one is meant."""
    chosen = getattr(state.selected, f"{kind.value}_ids", [])
    options = chosen or [item.resource_id for item in state.shown if item.kind == kind]
    return options[0] if len(options) == 1 else None


def asks_affordability(message: str) -> bool:
    # shortcut: fixed phrases per language; let the model label this once a new dataset has the field.
    text = message.casefold()
    return bool(AFFORDABILITY.search(text)) and not PAYMENT_METHOD.search(text)


def advice_topic(message: str) -> str | None:
    text = message.casefold()
    return next((name for name, words in ADVICE_TOPICS.items() if words.search(text)), None)


def needs_source(message: str, plan: PreparedRequestPlan) -> bool:
    """Whether a reply written before any lookup would state facts from the model's memory."""
    if plan.intent == RequestIntent.CLARIFY_REQUEST:
        return False
    text = message.casefold()
    if FACT_TOPIC.search(text):
        return True
    return plan.intent == RequestIntent.GENERAL_TRAVEL_QUESTION and advice_topic(message) is None


def script_language(message: str) -> LanguageCode | None:
    """Hindi and Thai are certain from their letters; the other six share one alphabet."""
    scripts: tuple[tuple[LanguageCode, str, str], ...] = (("hi", "\u0900", "\u097f"), ("th", "\u0e00", "\u0e7f"))
    letters = [char for char in message if char.isalpha()]
    return next((language for language, first, last in scripts
                 if sum(first <= char <= last for char in letters) * 2 > len(letters)), None)


def written_language(message: str, lead: int = 2) -> LanguageCode | None:
    """Language of a text by its script or common words; ``None`` unless one language leads by ``lead`` words."""
    if script := script_language(message):
        return script
    (best, language), (second, _), *_ = _word_scores(message)
    return language if best >= second + lead else None


def _word_scores(message: str) -> list[tuple[int, LanguageCode]]:
    words = re.findall(r"[^\W\d_]+", message.casefold())
    return sorted(((sum(word in common for word in words), language) for language, common in COMMON_WORDS.items()), reverse=True)


def reply_language(message: str, label: LanguageCode, before: LanguageCode | None) -> LanguageCode:
    """The text decides if it is clear, then the model's label if the text allows it, then the conversation.

    In a whole sentence the label counts more than the conversation: people change the language with a new request.
    """
    if certain := written_language(message):
        return certain
    scores = _word_scores(message)
    possible = {language for score, language in scores if score == scores[0][0] > 0}
    spoken = {language for score, language in scores if score}
    sentence = len(re.findall(r"[^\W\d_]+", message)) >= 5 and label in spoken
    return label if before is None or label in possible or sentence else before


def asked_rank(message: str) -> Literal["price_rank", "suitability_rank"] | None:
    """Which backend ranking answers "cheapest" or "best rated"."""
    text = message.casefold()
    cheap, best = bool(CHEAPEST.search(text) and not COMPARISON.search(text)), bool(BEST_RATED.search(text))
    return None if cheap == best else "price_rank" if cheap else "suitability_rank"


def _stated_facts(plan: PreparedRequestPlan, context: PreparedRequestContext, known: PreparedApplicationState) -> tuple[PreparedRequestPlan, list[str]]:
    """Fill in "tomorrow" and a plain euro budget when the model left them out; drop what it made up from "4 days"."""
    text, said = context.user_message.casefold(), plan.extracted_constraints
    update: dict[str, Any] = {}
    actions = []
    said_dates, known_dates = ({getattr(source, field) for field in (*_TRIP_DATES, *_STAY_DATES)} - {None} for source in (said, known))
    tomorrow = context.reference_datetime.date() + timedelta(days=1) if context.reference_datetime else None
    if (tomorrow and TOMORROW.search(text)
            and said_dates <= known_dates | {tomorrow}  # no other day named, or the model only repeated older trip dates
            and {ProviderName.WEATHER, ProviderName.EVENTS} & set(plan.requested_resources)):
        update = dict.fromkeys(_TRIP_DATES, tomorrow)
        actions.append("tomorrow_from_message")
    elif context.reference_datetime and (today := context.reference_datetime.date()) in said_dates - known_dates and not (
            FROM_TODAY.search(text) or re.search(rf"(?<!\d)0?{today.day}(?!\d)", text)):
        update = dict.fromkeys((*_TRIP_DATES, *_STAY_DATES))
        actions.append("invented_dates_dropped")
    if said.travellers and only_a_length(text, said.travellers):
        update["travellers"] = None
        actions.append("days_are_no_travellers")
    if said.budget_amount == 0:
        update |= {"budget_amount": None, "budget_currency": None}
        actions.append("empty_budget_dropped")
    amount = EUROS.search(text)
    if amount and said.budget_amount is None and (
            asks_affordability(text) or ProviderName.HOTELS in plan.requested_resources):
        whole = int(re.sub(r"[.,](?=\d{3}(?!\d))", "", amount[1] or amount[2]).replace(",", ".").split(".")[0])
        if NIGHTLY.search(text) and said.check_in and said.check_out:
            whole *= max((said.check_out - said.check_in).days, 1)  # the budget is kept for the whole stay
        update |= {"budget_amount": min(whole, 10_000_000), "budget_currency": "EUR"}
        actions.append("budget_from_message")
    if not update:
        return plan, []
    scope = "trip" if plan.weather_scope and "departure_date" in update else plan.weather_scope
    return plan.model_copy(update={
        "extracted_constraints": said.model_copy(update=update), "weather_scope": scope}), actions


def _named_kinds(message: str) -> list[GroundingKind]:
    text = message.casefold()
    return [kind for kind, words in KIND_WORDS.items() if words.search(text)]


def fallback_message(finish: Finish, language: LanguageCode) -> str:
    key = {"unsupported_request": "unsupported", "timeout": "timeout"}.get(finish, "failed")
    return TEXT[key][language]


def safe_request(raw: str | None, context: PreparedRequestContext, state: ConversationState,
                 *, language: LanguageCode, finish: Finish = "complete",
                 supported: frozenset[ProviderName] = frozenset(ProviderName)) -> RequestOutcome:
    """Turn a model request plan into something the backend may act on.

    Nothing is asked for a provider outside ``supported``; it could not be called anyway.
    """
    known = merge_travel(state.travel, context.application_state or PreparedApplicationState())
    language = reply_language(context.user_message, language, state.language)

    def stop(status: Literal["fallback", "clarify", "reply"], message: str, *actions: str) -> RequestOutcome:
        return RequestOutcome(status=status, travel=known, message=message, language=language, actions=list(actions))

    advice = advice_topic(context.user_message)
    if advice and (raw is None or finish != "complete"):  # the question is clear even if the model's plan is not
        return stop("reply", TEXT[advice][language], f"stopped:{finish}", "fixed_advice")
    if raw is None or finish != "complete":
        return stop("fallback", fallback_message(finish, language), f"stopped:{finish}")
    try:
        plan = PreparedRequestPlan.model_validate_json(raw)
        validate_request_plan_policy(plan, context)
    except ValueError:
        return stop("fallback", fallback_message("incomplete", language), "rejected_invalid_output")

    actions: list[str] = []
    language = reply_language(context.user_message, plan.response_language, state.language)
    if plan.response_language != language:
        plan = plan.model_copy(update={"response_language": language})
        actions.append("language_from_text")
    if str(plan.extracted_constraints.destination).casefold() in {"unknown", "there"}:
        plan = plan.model_copy(update={
            "extracted_constraints": plan.extracted_constraints.model_copy(update={"destination": None})})
        actions.append("placeholder_destination_dropped")
    kinds = _named_kinds(context.user_message)
    if asks_affordability(context.user_message) and len(kinds) == 1 and plan.assistant_message is not None:
        plan = _lookup(plan, kinds[0])
        actions.append("price_lookup_required")
    elif plan.missing_essential_fields and kinds == [GroundingKind.HOTEL] and {
            field.value for field in plan.missing_essential_fields} <= {"budget_ceiling_or_priority", "travellers"}:
        plan = _lookup(plan, kinds[0])  # prices can be shown before a budget is set
        actions.append("budget_not_required")
    elif (plan.intent == RequestIntent.GENERAL_TRAVEL_QUESTION and CLOTHES.search(context.user_message.casefold())
          and (plan.extracted_constraints.destination or known.destination)):
        plan = _lookup(plan, GroundingKind.WEATHER,
                       weather_scope="trip" if plan.extracted_constraints.departure_date or known.departure_date else "current")
        actions.append("weather_needed_for_clothes")
    plan, stated = _stated_facts(plan, context, known)
    actions += stated
    travel = align_dates(merge_travel(known, plan.extracted_constraints), plan.requested_resources)
    if plan.assistant_message is not None:
        status: Literal["reply", "clarify"] = (
            "clarify" if plan.intent == RequestIntent.CLARIFY_REQUEST else "reply")
        message = plan.assistant_message
        if advice and plan.intent == RequestIntent.GENERAL_TRAVEL_QUESTION and not FACT_TOPIC.search(context.user_message.casefold()):
            message = TEXT[advice][language]  # the model's own sentences are often wrong outside English
            actions.append("fixed_advice")
        elif needs_source(context.user_message, plan):
            # The model often mislabels Portuguese; its own words and the question show the language better.
            spoken = written_language(f"{context.user_message} {plan.assistant_message}") or language
            message = TEXT["no_source"][spoken]
            actions.append("unverified_answer_withheld")
        elif [field.value for field in plan.missing_essential_fields][:1] in (["check_in"], ["check_out"]):
            message = ANSWER["hotel_dates"][language]
        return RequestOutcome(status=status, plan=plan, travel=travel, message=message, language=language,
                              missing_fields=[field.value for field in plan.missing_essential_fields], actions=actions)
    if plan.extracted_constraints.destination is None and travel.destination is not None:
        actions.append("destination_from_conversation")
    callable_plan = plan.model_copy(update={
        "requested_resources": [name for name in plan.requested_resources if name in supported]})
    missing = prepared_required_fields(callable_plan, context.model_copy(update={"application_state": travel}))
    if plan.intent == RequestIntent.MODIFY_ITINERARY and (plan.edit is None or not plan.edit.days):
        return RequestOutcome(status="clarify", plan=plan, travel=travel, language=language, actions=[*actions, "edit_not_specified"],
                              message=TEXT["edit_unclear"][language])
    if missing:
        return RequestOutcome(status="clarify", plan=plan, travel=travel, language=language, actions=[*actions, "missing_prerequisites"],
                              missing_fields=[field.value for field in missing],
                              message=ANSWER["hotel_dates"][language] if missing[0].value in ("check_in", "check_out")
                              else TEXT[_question(missing[0].value)][language])
    option_id = resolve_option(state, kinds[0]) if len(kinds) == 1 else None
    if (plan.intent == RequestIntent.SELECT_OPTION and state.shown and len(kinds) == 1
            and not any(item.kind == kinds[0] for item in state.shown)):
        return RequestOutcome(status="clarify", plan=plan, travel=travel, language=language, actions=[*actions, "option_not_shown"],
                              message=TEXT["ask_option"][language])
    return RequestOutcome(status="dispatch", plan=plan, travel=travel, language=language, option_id=option_id, actions=actions)


def _question(field: str) -> str:
    return f"ask_{field}" if field in ("destination", "origin") else "ask_dates"


def _lookup(plan: PreparedRequestPlan, kind: GroundingKind, **fields: Any) -> PreparedRequestPlan:
    return PreparedRequestPlan(
        schema_version=plan.schema_version, intent=RequestIntent.RESOURCE_LOOKUP,
        requested_resources=[RESOURCE_PROVIDER[kind]], response_language=plan.response_language,
        extracted_constraints=plan.extracted_constraints, **fields)


def _activities(day: PreparedItineraryDay) -> list[str]:
    return [*day.ordered_place_ids, *day.event_ids]


def _edit_target(edit: TripEdit, day: PreparedItineraryDay, context: PreparedGroundedContext,
                 proposed: PreparedGroundedDecision | None) -> str | None:
    """The saved activity the user means: named, the only one, or the one the model removed."""
    current = _activities(day)
    message = context.current_user_message.casefold()
    named = [item for item in current
             if (name := context.facts.get(item, {}).get("name")) and name.casefold() in message]
    if len(named) == 1:
        return named[0]
    if len(current) == 1:
        return current[0]
    after = next((item for item in proposed.itinerary if item.day == day.day), None) if proposed else None
    removed = [item for item in current if after and item not in _activities(after)]
    return removed[0] if not named and len(removed) == 1 else None


def _new_place(day: PreparedItineraryDay, context: PreparedGroundedContext, evidence: dict[str, ProviderEvidence],
               search: PlaceSearch | None, proposed: PreparedGroundedDecision | None) -> str | None:
    used = {item for saved in context.existing_itinerary for item in _activities(saved)}
    options = [item for item in context.available_resources
               if item.kind == GroundingKind.PLACE and item.usable and item.resource_id not in used
               and day.date in evidence[item.resource_id].eligible_dates
               and (search is None or evidence[item.resource_id].place_category == search.category)]
    wanted = {item for saved in proposed.itinerary for item in _activities(saved)} if proposed else set()
    options.sort(key=lambda item: (item.resource_id not in wanted, item.suitability_rank or 99))
    return options[0].resource_id if options else None


def apply_edit(edit: TripEdit, context: PreparedGroundedContext, evidence: list[ProviderEvidence],
               proposed: PreparedGroundedDecision | None = None,
               search: PlaceSearch | None = None) -> tuple[list[PreparedItineraryDay], str | None, str | None]:
    """Carry out one edit on the saved trip. Raises ``ValueError`` with a reply key."""
    days = {day.day: day.model_copy(deep=True) for day in context.existing_itinerary}
    if not edit.days or any(number not in days for number in edit.days):
        raise ValueError("edit_unclear")
    first, last = days[edit.days[0]], days[edit.days[-1]]
    old = new = None
    if edit.operation != "add":
        old = _edit_target(edit, first, context, proposed)
        if old is None:
            raise ValueError("edit_unclear")
        if edit.operation != "replace" and len(_activities(first)) == 1:
            raise ValueError("edit_empties_day")
    if edit.operation in ("add", "replace"):
        new = _new_place(first, context, {item.resource.resource_id: item for item in evidence}, search, proposed)
        if new is None:
            raise ValueError("edit_no_option")
    event = old in first.event_ids
    source = first.event_ids if event else first.ordered_place_ids
    if edit.operation == "add":
        first.ordered_place_ids.append(str(new))
    elif edit.operation == "replace" and not event:
        source[source.index(str(old))] = str(new)
    else:
        source.remove(str(old))
        if edit.operation == "replace":
            first.ordered_place_ids.append(str(new))
        elif edit.operation == "move":
            (last.event_ids if event else last.ordered_place_ids).append(str(old))
    return list(days.values()), old, new


def verify_edit(edit: TripEdit, before: list[PreparedItineraryDay], after: list[PreparedItineraryDay],
                old: str | None, new: str | None) -> bool:
    """Compare the two trips without trusting how the change was made."""
    was, now = ({(day.day, item) for day in days for item in _activities(day)} for days in (before, after))
    source, goal = edit.days[0], edit.days[-1]
    gone, added = {
        "add": (set(), {(source, new)}), "remove": ({(source, old)}, set()),
        "replace": ({(source, old)}, {(source, new)}), "move": ({(source, old)}, {(goal, old)}),
    }[edit.operation]
    same_order = all([item for item in _activities(a) if (a.day, item) not in gone]
                     == [item for item in _activities(b) if (b.day, item) not in added]
                     for a, b in zip(before, after)) if edit.operation != "replace" else all(
        a == b for a, b in zip(before, after) if a.day != source)
    counts = Counter(item for day in after for item in _activities(day))
    return (was - now == gone and now - was == added and same_order and len(before) == len(after)
            and max(counts.values(), default=0) == 1)


def _decide(context: PreparedGroundedContext, state: DecisionState, message: str,
            **fields: Any) -> PreparedGroundedDecision:
    return PreparedGroundedDecision(
        schema_version="roamora_grounded_decision_v2_1", intent=context.request_plan.intent, state=state,
        response_language=context.request_plan.response_language, assistant_message=message,
        **{"selections": ResourceSelections(), **fields})


def _edit_outcome(context: PreparedGroundedContext, evidence: list[ProviderEvidence], evaluated_at: datetime,
                  edit: TripEdit | None, search: PlaceSearch | None,
                  proposed: PreparedGroundedDecision | None) -> DecisionOutcome:
    language = context.request_plan.response_language
    try:
        if edit is None or set(edit.days) != set(context.modified_days):
            raise ValueError("edit_unclear")
        itinerary, old, new = apply_edit(edit, context, evidence, proposed, search)
    except ValueError as exc:
        key = str(exc)
        state = DecisionState.UNAVAILABLE if key == "edit_no_option" else DecisionState.NEEDS_CLARIFICATION
        return DecisionOutcome(status="unavailable" if key == "edit_no_option" else "clarify",
                               decision=_decide(context, state, TEXT[key][language]), actions=[key])
    text = TEXT[f"edit_{edit.operation}"][language]
    for slot, item in (("OLD", old), ("NEW", new)):
        if slot in text and "name" not in context.facts.get(str(item), {}):
            text = TEXT["edit_done"][language]
        text = text.replace(slot, f"{{{item}.name}}")
    decision = _decide(context, DecisionState.READY, text, itinerary=itinerary,
                       selections=context.existing_selections)
    try:
        if not verify_edit(edit, context.existing_itinerary, itinerary, old, new):
            raise ValueError("edit_postcondition_failed")
        validate_prepared_decision(decision, context, evidence, evaluated_at=evaluated_at)
    except ValueError:
        return DecisionOutcome(status="unavailable", actions=["edit_postcondition_failed"], decision=_decide(
            context, DecisionState.UNAVAILABLE, TEXT["edit_failed"][language]))
    changed = proposed is None or proposed.itinerary != itinerary or proposed.state != DecisionState.READY
    return DecisionOutcome(status="completed", decision=decision,
                           actions=["edit_executed", *(["corrected_model_edit"] if changed else [])])


def _affordability(context: PreparedGroundedContext,
                   decision: PreparedGroundedDecision | None) -> DecisionOutcome | None:
    """Answer "can I afford it?" from the backend's own comparison, never from prose."""
    language = context.request_plan.response_language
    options = [item for item in context.available_resources
               if item.usable and item.kind in KIND_WORDS
               and RESOURCE_PROVIDER[item.kind] in context.request_plan.requested_resources]
    if not options:
        return None
    known = (context.request_plan.extracted_constraints, context.application_state)
    if all(source is None or source.budget_amount is None for source in known) and any(
            {"price", "price_total", "price_per_night"} & set(context.facts.get(item.resource_id, {})) for item in options):
        return DecisionOutcome(status="clarify", actions=["budget_not_known"], decision=_decide(
            context, DecisionState.NEEDS_CLARIFICATION, TEXT["ask_budget"][language]))
    fits = [item for item in options if item.within_budget]
    selected = {*decision.selections.flight_ids, *decision.selections.hotel_ids} if decision else set()
    if fits:
        if selected and selected <= {item.resource_id for item in fits}:
            return None
        best = min(fits, key=lambda item: item.price_rank or 99)
        return DecisionOutcome(status="completed", actions=["affordability_from_backend"], decision=_decide(
            context, DecisionState.READY, TEXT["price_fits"][language],
            selections=ResourceSelections.model_validate({f"{best.kind.value}_ids": [best.resource_id]})))
    if all(item.within_budget is False for item in options):
        return DecisionOutcome(status="completed", actions=["affordability_from_backend"], decision=_decide(
            context, DecisionState.READY, TEXT["price_over"][language]))
    return DecisionOutcome(status="unavailable", actions=["affordability_unknown"], decision=_decide(
        context, DecisionState.UNAVAILABLE, TEXT["price_unknown"][language]))


def _ranked(context: PreparedGroundedContext, decision: PreparedGroundedDecision | None) -> DecisionOutcome | None:
    """Correct "cheapest" and "best rated" when the model names another hotel than the backend's first."""
    plan, rank = context.request_plan, asked_rank(context.current_user_message)
    if rank is None or plan.requested_resources != [ProviderName.HOTELS]:
        return None
    key, needed = ("cheapest", "price_per_night") if rank == "price_rank" else ("best_rated", "rating")
    best = next((item.resource_id for item in context.available_resources if getattr(item, rank) == 1), None)
    if best is None or not {"name", needed} <= set(context.facts.get(best, {})):
        return None
    if (decision and decision.selections.hotel_ids == [best]
            and {resource for resource, _ in cited_facts(decision.assistant_message)} == {best}):
        return None
    return DecisionOutcome(status="completed", actions=["ranking_from_backend"], decision=_decide(
        context, DecisionState.READY, TEXT[key][plan.response_language].replace("BEST", best),
        selections=ResourceSelections(hotel_ids=[best])))


def cited_sentences(message: str) -> str:
    """Next to verified values, keep only the sentences that cite one.

    shortcut: a claim inside a citing sentence, or in Thai, which has no full stops, stays;
    needs facts per claim in the model contract.
    """
    sentences = re.split(r"(?<=[.!?।])\s+", message.strip())
    cited = [sentence for sentence in sentences if cited_facts(sentence)]
    return " ".join(cited) if cited and len(cited) < len(sentences) else message


def safe_decision(raw: str | None, context: PreparedGroundedContext, evidence: list[ProviderEvidence],
                  *, evaluated_at: datetime, finish: Finish = "complete", edit: TripEdit | None = None,
                  search: PlaceSearch | None = None) -> DecisionOutcome:
    """Turn a model answer into a verified outcome, or a clear statement that there is none."""
    plan, language = context.request_plan, context.request_plan.response_language
    try:
        decision = PreparedGroundedDecision.model_validate_json(raw) if raw and finish == "complete" else None
        if decision is not None:
            validate_prepared_decision(decision, context, evidence, evaluated_at=evaluated_at)
    except (ValueError, ValidationError):
        decision = None
    if plan.intent == RequestIntent.MODIFY_ITINERARY:
        return _edit_outcome(context, evidence, evaluated_at, edit or plan.edit, search or plan.place_search, decision)
    if asks_affordability(context.current_user_message) and (outcome := _affordability(context, decision)):
        return outcome
    if ranked := _ranked(context, decision):
        return ranked
    if decision is None:
        reason = "rejected_invalid_output" if finish == "complete" else f"stopped:{finish}"
        return DecisionOutcome(status="fallback", actions=[reason], decision=_decide(
            context, DecisionState.UNAVAILABLE, fallback_message(finish, language)))
    ready = decision.state in {DecisionState.READY, DecisionState.PARTIAL, DecisionState.ANSWERED}
    if ready and plan.intent == RequestIntent.RESOURCE_LOOKUP and not cited_facts(
            decision.assistant_message) and all(
            context.provider_states[name] != ProviderState.NOT_REQUESTED for name in plan.requested_resources):
        return DecisionOutcome(status="unavailable", actions=["no_verified_facts"], decision=_decide(
            context, DecisionState.UNAVAILABLE, TEXT["no_facts"][language]))
    if ready and plan.intent == RequestIntent.SELECT_OPTION:
        chosen = [*decision.selections.flight_ids, *decision.selections.hotel_ids, *decision.selections.event_ids]
        if not chosen:
            return DecisionOutcome(status="clarify", actions=["selection_unclear"], decision=_decide(
                context, DecisionState.NEEDS_CLARIFICATION, TEXT["ask_option"][language]))
    status: Literal["completed", "clarify", "unavailable"] = "completed" if ready else (
        "clarify" if decision.state == DecisionState.NEEDS_CLARIFICATION else "unavailable")
    kept = cited_sentences(decision.assistant_message)
    if ready and kept != decision.assistant_message:
        return DecisionOutcome(status=status, actions=["uncited_sentence_dropped"],
                               decision=decision.model_copy(update={"assistant_message": kept}))
    return DecisionOutcome(status=status, decision=decision)
