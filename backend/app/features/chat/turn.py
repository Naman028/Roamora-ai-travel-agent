"""One message in the chat. The model only reads what is wanted; places, dates, weather, prices and facts come from the backend.

``take_turn`` yields a ``Step`` when real work starts and a ``Reply`` whenever more of the answer has been checked. Each reply
holds everything so far, so the reader shows the newest one and never has to join pieces.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from backend.app.features.chat.wording import CONTINUE, INTERESTS, MAX_DAYS, PRICED, RELAXED, TOPICS, bare_number, say, stated_budget, trip_days, yes_or_no
from backend.app.features.facts.cards import fact_cards
from backend.app.features.planner import engine, optimiser
from backend.app.features.planner.contracts import Budget, Day, Destination, Itinerary, Place, PlanError, PlanningContext, PlanningData, Preferences, Replan, SetPreferences, Undo
from backend.app.features.planner.data.collect import forecast, only_zone
from backend.app.features.safety.emergency import emergency
from backend.app.features.safety.second_look import second_look
from backend.app.models.chat_models import (
    ApiGrounding,
    DashboardPayload,
    EventResult,
    EventSection,
    ForecastDay,
    HotelResult,
    HotelSection,
    ItineraryItem,
    MapData,
    MapMarker,
    TripSummary,
    WeatherResult,
    WeatherSection,
)
from backend.app.services.location_service import country_name, mentioned_countries, plain
from backend.fine_tuning.v2.contracts import ProviderName, ProviderState
from backend.fine_tuning.v2.live import LiveState, LiveTurn, PlaceQuestion, answer, call, emergency_reply, is_older
from backend.fine_tuning.v2.plan_model import APP, CITY, NAMED_DAY, NOTHING, SHOW, listing, options, to_operation
from backend.fine_tuning.v2.safeguard_language import TEXT
from backend.fine_tuning.v2.safeguards import advice_topic, merge_travel, reply_language, script_language, written_language

PROVIDER_SECONDS = 25
SHOWN_PLACES = 8


@dataclass(frozen=True)
class Draft:
    """A trip request that waits for its city, its length or a yes. Other questions in between leave it as it is."""

    request: str
    talk: LiveState  # what was understood of the request, apart from the rest of the chat
    days: int | None = None  # taken if the user agrees
    preferences: Preferences | None = None
    offer: bool = False  # "Lisbon instead of the trip on screen?"
    several: bool = False  # the length in the request is for several cities
    paused: bool = False  # something else was asked since


@dataclass(frozen=True)
class ChatState:
    """What the chat remembers between two messages. The model never writes it."""

    talk: LiveState = field(default_factory=LiveState)
    trip: Itinerary | None = None
    trip_talk: LiveState | None = None  # what was said about the trip on screen, apart from later questions about other places
    before: Itinerary | None = None  # for "undo"
    dated: bool = False  # the user named the dates
    draft: Draft | None = None
    language: str | None = None
    aside: bool = False  # the last message was a question and not about the trip


@dataclass(frozen=True)
class Step:
    name: Literal["reading", "places", "lookup"]


@dataclass(frozen=True)
class Reply:
    message: str
    payload: DashboardPayload
    state: ChatState
    last: bool = True


async def take_turn(message: str, state: ChatState, model: Any, services: Any, data: PlanningData) -> AsyncIterator[Step | Reply]:
    if danger := emergency(message):  # never waits for the model
        yield await _emergency(message, danger, state, services)
        return
    yield Step("reading")
    trip, draft = state.trip, state.draft
    mentioned = [name for name, words in INTERESTS.items() if words.search(message)]
    danger, seen, command = await asyncio.gather(
        second_look(message, model),
        asyncio.to_thread(model.recognise, message),
        asyncio.to_thread(model.read_command, listing(trip), message, options(trip, message, bool(mentioned))) if trip else asyncio.sleep(0, NOTHING),
    )
    if danger:
        yield await _emergency(message, danger, state, services)
        return
    language = _language(message, seen.language, state.language)
    if trip_days(message) is None and (advice := advice_topic(message)) in ("advice_food", "advice_lost_passport"):  # the same everywhere, nothing to look up
        yield Reply(TEXT[advice][language], DashboardPayload(intent="general_question", language=language), replace(state, language=language))  # type: ignore[index]
        return
    question, about = "?" in message, set(seen.others)
    new_length, money = trip_days(message), stated_budget(message)

    def recognise(text: str) -> Any:
        return seen if text == message else model.recognise(text)

    def ask(text: str, talk: LiveState, **fields: Any) -> Any:
        return answer(
            text[:1000],
            talk,
            generate=model.generate,
            services=services,
            language=language,  # type: ignore[arg-type]
            planner=True,
            recognise=recognise,
            english_name=model.english_name,
            **fields,
        )

    def plan(request: str, days: int | None, talk: LiveState, **fields: Any) -> AsyncIterator[Step | Reply]:
        return _plan(request, days, _with_budget(talk, money), state, language, services, data, model, **fields)

    if trip and seen.place and plain(seen.place) != plain(trip.destination.name) and command.startswith(("budget", "pace")):
        command = NOTHING  # "a trip to Vienna for 1,200 euros" is not the budget of the trip to Rome
    edits = trip is not None and seen.place is None and command not in (NOTHING, APP, CITY, SHOW)  # the trip on screen, not the request that waits for a city
    if draft and not question and not seen.topics:
        place, asking = draft.talk.place, draft.talk.asking
        if CONTINUE.search(message) and len(message.split()) <= 6:
            if place:
                async for part in plan(draft.request, draft.days, draft.talk, preferences=draft.preferences):
                    yield part
            else:
                yield _ask_again(state, draft, language)
            return
        if place:
            agreed = yes_or_no(message) if draft.offer and not draft.paused else None
            days = bare_number(message) or (new_length if not (draft.paused and trip) else None)
            elsewhere = seen.place and plain(seen.place) not in plain(f"{draft.request} {place.name}")
            if (days or agreed or money and not draft.paused) and not elsewhere and len(message.split()) <= 8:
                async for part in plan(draft.request, days or draft.days, draft.talk, preferences=draft.preferences):
                    yield part
                return
            if agreed is False and trip:
                yield Reply(
                    say("trip_kept", language, city=trip.destination.name),
                    DashboardPayload(intent="clarification", language=language),
                    replace(state, draft=None, language=language),
                )
                return
        elif draft.paused and bare_number(message):
            yield _ask_again(state, draft, language)
            return
        elif not draft.paused and not edits and len(message.split()) <= 6 and about <= {"unclear", "other", "trip_plan", "sights_food"}:
            turn = await ask((seen.place or message) if asking else f"{draft.request} {message}", draft.talk, wants_trip=True)
            if turn.status == "trip":
                days = new_length or (None if draft.several else trip_days(draft.request))
                async for part in plan(draft.request, days, turn.state, turn=turn):
                    yield part
            elif "place_ambiguous" in turn.actions:
                yield Reply(turn.message, DashboardPayload(intent="clarification", language=language), replace(state, language=language, draft=replace(draft, talk=turn.state)))
            else:
                yield _ask_again(state, draft, language)
            return

    # A question about a fact of one place is no request to change anything.
    unchecked = (question or command == NOTHING) and bool(about & {"opening_hours", "price"}) and about <= {"opening_hours", "price", "sights_food", "other", "unclear"}
    if trip and new_length is None and not unchecked:
        if command == APP and not seen.topics and about <= {"other", "unclear", "trip_plan"}:
            yield Reply(say("app", language), DashboardPayload(intent="clarification", language=language), replace(state, language=language))
            return
        if command == CITY and not (state.aside and question):  # "and in Paris?" after a question about the weather
            turn = await ask(message, state.talk, wants_trip=True)
            if turn.status == "trip" and _destination(turn.state) != trip.destination:
                yield _offer(message, turn, trip, state, language, money)
                return
        if money and money[1] != "EUR" and command.startswith("budget"):
            uncounted = _changed(state, trip.model_copy(update={"budget": Budget()}), trip, language)
            yield Reply(
                say("other_currency", language, currency=money[1]),
                DashboardPayload(intent="clarification", language=language),
                replace(uncounted, trip_talk=_with_budget(state.trip_talk or state.talk, money)),
            )
            return
        if command == SHOW and about <= {"other", "unclear", "trip_plan", "price"}:
            yield await _change(command, trip, state, language, data, [], [])
            return
        if (
            command.startswith(("remove", "replace"))
            and PRICED.search(message)
            and not any(word in plain(message) for day in trip.days for stop in day.stops for word in plain(stop.title).split() if len(word) > 3)
        ):
            # "Replace the most expensive one": which one that is would be a guess.
            yield Reply(say("not_live", language, place=trip.destination.name), DashboardPayload(intent="clarification", language=language), replace(state, language=language))
            return
        if command not in (APP, CITY, SHOW):
            avoid = await _avoided(mentioned, message, model) if mentioned and not question and _is_wish(command, trip, mentioned, message) else []
            if avoid or command != NOTHING:
                yield Step("places")
                yield await _change(command, trip, state, language, data, [name for name in mentioned if name not in avoid], avoid)
                return

    planning = "trip_plan" in about or new_length is not None
    turn, cities = await asyncio.gather(ask(message, state.talk), asyncio.to_thread(model.cities, message) if planning else asyncio.sleep(0, []))
    language = turn.state.conversation.language if turn.state is not state.talk and turn.state.conversation.language else language
    wants, place = "trip_wanted" in turn.actions, turn.state.place
    said = turn.plan.extracted_constraints.destination if turn.plan else None
    named = bool(seen.place or mentioned_countries(message) or said and not is_older(said, message, state.talk))  # the message itself says where
    if wants and len(cities) > 1 and len(stops := await _places(cities, services)) > 1:
        talk, request = turn.state.model_copy(update={"place": None, "asking": PlaceQuestion(message=message, options=stops)}), message
        if draft and draft.talk.asking and draft.talk.asking.country in {option.country for option in stops}:  # "Italy, 800 euros", then "Rome and Florence"
            talk, request = _with_budget(talk, None if _budget(talk) else _budget(draft.talk)), f"{draft.request} {message}"
        names = ", ".join(option.name for option in stops)
        yield Reply(
            say("one_of_cities", language, place=names),
            DashboardPayload(intent="clarification", language=language),
            replace(state, language=language, draft=Draft(request, talk, several=True)),
        )
        return
    if not unchecked and (turn.status == "places" or wants and question and "sights_food" in about):
        unchecked = await asyncio.to_thread(model.asks_detail, message)
    wants = wants and not unchecked
    if draft and wants and new_length is None and _belongs(turn, draft, named):
        if RELAXED.search(message) or any(words.search(message) for words in INTERESTS.values()):
            draft = replace(draft, request=f"{draft.request} {message}")
        if draft.talk.place or turn.status != "trip":
            draft = replace(draft, paused=False)
            if draft.talk.place:
                async for part in plan(draft.request, draft.days, draft.talk, preferences=draft.preferences):
                    yield part
            else:
                yield _ask_again(state, draft, language)
            return
        async for part in plan(draft.request, None if draft.several else trip_days(draft.request), _with_budget(turn.state, _budget(draft.talk)), turn=turn):
            yield part
        return
    # The model reads "make it five days" sometimes one way and sometimes another; without another place it is always about the trip on screen.
    longer = trip and new_length and (turn.plan and turn.plan.intent == "modify_itinerary" or not question and not named and about <= {"trip_plan", "unclear", "other"})
    if trip and state.trip_talk and not named and (longer or turn.status == "trip" and not unchecked):  # "make it five days": the trip on screen, whatever was asked in between
        async for part in plan(message, new_length, _same_trip(state.trip_talk, turn), turn=turn):
            yield part
        return
    if turn.status == "trip" and not unchecked or longer and place and trip and _destination(turn.state) == trip.destination:
        async for part in plan(message, new_length, turn.state, turn=turn):
            yield part
        return
    if wants and turn.status == "clarify" and place is None:
        text = turn.message
        if "place_is_a_country" in turn.actions and turn.state.asking:
            text = say("one_city", language, place=country_name(str(turn.state.asking.country), language))
        yield Reply(text, DashboardPayload(intent="clarification", language=language), replace(state, language=language, draft=Draft(message, turn.state)))
        return
    kept, note = replace(state, talk=turn.state, language=language, aside=True), ""
    if draft and not draft.paused:
        kept, note = replace(kept, draft=replace(draft, paused=True)), say("draft_kept", language, place=_draft_place(draft, language))
    if unchecked and turn.status != "completed" and not state.talk.evidence:
        there = seen.place or (place.name if place else say("that", language))
        yield Reply("\n\n".join(filter(None, [say("not_live", language, place=there), note])), DashboardPayload(intent="clarification", language=language), kept)
        return
    if turn.status == "places":
        yield Step("places")
        found = await _sights(turn, kept, data)
        yield replace(found, message="\n\n".join(filter(None, [found.message, note])))
        return
    yield Reply("\n\n".join(filter(None, [turn.message, note])), await _payload(turn, services, language), kept)


def _language(message: str, label: str | None, before: str | None) -> str:
    """The text, then the model's label in a whole sentence, then the language of the chat."""
    known = label if label not in (None, "hi", "th") else None  # these two are certain from their letters
    if before is None and (likely := written_language(message, 1)):
        return likely
    return reply_language(message, known or before or "en", before)  # type: ignore[arg-type]


def _ask_again(state: ChatState, draft: Draft, language: str) -> Reply:
    return Reply(
        say("still_one_city", language), DashboardPayload(intent="clarification", language=language), replace(state, language=language, draft=replace(draft, paused=False))
    )


def _draft_place(draft: Draft, language: str) -> str:
    talk = draft.talk
    if talk.place:
        return talk.place.name
    if talk.asking and talk.asking.country:
        return country_name(talk.asking.country, language)
    return ", ".join(dict.fromkeys(option.name for option in talk.asking.options)) if talk.asking else "…"


def _belongs(turn: LiveTurn, draft: Draft, named: bool) -> bool:
    """Whether a new message about a trip means the open request: it names no place, the same one, or one inside it."""
    if not named:
        return True
    asking, place = draft.talk.asking, turn.state.place
    if place is None:
        return bool(asking and turn.state.asking and asking.country and asking.country == turn.state.asking.country)
    return place == draft.talk.place or bool(asking and (place.country == asking.country or place in asking.options))


def _budget(talk: LiveState) -> tuple[int, str] | None:
    travel = talk.conversation.travel
    return (travel.budget_amount, travel.budget_currency) if travel.budget_amount and travel.budget_currency else None


def _with_budget(talk: LiveState, budget: tuple[int, str] | None) -> LiveState:
    if budget is None:
        return talk
    travel = talk.conversation.travel.model_copy(update={"budget_amount": budget[0], "budget_currency": budget[1]})
    return talk.model_copy(update={"conversation": talk.conversation.model_copy(update={"travel": travel})})


def _same_trip(talk: LiveState, turn: LiveTurn) -> LiveState:
    """The trip on screen with what this message adds to it."""
    if turn.plan is None:
        return talk
    said = turn.plan.extracted_constraints.model_copy(update={"destination": None})
    return talk.model_copy(update={"conversation": talk.conversation.model_copy(update={"travel": merge_travel(talk.conversation.travel, said)})})


async def _places(names: list[str], services: Any) -> list[Any]:
    """The different cities a request names, at most four."""

    def look_up(name: str) -> Any:
        script = script_language(name)
        return services.location_service.resolve_script(name, script, [], country=None) if script else services.location_service.resolve(name)

    found: list[Any] = []
    for where in await asyncio.gather(*map(look_up, names[:4])):
        place = where.place or next(iter(where.options), None)
        if place and place not in found:
            found.append(place)
    return found


async def _avoided(mentioned: list[str], message: str, model: Any) -> list[str]:
    """Which of the named kinds of places the user does not want. Meals stay part of a day."""
    kinds = [name for name in mentioned if name != "food"]
    answers = await asyncio.gather(*(asyncio.to_thread(model.avoids, TOPICS[name], message) for name in kinds))
    return [name for name, avoid in zip(kinds, answers) if avoid]


def _is_wish(command: str, trip: Itinerary, mentioned: list[str], message: str) -> bool:
    """ "I dislike museums" is about all of them, "take the museum on day 2 out" about one stop."""
    if command.startswith(("remove", "replace")):
        stops = [stop for day in trip.days for stop in day.stops if stop.place and stop.place.category in mentioned]
        return len(stops) > 1 and not NAMED_DAY.search(message)
    return command == NOTHING or command.startswith("replan")


def _offer(message: str, turn: LiveTurn, trip: Itinerary, state: ChatState, language: str, money: tuple[int, str] | None) -> Reply:
    """Another city for the trip on screen: say what would be kept and wait for a yes."""
    before = state.trip_talk or turn.state
    old, travel = before.conversation.travel, turn.state.conversation.travel
    budget = money or (_budget(before) if state.trip_talk else None)
    dates = {"departure_date": old.departure_date, "return_date": old.return_date} if state.dated else {}
    travel = travel.model_copy(update={"travellers": travel.travellers or old.travellers} | dates)
    talk = _with_budget(turn.state.model_copy(update={"conversation": turn.state.conversation.model_copy(update={"travel": travel})}), budget)
    kept = [say("days", language, days=len(trip.days)), str(trip.days[0].date) if state.dated else "", f"{budget[0]:,} {budget[1]}" if budget else ""]
    said = say("switch_city", language, city=_destination(turn.state).name, old=trip.destination.name, kept=", ".join(filter(None, kept)))
    return Reply(
        said,
        DashboardPayload(intent="clarification", language=language),
        replace(state, language=language, draft=Draft(message, talk, days=len(trip.days), preferences=trip.preferences, offer=True)),
    )


async def _emergency(message: str, danger: Any, state: ChatState, services: Any) -> Reply:
    # The city of the plan says nothing about where the user is now, and a wrong number costs time.
    said, _ = await emergency_reply(message, danger, services, None)
    return Reply(said, DashboardPayload(intent="clarification", language=danger.language or "en"), state)


def _destination(talk: LiveState) -> Destination:
    place = talk.place
    assert place is not None
    return Destination(name=place.name, country=place.country, latitude=place.latitude, longitude=place.longitude, timezone=only_zone(place.country))


async def _context(trip: Itinerary, dated: bool, data: PlanningData) -> PlanningContext:
    async with asyncio.timeout(PROVIDER_SECONDS):
        context = await data.context(trip.destination, trip.days[0].date, len(trip.days), trip.preferences)
    if dated:
        return context
    # Without real dates neither a weekday, the weather nor an event of that day means anything.
    places = tuple(place.model_copy(update={"openings": None}) for place in context.places if place.category != "event")
    return replace(context, places=places, weather={}, notices=tuple(notice for notice in context.notices if notice.code != "weather_unknown"))


async def _plan(
    request: str,
    days: int | None,
    talk: LiveState,
    state: ChatState,
    language: str,
    services: Any,
    data: PlanningData,
    model: Any,
    turn: LiveTurn | None = None,
    preferences: Preferences | None = None,
) -> AsyncIterator[Step | Reply]:
    """A new trip, or the same city with another length."""
    travel, there = talk.conversation.travel, _destination(talk)
    same = state.trip if state.trip and state.trip.destination == there else None
    if same and not travel.budget_amount and same.budget.total_cents:
        talk = _with_budget(talk, (same.budget.total_cents // 100, "EUR"))
        travel = talk.conversation.travel
    first, last = travel.departure_date, travel.return_date
    if first and last and turn and trip_days(request) is None:
        days = (last - first).days + 1
    # "Cheaper please" for the city on screen keeps its length.
    days = days or (len(same.days) if same else None)
    waiting = replace(state, talk=talk, language=language, draft=Draft(request, talk, preferences=preferences))
    summary = TripSummary(destination=there.name, duration_days=days, travelers=travel.travellers, budget=travel.budget_amount, currency=travel.budget_currency)
    payload = DashboardPayload(intent="itinerary_generation", language=language, trip_summary=summary)
    if days is None or not 1 <= days <= MAX_DAYS:
        yield Reply(say("ask_days" if days is None else "too_long", language, city=there.name), payload.model_copy(update={"intent": "clarification"}), waiting)
        return
    dated = first is not None and first >= datetime.now(UTC).date() - timedelta(days=1)
    facts = turn.message if turn and turn.status == "trip" else ""
    cards = await asyncio.to_thread(fact_cards, turn, services, language) if turn and facts else []
    payload = payload.model_copy(update={"facts": cards})
    yield Reply(facts, payload, waiting, last=False)  # the city is certain: its picture and text can load
    yield Step("places")
    start = first if first and dated else datetime.now(UTC).date() + timedelta(days=1)
    budget = Budget()
    if travel.budget_amount and travel.budget_currency == "EUR":
        total = min(travel.budget_amount * 100, 100_000_000)
        budget = same.budget if same and same.budget.total_cents == total else Budget(total_cents=total)
    mentioned = [name for name, words in INTERESTS.items() if words.search(request)]
    avoid = await _avoided(mentioned, request, model)
    interests = [name for name in mentioned if name not in avoid]
    relaxed = bool(RELAXED.search(request)) or bool(
        {"quiet", "reduced_walking"} & {item.value for item in (turn.plan.extracted_constraints.preferences if turn and turn.plan else [])}
    )
    base = preferences or (same.preferences if same else None)
    if base is None or mentioned or relaxed:
        earlier = [name for name in base.avoid if name not in interests] if base else []
        base = Preferences(
            travellers=travel.travellers or 1,
            interests=interests,  # type: ignore[arg-type]
            avoid=list(dict.fromkeys([*earlier, *avoid])),  # type: ignore[list-item]
            pace="relaxed" if relaxed else "normal",
        )
    trip = Itinerary(destination=there, days=[Day(date=start + timedelta(days=index)) for index in range(days)], budget=budget, preferences=base)
    try:
        context = await _context(trip, dated, data)
        trip = await asyncio.to_thread(engine.apply, trip, Replan(days=list(range(days))), context)
    except (PlanError, TimeoutError):
        trip = None  # type: ignore[assignment]
    if trip is None or not any(stop.place for day in trip.days for stop in day.stops):
        yield Reply("\n".join(filter(None, [facts, say("no_places", language, city=there.name)])), payload.model_copy(update={"intent": "clarification"}), waiting)
        return
    done = ChatState(talk=talk, trip=trip, trip_talk=talk, before=None, dated=dated, language=language)
    said = "\n".join(filter(None, [say("trip_day" if days == 1 else "trip", language, city=there.name, days=days), _sample(context, language), facts]))
    payload = payload.model_copy(update=_trip_payload(trip, dated, context, language))
    if travel.budget_amount and travel.budget_currency not in (None, "EUR"):
        payload.api_grounding.warnings.insert(0, say("other_currency", language, currency=travel.budget_currency))
    hotels = turn is not None and turn.plan is not None and ProviderName.HOTELS in turn.plan.requested_resources and travel.check_in and travel.check_out
    yield Reply(said, payload, done, last=not hotels)
    if hotels:
        yield Step("lookup")
        found, status, _ = await call(ProviderName.HOTELS, services, turn.plan, travel, talk.place)  # type: ignore[union-attr]
        records = found[0] if status == ProviderState.SUCCESS else []
        yield Reply(said, payload.model_copy(update={"hotels": _hotels(records, there.name)}) if records else payload, done)


async def _change(command: str, trip: Itinerary, state: ChatState, language: str, data: PlanningData, interests: list[str], avoid: list[str]) -> Reply:
    """Carry out one command on the draft. The words come from comparing the two plans, not from the command."""
    summary: dict[str, Any] = {"intent": "itinerary_generation", "language": language}

    def unchanged(text: str, notices: PlanningContext | None = None) -> Reply:
        payload = DashboardPayload(**summary, trip_summary=_summary(trip, state), **(_trip_payload(trip, state.dated, notices, language) if notices else {}))
        return Reply(text, payload if notices else payload.model_copy(update={"intent": "clarification"}), replace(state, language=language))

    try:
        if avoid:
            command = NOTHING
            wishes = trip.preferences.model_copy(update={"avoid": list(dict.fromkeys([*trip.preferences.avoid, *avoid]))})
            trip_ = trip.model_copy(update={"preferences": wishes})
            context = await _context(trip_, state.dated, data)
            allowed = {place.id for place in context.places}
            days = [number for number, day in enumerate(trip.days) if any(stop.place and stop.place.id not in allowed for stop in day.stops)]
        else:
            context = await _context(trip, state.dated, data)
        picks: dict[Any, str | None] = {}
        if command.startswith("replace"):
            stop_id = to_operation(command, trip, lambda _: "any").stop_id  # type: ignore[union-attr]
            found = await asyncio.to_thread(optimiser.alternatives, trip, stop_id, context)
            picks[stop_id] = next((item.place.id for item in found if item.recommended and item.place), None)
        edit = to_operation(command, trip, picks.get)
        if avoid:
            new = await asyncio.to_thread(engine.apply, trip_, Replan(days=days), context) if days else trip_
        elif command == SHOW:
            return unchanged(say("trip_day" if len(trip.days) == 1 else "trip", language, city=trip.destination.name, days=len(trip.days)), context)
        elif edit is None:
            return unchanged(TEXT["edit_no_option"][language], context)  # type: ignore[index]
        elif isinstance(edit, Undo):
            if state.before is None:
                return unchanged(say("same", language), context)
            new = state.before
        else:
            wish = SetPreferences(preferences=trip.preferences.model_copy(update={"interests": interests}))
            new = await asyncio.to_thread(engine.apply, trip, wish if interests and isinstance(edit, Replan) else edit, context)
            if isinstance(edit, Replan) and interests:  # "more museums"
                new = await asyncio.to_thread(engine.apply, new, edit, context)
            elif isinstance(edit, SetPreferences):
                new = await asyncio.to_thread(engine.apply, new, Replan(days=list(range(len(new.days)))), context)
    except (PlanError, TimeoutError):
        return unchanged(TEXT["edit_failed"][language])  # type: ignore[index]
    if new.model_dump() == trip.model_dump():
        return unchanged(say("same", language), context)
    names: dict[str, list[str]] = {}
    titles = {stop.id: stop.title for day in trip.days for stop in day.stops}
    for change in engine.changes(trip, new):
        if change.change == "changed" and titles[change.stop_id] != change.title:  # another place in the same slot
            names.setdefault("removed", []).append(titles[change.stop_id])
            names.setdefault("added", []).append(change.title)
        elif change.change in ("added", "removed") or change.from_day != change.to_day:
            names.setdefault(change.change, []).append(change.title)
    said = [
        say("changed" if names or not avoid else "same", language),
        *(say(kind, language, names=", ".join(names[kind])) for kind in ("removed", "added", "moved") if names.get(kind)),
    ]
    if new.budget.total_cents and new.budget.total_cents != trip.budget.total_cents:  # after "undo" the user sees what was undone
        said.append(say("budget_now", language, amount=f"{new.budget.total_cents // 100:,}"))
    payload = DashboardPayload(**summary, trip_summary=_summary(new, state), **_trip_payload(new, state.dated, context, language))
    return Reply(" ".join(said), payload, replace(_changed(state, new, trip, language), aside=False))


def _changed(state: ChatState, new: Itinerary, old: Itinerary, language: str) -> ChatState:
    """What is remembered of the trip follows its budget, or the next "make it five days" would bring the old one back."""
    talk, total = state.trip_talk, new.budget.total_cents
    if talk and total != old.budget.total_cents:
        travel = talk.conversation.travel.model_copy(update={"budget_amount": total // 100 if total else None, "budget_currency": "EUR" if total else None})
        talk = talk.model_copy(update={"conversation": talk.conversation.model_copy(update={"travel": travel})})
    return replace(state, trip=new, before=old, trip_talk=talk, language=language)


async def _sights(turn: LiveTurn, state: ChatState, data: PlanningData) -> Reply:
    """Known places of a city, from the map."""
    there, language = _destination(turn.state), state.language or "en"
    trip = Itinerary(destination=there, days=[Day(date=datetime.now(UTC).date())])
    summary = TripSummary(destination=there.name)
    food = bool(turn.plan and turn.plan.place_search and turn.plan.place_search.category == "restaurant")
    try:
        context = await _context(trip, False, data)
    except TimeoutError:
        context = PlanningContext(places=(), travel=lambda start, end, mode: None)
    fitting = [place for place in context.places if (place.category == "food") == food]
    shown = sorted(fitting, key=lambda place: -place.known)[:SHOWN_PLACES]
    if not shown:
        return Reply("\n".join(filter(None, [say("no_places", language, city=there.name), turn.message])), DashboardPayload(intent="clarification", language=language), state)
    lines = [say("food" if food else "sights", language, city=there.name), *(f"• {place.name}" for place in shown), _sample(context, language), turn.message]
    payload = DashboardPayload(intent="places_search", language=language, trip_summary=summary, map_data=MapData(markers=[_marker(place) for place in shown]))
    return Reply("\n".join(filter(None, lines)), payload, state)


def _sample(context: PlanningContext, language: str) -> str:
    return say("sample", language) if any(notice.code == "simulated_data" for notice in context.notices) else ""


def _marker(place: Place) -> MapMarker:
    return MapMarker(label=place.name, type=place.category, lat=place.position.latitude, lng=place.position.longitude)


def _summary(trip: Itinerary, state: ChatState) -> TripSummary:
    talk, total = state.trip_talk or state.talk, trip.budget.total_cents
    budget = (total // 100, "EUR") if total is not None else _budget(talk) or (None, None)
    return TripSummary(destination=trip.destination.name, duration_days=len(trip.days), travelers=talk.conversation.travel.travellers, budget=budget[0], currency=budget[1])


def _trip_payload(trip: Itinerary, dated: bool, context: PlanningContext, language: str) -> dict[str, Any]:
    """Only stops with a real place are shown; an empty lunch is a gap in the plan and not an activity."""
    stops = [(number, stop) for number, day in enumerate(trip.days, 1) for stop in day.stops if stop.place or stop.kind == "reservation"]
    free = [number for number, day in enumerate(trip.days, 1) if day.rest == "full" and number not in {number for number, _ in stops}]
    unknown = [stop.title for _, stop in stops if stop.place and stop.place.openings is None and stop.kind == "activity"]
    open_points = [say("estimates", language)]
    if empty := [str(number) for number, day in enumerate(trip.days, 1) if day.rest != "full" and not any(stop.place for stop in day.stops)]:
        open_points.insert(0, say("empty_days", language, names=", ".join(empty)))
    if not dated:
        open_points.append(say("undated", language))
    elif unknown:
        open_points.append(say("hours_unknown", language, names=", ".join(unknown[:6]) + (" …" if len(unknown) > 6 else "")))
    if trip.budget.total_cents is not None and any(stop.cost_cents is None for _, stop in stops):
        open_points.append(say("costs_unknown", language))
    weather = [ForecastDay(**day.weather.model_dump(exclude={"source"})) for day in trip.days if dated and day.weather]
    return {
        "itinerary": [
            ItineraryItem(
                day=number,
                time=f"{stop.start // 60:02}:{stop.start % 60:02}",
                activity=stop.title,
                location=stop.place.name if stop.place else None,
                source=stop.place.source.name if stop.place else None,
            )
            for number, stop in stops
        ]
        + [ItineraryItem(day=number, activity=say("rest_day", language)) for number in free],
        "map_data": MapData(markers=[_marker(stop.place) for _, stop in stops if stop.place]),
        "weather": WeatherSection(forecast=weather, source="live_api", status="available") if weather else None,
        "api_grounding": ApiGrounding(used_api=sorted({stop.place.source.name for _, stop in stops if stop.place}), warnings=open_points),
        "itinerary_source": "day_planner",
    }


def _hotels(records: list[Any], city: str) -> HotelSection:
    return HotelSection(
        source="live_api",
        status="available",
        data=[
            HotelResult(
                name=item.facts.get("name"),
                location=city,
                price_per_night=item.facts.get("price_per_night"),
                price_total=item.facts.get("price_total"),
                currency=item.quote_currency,
                pricing_basis="per_night",
                source="live_api",
                rating=float(item.facts["rating"]) if "rating" in item.facts else None,
            )
            for item in records
        ],
    )


async def _payload(turn: LiveTurn, services: Any, language: str) -> DashboardPayload:
    """The checked records behind the text of a turn."""
    place, records = turn.state.place, [item for item in turn.state.evidence if item.resource.resource_id in turn.facts]
    city = place.name if place else None
    found: dict[str, Any] = {"facts": await asyncio.to_thread(fact_cards, turn, services, language)}
    intent = "clarification" if turn.status == "clarify" else "general_question"
    if hotels := [item for item in records if item.provider == ProviderName.HOTELS]:
        intent, found["hotels"] = "hotel_search", _hotels(hotels, str(city))
    if events := [item for item in records if item.provider == ProviderName.EVENTS]:
        intent = "events_search"
        found["local_events"] = EventSection(
            source="live_api",
            status="available",
            data=[
                EventResult(
                    name=item.facts.get("name"),
                    venue=item.facts.get("venue"),
                    date=item.facts.get("date"),
                    time=item.facts.get("time"),
                    price=item.facts.get("price"),
                    city=city,
                    url=turn.state.extras.get(item.resource.resource_id),
                )
                for item in events
            ],
        )
    if turn.weather and turn.weather.readings and place:
        now = next((item for item in turn.weather.readings if item.when == "now"), None)
        intent = "weather_query"
        found["weather"] = WeatherSection(
            data=WeatherResult(
                location=turn.weather.place or city,
                temperature=now.low if now else None,
                description=now.condition if now else None,
                humidity=now.humidity if now else None,
                wind_speed=now.wind / 3.6 if now and now.wind is not None else None,
            ),
            forecast=await _forecast(place, turn),
            source="live_api",
            status="available",
        )
    # The city's picture belongs to an answer about the city, not to a question back.
    return DashboardPayload(intent=intent, language=language, trip_summary=TripSummary(destination=city if intent not in ("clarification", "general_question") else None), **found)


async def _forecast(place: Any, turn: LiveTurn) -> list[ForecastDay]:
    """Of the days asked about, or the next ones after "what is the weather now?"."""
    travel = turn.state.conversation.travel
    now = turn.plan is not None and turn.plan.weather_scope == "current"
    try:
        days = await forecast(place)
    except Exception:  # the text already holds the answer; the provider's failure is logged by its service
        return []
    first, last = (date.min, date.max) if now else (travel.departure_date or date.min, travel.return_date or date.max)
    return [ForecastDay(**day.model_dump(exclude={"source"})) for key, day in sorted(days.items()) if first <= key <= last]
