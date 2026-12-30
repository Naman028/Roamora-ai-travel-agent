"""One chat turn with live data: model plan, safeguards, provider calls, backend answer.

Uses the application's own provider services. Private like the rest of V2: the
public chat does not load it, because run-004 is not promoted.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

from pydantic import Field

from backend.app.features.facts.answers import asked_topics, fact_answer, region_country, say, time_difference, topic_language
from backend.app.features.facts.contracts import TOPICS
from backend.app.features.safety.emergency import Emergency, emergency, emergency_text
from backend.app.services.location_service import (
    Place, Resolution, capital_words, country_code, country_name, mentioned_countries, near_country, place_words, plain, stated_country, stated_region,
)
from backend.fine_tuning.v2.answer_language import ANSWER, CHEAPER, CLOTHES, EVENT_WORDS, HUMIDITY, RAIN, RECOMMENDED, SNOW, TAKE, WIND, asked_position
from backend.fine_tuning.v2.candidate_contracts import (
    CandidateTask, GroundedResource, GroundingKind, PreparedApplicationState, PreparedRequestContext, PreparedRequestPlan,
    RequestIntent, ResourceSelections,
)
from backend.fine_tuning.v2.candidate_data.serialization import prepared_payload
from backend.fine_tuning.v2.candidate_evidence import RESOURCE_PROVIDER, ProviderEvidence
from backend.fine_tuning.v2.constrained_decoding import ConstrainedGreedy, Grammar, grammar_for, token_bytes
from backend.fine_tuning.v2.contracts import LanguageCode, ProviderName, ProviderState, StrictModel
from backend.fine_tuning.v2.direct_answers import (
    Reading, budget_of, daily_readings, event_answer, hotel_answer, in_order, money, pick_option, suggestion, weather_answer,
)
from backend.fine_tuning.v2.safeguard_language import KIND_WORDS, TEXT
from backend.fine_tuning.v2.safeguards import (
    ConversationState, Finish, asked_rank, asks_affordability, remember, reply_language, safe_request, written_language,
)
from backend.fine_tuning.v2.plan_model import NOTHING, OptionGrammar, ReadCommand, messages as plan_messages
from backend.fine_tuning.v2 import danger_model
from backend.fine_tuning.v2.danger_model import FindDanger
from backend.fine_tuning.v2.topic_model import LabelGrammar, Recognise, Recognition, messages as topic_messages, parse

# Flights and places have no provider yet; asking for one never activates it.
SUPPORTED = frozenset({ProviderName.WEATHER, ProviderName.HOTELS, ProviderName.EVENTS})
TopicMode = Literal["words", "model", "hybrid"]
PROVIDER_SECONDS = 20.0
FRESH_FOR = timedelta(minutes=15)
Generate = Callable[[CandidateTask, str, Grammar], tuple[str, Finish]]
# Records, outcome, reason, and what the model contract has no field for: taxes by hotel, links by event.
Found = tuple[list[ProviderEvidence], ProviderState, str | None, dict[str, str]]


class PlaceQuestion(StrictModel):
    """An open "which one?", with the message to answer once the place is clear."""

    message: str
    options: list[Place] = Field(default_factory=list, max_length=4)
    country: str | None = None


class LiveState(StrictModel):
    """Everything kept between two messages. Never written by the model."""

    conversation: ConversationState = Field(default_factory=ConversationState)
    evidence: list[ProviderEvidence] = Field(default_factory=list, max_length=28)
    messages: list[str] = Field(default_factory=list, max_length=3)
    extras: dict[str, str] = Field(default_factory=dict)  # taxes by hotel ID, links by event ID
    place: Place | None = None  # what the conversation's destination was resolved to
    asking: PlaceQuestion | None = None
    fact_country: str | None = None  # of the last fact question; it never changes the trip
    fact_topics: list[str] = Field(default_factory=list)


class Weather(StrictModel):
    readings: list[Reading] = Field(default_factory=list)
    ends: date | None = None  # last day covered, if the trip is longer
    forecast_missing: bool = False
    place: str | None = None  # as the provider understood it
    reason: str | None = None


class LiveTurn(StrictModel):
    status: str
    message: str
    state: LiveState
    plan: PreparedRequestPlan | None = None
    provider_states: dict[ProviderName, ProviderState] = Field(default_factory=dict)
    failure_reasons: dict[ProviderName, str] = Field(default_factory=dict)
    facts: dict[str, dict[str, str]] = Field(default_factory=dict)
    actions: list[str] = Field(default_factory=list)


def _facts(**values: Any) -> dict[str, str]:
    """Drop what the provider did not supply; braces would look like a citation."""
    cleaned = {key: " ".join(str(value).replace("{", "(").replace("}", ")").split())[:160]
               for key, value in values.items() if value not in (None, "")}
    return {key: value for key, value in cleaned.items() if value}


def _evidence(kind: GroundingKind, number: int, facts: dict[str, str], dates: list[date], destination: str,
              total: float | None = None, currency: str | None = None, **features: Any) -> ProviderEvidence:
    label, now = f"{kind.value[0]}{number}", datetime.now(UTC)
    return ProviderEvidence(
        resource=GroundedResource(resource_id=f"{kind.value}-{label}", kind=kind, label=label, **features),
        provider=RESOURCE_PROVIDER[kind], provider_record_id=label, request_id="unbound", snapshot_id="unbound",
        destination=destination, retrieved_at=now, expires_at=now + FRESH_FOR, eligible_dates=dates, facts=facts,
        quote_amount=None if total is None else Decimal(str(round(total, 2))),
        quote_currency=None if total is None else currency)


async def _weather(services: Any, plan: PreparedRequestPlan, travel: PreparedApplicationState, place: Place) -> Weather:
    """Now, today and tomorrow, or each requested day the forecast covers."""
    language, service = plan.response_language, services.weather_service
    current = plan.weather_scope == "current"
    now, slots = await asyncio.gather(
        service.get_current_weather(place, language) if current else asyncio.sleep(0),
        service.get_weather_forecast(place, language=language))
    offset = timedelta(seconds=slots[0].get("utc_offset", 0)) if slots else timedelta()
    today = (datetime.now(UTC) + offset).date()
    days = daily_readings(slots or [], today)
    label = place.label(language)
    if current:
        readings = [days[day] for day in (today, today + timedelta(days=1)) if day in days]
        if now is not None:
            readings.insert(0, Reading(when="now", low=round(now.temperature), high=round(now.temperature), condition=now.description,
                                       humidity=now.humidity, wind=round(now.wind_speed * 3.6)))
        return Weather(readings=readings, place=label, forecast_missing=now is not None and not days, reason=None if readings else "unavailable")
    if slots is None:
        return Weather(reason="unavailable")
    assert travel.departure_date and travel.return_date
    wanted = [day for day in sorted(days) if travel.departure_date <= day <= travel.return_date]
    return Weather(readings=[days[day] for day in wanted], place=label, reason=None if wanted else "forecast_horizon",
                   ends=wanted[-1] if wanted and wanted[-1] < travel.return_date else None)


async def _hotels(services: Any, plan: PreparedRequestPlan, travel: PreparedApplicationState, place: Place) -> Found:
    assert travel.check_in and travel.check_out
    found = await services.hotel_service.search_hotels(
        place, travel.check_in.isoformat(), travel.check_out.isoformat(), travel.travellers or 1)
    if found is None:
        return [], ProviderState.UNAVAILABLE, "unavailable", {}
    priced = sorted((item for item in found if item.price_total), key=lambda item: item.price_total)
    rated = sorted((item for item in found if item.rating), key=lambda item: -item.rating)
    # Three cheapest and three best rated: enough to compare, small enough for the prompt.
    shown = [item for item in found if any(item is pick for pick in [*priced[:3], *rated[:3]])] or found[:3]
    ranks = [{key: next((place for place, pick in enumerate(order, 1) if pick is item), None)
              for key, order in (("price_rank", [pick for pick in priced if any(pick is one for one in shown)]),
                                 ("suitability_rank", [pick for pick in rated if any(pick is one for one in shown)]))}
             for item in shown]
    return [_evidence(
        GroundingKind.HOTEL, number, _facts(
            name=item.name, rating=item.rating or None,  # the provider sends 0 for "not rated"
            price_per_night=money(item.price_per_night, item.currency) if item.price_total else None,
            price_total=money(item.price_total, item.currency) if item.price_total else None),
        [travel.check_in], str(travel.destination),
        item.price_total + (item.taxes_excluded or 0) if item.price_total else None, item.currency, **rank)
        for number, (item, rank) in enumerate(zip(shown, ranks), 1)
    ], ProviderState.SUCCESS if shown else ProviderState.EMPTY, None if shown else "empty", {
        f"hotel-h{number}": str(item.taxes_excluded) for number, item in enumerate(shown, 1) if item.price_total and item.taxes_excluded}


async def _events(services: Any, plan: PreparedRequestPlan, travel: PreparedApplicationState, place: Place) -> Found:
    assert travel.departure_date and travel.return_date
    first, last = travel.departure_date.isoformat(), travel.return_date.isoformat()
    found = await services.events_service.search_events(place, first, last)
    if found is None:
        return [], ProviderState.UNAVAILABLE, "unavailable", {}
    # The provider filters in UTC, so an event can fall on the day before or after.
    # Museums sell hourly slots as separate events; the first slot of each name is enough.
    kept: list[Any] = []
    for item in found:
        if first <= item.date[:10] <= last and item.name not in [other.name for other in kept]:
            kept.append(item)
    return [_evidence(
        GroundingKind.EVENT, number, _facts(
            name=item.name, venue=item.location, date=item.date[:10], price=item.price,
            time=item.date.partition(" at ")[2][:5]),
        [date.fromisoformat(item.date[:10])], str(travel.destination)) for number, item in enumerate(kept[:5], 1)
    ], ProviderState.SUCCESS if kept else ProviderState.EMPTY, None if kept else "empty", {
        f"event-e{number}": item.url for number, item in enumerate(kept[:5], 1) if str(item.url or "").startswith("https://")}


_CALLS: dict[ProviderName, Callable[..., Awaitable[Any]]] = {
    ProviderName.WEATHER: _weather, ProviderName.HOTELS: _hotels, ProviderName.EVENTS: _events}


async def _call(provider: ProviderName, *arguments: Any) -> tuple[Any, ProviderState, str | None]:
    """The provider's own result, or ``None`` with the reason there is none."""
    try:
        found = await asyncio.wait_for(_CALLS[provider](*arguments), PROVIDER_SECONDS)
    except TimeoutError:
        return None, ProviderState.TIMEOUT, "timeout"
    except (ArithmeticError, AttributeError, KeyError, TypeError, ValueError):
        return None, ProviderState.MALFORMED, "malformed"
    if isinstance(found, Weather):
        return found, ProviderState.SUCCESS if found.readings else ProviderState.UNAVAILABLE, found.reason
    return found, found[1], found[2]


def _failure(name: ProviderName, reason: str | None, city: str, language: LanguageCode) -> str:
    key = {(ProviderName.WEATHER, "forecast_horizon"): "too_far", (ProviderName.HOTELS, "empty"): "hotels_empty",
           (ProviderName.EVENTS, "empty"): "events_empty"}.get((name, str(reason)), f"{name.value}_failed")
    return ANSWER[key][language].format(city=city)


async def _locate(services: Any, message: str, city: str) -> Resolution:
    """The place meant by ``city``, with the country or region the user wrote next to it."""
    required, hint = stated_country(message, city)
    if "," not in city and required is None and (region := stated_region(message, city)):
        found = await services.location_service.resolve(f"{city}, {region}")
        if found.status in ("resolved", "ambiguous"):
            return found
    return await services.location_service.resolve(city, country=required, hint=hint)


async def _settled(services: Any, message: str, asking: PlaceQuestion) -> Place | None:
    """The place chosen in reply to our own question."""
    if asking.options:
        codes, place = {code for code, _, _ in mentioned_countries(message)}, asked_position(message)
        fits = [option for option in asking.options if option.country in codes or option.region and plain(option.region) in plain(message)]
        if len(fits) != 1 and place is not None and 0 < place <= len(asking.options):
            fits = [asking.options[place - 1]]
        return fits[0] if len(fits) == 1 else None
    if len(message.split()) > 3:
        return None
    return (await services.location_service.resolve(message.strip(" .!?"), country=asking.country)).place


WEATHER_WORDS = re.compile("|".join([*(pattern.pattern for pattern in (RAIN, SNOW, HUMIDITY, WIND, CLOTHES)),
                                     r"weather|forecast|wetter|météo|quel temps|temps fait|previsioni|che tempo|\bclima\b|previsão do tempo|qué tiempo|मौसम|อากาศ"]))


class FactQuestion(StrictModel):
    topics: list[str] = Field(default_factory=list)
    others: list[str] = Field(default_factory=list)  # what else is asked, by label of the topic model
    source: str = "none"
    language: LanguageCode | None = None
    country: str | None = None
    place: Place | None = None
    compared: Place | str | None = None  # the second place of "how far ahead is Tokyo of Berlin?"
    unclear: list[Place] = Field(default_factory=list)
    unknown: str | None = None  # a place name that was not found, or not looked up
    unknown_status: str = "not_found"
    only: bool = False  # nothing about weather, hotels, flights or events in the message


# Known in at least this many languages, or a word that only looks like a place is taken for one ("in Restaurants").
_KNOWN_PLACE = 5
# Two questions in one message need the model even when the words already show one topic.
_SEVERAL = re.compile(r"[,;:]|\?.*\?|(?<!\w)(?:and|und|et|e|ed|y|und|plus|also|auch)(?!\w)|और|และ|แล้ว")
_PROVIDED = frozenset({"weather", "hotel", "transport", "sights_food"})


def _recognised(message: str, recognise: Recognise | None, mode: TopicMode) -> Recognition:
    """Words settle a plain question; the model reads everything else. Neither ever decides what may be said."""
    words = asked_topics(message)
    by_words = Recognition(topics=words, source="words" if words else "none")
    if recognise is None or mode == "words":
        return by_words
    text = message.casefold()
    if mode == "hybrid" and not _SEVERAL.search(text) and (words or WEATHER_WORDS.search(text)):
        return by_words
    seen = recognise(message)
    if mode == "hybrid" and words:
        return seen.model_copy(update={"topics": [topic for topic in TOPICS if topic in (*seen.topics, *words)]})
    return seen


def _length(message: str, named: list[tuple[str, int, int]]) -> int:
    """Words besides the countries named: "And in the United Arab Emirates?" is as short as "And in Italy?"."""
    text = plain(message)
    for _, start, end in reversed(named):
        text = text[:start].removesuffix("the ") + text[end:]
    return sum(any(map(str.isalnum, word)) for word in text.split()) + bool(named)


async def _fact_question(services: Any, message: str, state: LiveState, chosen: Place | None, recognise: Recognise | None, mode: TopicMode) -> FactQuestion:
    """What is asked and where."""
    seen = await asyncio.to_thread(_recognised, message, recognise, mode)
    named = mentioned_countries(message)
    follows = bool(state.fact_topics) and _length(message, named) <= 5 and set(seen.others) <= {"unclear", "other"}
    text = message.casefold()
    provider_words = any(pattern.search(text) for pattern in (*KIND_WORDS.values(), EVENT_WORDS, WEATHER_WORDS))
    found = FactQuestion(topics=seen.topics or (state.fact_topics if follows else []), others=seen.others, source=seen.source,
                         language=None if seen.language in ("hi", "th") else seen.language,  # these two are known by their script
                         only=not (_PROVIDED & set(seen.others) if seen.source == "model" else provider_words))
    if not found.topics:
        return found
    if chosen:
        return found.model_copy(update={"country": chosen.country, "place": chosen})
    # "I'm from Germany, do I tip in Japan?": the last country named is the one asked about.
    where = named[-1][0] if named else await asyncio.to_thread(region_country, getattr(services, "fact_store", None), message)
    copied, places, missed = [seen.place] if seen.place else [], [], None
    comparing = "timezone" in found.topics
    for words in dict.fromkeys([*copied, *place_words(message), *(capital_words(message) if comparing else [])]):
        if country_code(words):
            continue
        # A city next to its country still matters: "Las Palmas, Spain" is not on mainland time.
        if named and words != seen.place and plain(message).rfind(plain(words)) < named[-1][1] and stated_country(message, words)[0] is None and not comparing:
            continue  # "I'm in Rome now, do I tip in Japan?"
        place = await services.location_service.resolve(words, country=stated_country(message, words)[0])
        if place.known < _KNOWN_PLACE:
            if words == seen.place and place.status in ("not_found", "unavailable"):
                missed = (words, place.status)
            continue
        if place.status == "ambiguous":
            if places or words not in (*copied, *place_words(message)):
                continue  # only a possible second place, such as "English"
            return found.model_copy(update={"unclear": place.options})
        if place.place not in places:
            places.append(place.place)
        if len(places) == (2 if comparing else 1):
            break
    if places:
        first, *second = places
        other = second[0] if second else next((code for code, _, _ in named if code != first.country), None)
        return found.model_copy(update={"country": first.country, "place": first, "compared": other if comparing else None})
    where = where or near_country(message)
    if where:
        other = next((code for code, _, _ in named if code != where), None)
        return found.model_copy(update={"country": where, "compared": other if comparing else None})
    # "dort" or "वहाँ" copied as a place is no place name; the conversation settles it.
    if missed and (missed[0][0].isupper() or not missed[0].isascii() and missed[0][0].lower() == missed[0][0].upper() and not (state.fact_country or state.place)):
        found = found.model_copy(update={"unknown": missed[0], "unknown_status": missed[1]})
    # Without a topic of its own, a message only continues the last question if it names a place.
    return found if seen.topics else found.model_copy(update={"topics": []})


def _facts_text(services: Any, question: FactQuestion, country: str, language: LanguageCode, message: str, place: Place | None) -> tuple[str, dict[str, Any], bool]:
    texts, used, store = [], {}, getattr(services, "fact_store", None)
    for topic in question.topics:
        said, facts = fact_answer(store, topic, country, language, message=message, place=place, indirect=question.source == "model")
        texts.append(said)
        if topic == "timezone" and (other := question.compared):
            # The message names both places, so a region in it cannot be tied to one of them.
            second = other if isinstance(other, Place) else None
            more, others = fact_answer(store, topic, second.country if second else str(other), language, place=second)
            if [fact.value for fact in others] != [fact.value for fact in facts]:
                texts.append(more)
                if len(facts) == len(others) == 1 and (gap := time_difference(facts[0], others[0], language)):
                    texts.append(gap)
                facts = [*facts, *others]
        used.update({f"fact-{fact.region or fact.country}-{topic}-v{fact.version}": {key: str(value) for key, value in fact.value.items()} for fact in facts})
    if question.others and not set(question.others) <= {*_PROVIDED, "other", "unclear"}:
        texts.append(say("rest_open", language))
    return "\n".join(texts), used, bool(used)


def _which_place(city: str, options: list[Place], language: LanguageCode) -> str:
    rows = [f"{number}. {option.label(language, detailed=True)}" for number, option in enumerate(options, 1)]
    return "\n".join([ANSWER["which_place"][language].format(city=city), *rows])


async def emergency_reply(message: str, danger: Emergency, services: Any, country: str | None) -> tuple[str, str]:
    """Never waits for the model. A number is shown only if it is a published fact and there is one clear country."""
    numbers = None
    try:
        # "I'm from Germany, my wife collapsed" on a trip to Japan: two countries, and a wrong number costs time.
        known = {code for code, _, _ in mentioned_countries(message)} | ({country} if country else set())
        country, store = None, getattr(services, "fact_store", None)
        async with asyncio.timeout(1.5):
            # By sentence: "wir sind in Barcelona. Wen rufe ich?" is not about "Barcelona Wen". Thai "ใน" is "in" and has no space around it.
            words = [word.split("ใน")[-1] for part in re.split(r"[.!?;,।]\s+", message) for word in place_words(part)] if store else []
            words = list(dict.fromkeys(words))[:4]
            found = await asyncio.gather(*(services.location_service.resolve(word, country=stated_country(message, word)[0]) for word in words))
            known |= {item.place.country for item in found if item.place and item.known >= _KNOWN_PLACE}
            if store and len(known) == 1:
                country = known.pop()
                facts = await asyncio.to_thread(store.find, country, "emergency")
                numbers = next((fact.value for fact in facts or [] if fact.region is None), None)
    except Exception:  # nothing may stop this reply
        numbers = None
    return emergency_text(danger, danger.language or "en", numbers=numbers, country=country if numbers else None), "verified_number" if numbers else "no_verified_number"


async def answer(message: str, state: LiveState, *, generate: Generate, services: Any,
                 language: LanguageCode = "en", timezone: str = "Europe/Berlin",
                 recognise: Recognise | None = None, topic_mode: TopicMode = "model") -> LiveTurn:
    """Answer one user message. ``language`` is only used when the model gives no usable plan.

    The model works out what is wanted; everything said about provider data is written by ``direct_answers``.
    """
    if danger := emergency(message):
        reply, status = await emergency_reply(message, danger, services, state.place.country if state.place else state.fact_country)
        return LiveTurn(status="emergency", message=reply, state=state, actions=["emergency", status])
    chosen_place = await _settled(services, message, state.asking) if state.asking else None
    if chosen_place and state.asking:
        message = state.asking.message
    question = await _fact_question(services, message, state, chosen_place, recognise, topic_mode)
    topics, fact_country = question.topics, question.country
    seen = [f"topics_from_{question.source}"] if topics else [f"not_a_fact_topic:{label}" for label in question.others if label not in ("other", "unclear")]
    if topics:
        language = written_language(message) or topic_language(message) or question.language or written_language(message, 1) or reply_language(message, language, state.conversation.language)  # type: ignore[assignment]
        kept = {"fact_topics": topics, "asking": None, "messages": [*state.messages, message][-3:],
                "conversation": state.conversation.model_copy(update={"language": language})}
        if question.unclear:
            return LiveTurn(status="clarify", message=_which_place(question.unclear[0].name, question.unclear, language), actions=[*seen, "place_ambiguous"],
                            state=state.model_copy(update=kept | {"asking": PlaceQuestion(message=message, options=question.unclear)}))
        if question.only and question.unknown:
            key = "no_place" if question.unknown_status == "not_found" else "place_down"
            return LiveTurn(status="unavailable", message=ANSWER[key][language].format(city=question.unknown), actions=[*seen, key], state=state.model_copy(update=kept))
        # "And the currency there?": the last fact question, then the trip.
        there = question.place or (state.place if not fact_country and not state.fact_country else None)
        if question.only and (country := fact_country or state.fact_country or (there and there.country)):
            text, facts, found = await asyncio.to_thread(_facts_text, services, question, country, language, message, there)
            return LiveTurn(status="completed" if found else "unavailable", message=text, facts=facts, actions=[*seen, "verified_facts" if found else "no_verified_fact"],
                            state=state.model_copy(update=kept | {"fact_country": country}))
    now, request_id = datetime.now(UTC), f"live-{uuid4().hex}"
    known = state.conversation.travel
    carried = [item for item in state.evidence if item.expires_at > now]
    request = PreparedRequestContext(
        schema_version="roamora_request_planning_context_v2_1", request_id=request_id, user_message=message,
        prior_user_messages=state.messages, timezone=timezone,
        reference_datetime=now.astimezone(ZoneInfo(timezone)).replace(microsecond=0))
    raw, finish = await asyncio.to_thread(
        generate, CandidateTask.REQUEST_PLAN, prepared_payload(request), grammar_for(request))
    asked = safe_request(raw, request, state.conversation, language=language, finish=finish, supported=SUPPORTED)
    plan, travel = asked.plan, asked.travel
    language = asked.language if not topics else language
    needs = plan.requested_resources if plan else []
    same_name = travel.destination == known.destination
    place = chosen_place or (state.place if same_name and stated_country(message, str(travel.destination))[0] in (
        None, state.place and state.place.country) else None)
    where: Resolution | None = None
    if place is None and travel.destination and (topics and not fact_country or asked.status == "dispatch" and SUPPORTED & set(needs)):
        where = await _locate(services, message, travel.destination)
        place = where.place
    same_place = same_name and (state.place is None or place == state.place)
    same_stay = same_place and all(
        getattr(travel, key) == getattr(known, key) for key in ("check_in", "check_out", "travellers"))
    options = [item for item in carried if same_place and (same_stay or item.provider != ProviderName.HOTELS)]

    def turn(status: str, text: str, *actions: str, evidence: list[ProviderEvidence] | None = None,
             extras: dict[str, str] | None = None, hotel: str | None = None, asking: PlaceQuestion | None = None, **fields: Any) -> LiveTurn:
        kept = options if evidence is None else evidence
        ids = [item.resource.resource_id for item in kept]
        # IDs are reused by every search, so a choice only survives while its own record does.
        same = {item.resource.resource_id for item in options if item in kept}
        talk = remember(state.conversation, travel).model_copy(update={
            "shown": [item.resource for item in kept], "language": language,
            "selected": ResourceSelections(hotel_ids=[hotel] if hotel else [item for item in state.conversation.selected.hotel_ids if item in same])})
        return LiveTurn(
            status=status, message=text, plan=plan, actions=[*seen, *asked.actions, *actions], **fields,
            state=LiveState(conversation=talk, evidence=kept, messages=[*state.messages, message][-3:], place=place, asking=asking,
                            fact_country=about or state.fact_country, fact_topics=topics,
                            extras={key: value for key, value in (state.extras if extras is None else extras).items() if key in ids}))

    def show(item: ProviderEvidence, chosen: bool) -> tuple[str, str | None]:
        if item.provider == ProviderName.EVENTS:
            return event_answer([], language, about=item, chosen=chosen), None
        return hotel_answer(message, hotels, travel, language, about=item, chosen=chosen, check_budget=new_budget,
                            taxes=_taxes(state.extras))

    # The place of this message, then the country of the last fact question, then the trip.
    about = fact_country or (where.country if where and where.status == "country" else None) or (
        place.country if place and (not same_name or not state.fact_country) else None) or (state.fact_country if topics else None)
    if topics and not (asked.status == "dispatch" and SUPPORTED & set(needs)):
        if about is None and (where is None or where.status != "ambiguous"):
            return turn("clarify", say("which_country", language), "fact_country_missing")
        if about is not None:
            # The rest of a question the model could not plan is said to be open, not dropped.
            rest = [str(asked.message)] if plan is None else []
            text, facts, found = await asyncio.to_thread(_facts_text, services, question, about, language, message, question.place or (place if place and place.country == about else None))
            return turn("completed" if found else "unavailable", "\n".join([text, *rest]), "verified_facts" if found else "no_verified_fact", facts=facts)
    # A message about something already on screen needs no new search.
    text = message.casefold()
    hotels = [item for item in options if item.provider == ProviderName.HOTELS]
    events = [item for item in options if item.provider == ProviderName.EVENTS]
    shown = events if events and (EVENT_WORDS.search(text) or not hotels) else in_order(hotels)
    # "What should I do first?" is not a choice, even with a list on screen.
    talk_only = plan is not None and plan.intent in {
        RequestIntent.GENERAL_TRAVEL_QUESTION, RequestIntent.OUT_OF_SCOPE, RequestIntent.CONVERSATION}
    about_list = not talk_only or bool(EVENT_WORDS.search(text) or KIND_WORDS[GroundingKind.HOTEL].search(text))
    choosing = plan is not None and plan.intent == RequestIntent.SELECT_OPTION or bool(TAKE.search(text))
    selected = next(iter(state.conversation.selected.hotel_ids), None)
    new_budget = travel.budget_amount is not None and travel.budget_amount != known.budget_amount
    elsewhere = bool(needs) and not {ProviderName.HOTELS, ProviderName.EVENTS} & set(needs)
    if shown and about_list and not elsewhere:
        option, pointed = pick_option(message, shown, str(travel.destination), choosing=choosing, selected=selected,
                                      budget=budget_of(travel, hotels))
        # "That one", "anything cheaper?" and "I have 70 euros for it" are about the hotel just discussed.
        if option is None and not pointed and shown is not events and asked_rank(message) is None and (
                choosing or new_budget or asks_affordability(message) or CHEAPER.search(text)):
            option = next((item for item in hotels if item.resource.resource_id in (selected, asked.option_id)), None)
        if option is None and not pointed and shown is not events and RECOMMENDED.search(text) and (
                advised := suggestion(hotels, budget_of(travel, hotels))):
            # Remembered, so that "book that one" has something to refer to.
            return turn("completed", hotel_answer(message, hotels, travel, language, taxes=_taxes(state.extras))[0],
                        "option_suggested", hotel=advised.resource.resource_id)
        if option is not None:
            said, hotel = show(option, choosing and not new_budget and not asks_affordability(message))
            return turn("completed", said, "option_resolved", hotel=hotel or None, facts={option.resource.resource_id: option.facts})
        if pointed:
            listing = event_answer(events, language) if shown is events else hotel_answer("", hotels, travel, language, taxes=_taxes(state.extras))[0]
            return turn("clarify", f"{TEXT['ask_option'][language]}\n{listing}", "option_unclear")
    elif state.evidence and same_place and not options and (plan is not None and plan.intent == RequestIntent.SELECT_OPTION or asked_position(message)):
        return turn("clarify", ANSWER["expired"][language], "options_expired")

    # shortcut: no trips or edits while places have no provider; add the planner here then.
    planning = plan is not None and plan.intent in {RequestIntent.PLAN_ITINERARY, RequestIntent.MODIFY_ITINERARY}
    if plan is not None and plan.intent == RequestIntent.SELECT_OPTION:
        return turn("clarify", TEXT["ask_option"][language], "nothing_to_choose")
    if (plan is None or not planning and asked.status != "dispatch") and not (topics and where and where.status == "ambiguous"):
        return turn(asked.status, str(asked.message))
    states = dict.fromkeys(ProviderName, ProviderState.NOT_REQUESTED)
    if (planning or not SUPPORTED & set(needs)) and not topics:
        states.update(dict.fromkeys(needs, ProviderState.UNAVAILABLE))
        return turn("unavailable", TEXT["no_planning" if planning else "unsupported"][language], "no_provider", provider_states=states,
                    failure_reasons={name: "unsupported" for name in needs if name not in SUPPORTED})

    if place is None:
        assert where is not None
        city = str(travel.destination)
        if where.status == "ambiguous":
            return turn("clarify", _which_place(city, where.options, language), "place_ambiguous",
                        asking=PlaceQuestion(message=message, options=where.options))
        if where.status == "country":
            return turn("clarify", ANSWER["which_city"][language].format(country=country_name(str(where.country), language)),
                        "place_is_a_country", asking=PlaceQuestion(message=message, country=where.country))
        if where.country and "," not in city:
            city = f"{city}, {country_name(where.country, language)}"
        key = "no_place" if where.status == "not_found" else "place_down"
        return turn("unavailable", ANSWER[key][language].format(city=city), key, provider_states=dict.fromkeys(ProviderName, ProviderState.NOT_REQUESTED))
    called = [name for name in needs if name in SUPPORTED and not (name == ProviderName.HOTELS and hotels)]
    results = dict(zip(called, await asyncio.gather(*(_call(name, services, plan, travel, place) for name in called))))
    reasons = {name: "unsupported" for name in needs if name not in SUPPORTED}
    states.update({name: ProviderState.UNAVAILABLE for name in reasons})
    parts, facts, extras, hotel = [], {}, dict(state.extras), None
    evidence = [item for item in options if item.provider not in results]
    for name in (name for name in needs if name in SUPPORTED):
        # Same stay and still fresh: keep the hotels on screen.
        found, states[name], reason = results.get(name, ((hotels, None, None, {}), ProviderState.SUCCESS, None))
        if states[name] != ProviderState.SUCCESS:
            reasons[name] = str(reason)
            parts.append(_failure(name, reason, str(travel.destination), language))
        elif name == ProviderName.WEATHER:
            facts.update({f"weather-{item.when}": item.facts() for item in found.readings})
            parts.append(weather_answer(message, found.readings, language, ends=found.ends, forecast_missing=found.forecast_missing, place=found.place))
        else:
            records = found[0]
            if name in called:
                evidence += records
                extras = {key: value for key, value in extras.items() if not key.startswith(records[0].resource.kind.value)} | found[3]
            facts.update({item.resource.resource_id: item.facts for item in records})
            if name == ProviderName.HOTELS:
                said, hotel = hotel_answer(message, records, travel, language, taxes=_taxes(extras))
                parts.append(said)
            else:
                parts.append(event_answer(records, language))
    if topics:
        said, used, _ = await asyncio.to_thread(_facts_text, services, question, fact_country or place.country, language, message,
                                    question.place or (place if fact_country in (None, place.country) else None))
        parts.append(said)
        facts.update(used)
    if len(reasons) > sum(name in SUPPORTED for name in reasons):
        parts.append(TEXT["unsupported"][language])
    return turn("completed" if len(reasons) < len(needs) else "unavailable", "\n".join(parts), evidence=evidence, extras=extras, hotel=hotel,
                provider_states=states, failure_reasons=reasons, facts=facts)


def _taxes(extras: dict[str, str]) -> dict[str, Decimal]:
    return {key: Decimal(value) for key, value in extras.items() if key.startswith("hotel-")}


def load_models(snapshot: Path, adapter: Path, *, max_seconds: float = 60.0) -> tuple[Generate, Recognise]:
    return load_all(snapshot, adapter, max_seconds=max_seconds)[:2]


def load_all(snapshot: Path, adapter: Path, *, max_seconds: float = 60.0) -> tuple[Generate, Recognise, ReadCommand, FindDanger]:
    """Local model with the evaluated settings: greedy, constrained, bounded. All uses share its weights."""
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer, DynamicCache

    from backend.fine_tuning.v2.candidate_prompting import PREPARED_GROUNDED_PROMPT, PREPARED_REQUEST_PROMPT

    tokenizer = AutoTokenizer.from_pretrained(snapshot, local_files_only=True, trust_remote_code=False)
    model = PeftModel.from_pretrained(AutoModelForCausalLM.from_pretrained(
        snapshot, use_kernels=False, local_files_only=True, trust_remote_code=False, device_map={"": 0},
        torch_dtype=torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16), adapter, is_trainable=False,
        autocast_adapter_dtype=False)  # the adapter then works in 16 bit like the model, which is faster
    model.eval()
    pieces = token_bytes(tokenizer)
    # For the one-line label output the model ends with its stop token, which counts as the line end.
    ending = [b"\n" if index == tokenizer.eos_token_id else piece for index, piece in enumerate(pieces)]

    starts: dict[tuple[int, ...], list[tuple[Any, Any]]] = {}

    def prepare(turns: list[dict[str, str]]) -> dict[str, Any]:
        """Model input. What the model works out for the instructions and examples is kept, because only the last turn changes."""
        def tokens(part: list[dict[str, str]], ask: bool) -> list[int]:
            return tokenizer(tokenizer.apply_chat_template(part, tokenize=False, add_generation_prompt=ask), add_special_tokens=False)["input_ids"]

        everything, fixed = tokens(turns, True), tuple(tokens(turns[:-1], False))
        if tuple(everything[:len(fixed)]) != fixed:
            raise RuntimeError("the prompt does not start with its fixed part")
        if fixed not in starts:
            if len(starts) >= 8:  # the template holds today's date, so every day brings new ones
                starts.clear()
            with torch.inference_mode():
                known = model(input_ids=torch.tensor([fixed], device=model.device), use_cache=True, logits_to_keep=1).past_key_values
            starts[fixed] = [(layer.keys, layer.values) for layer in known.layers]
        inputs = torch.tensor([everything], device=model.device)
        return {"input_ids": inputs, "attention_mask": torch.ones_like(inputs), "past_key_values": DynamicCache(starts[fixed])}

    def generate(task: CandidateTask, payload: str, grammar: Grammar) -> tuple[str, Finish]:
        planning = task == CandidateTask.REQUEST_PLAN
        inputs = prepare([{"role": "system", "content": PREPARED_REQUEST_PROMPT if planning else PREPARED_GROUNDED_PROMPT},
                          {"role": "user", "content": payload}])
        size = int(inputs["input_ids"].shape[-1])
        constraint = ConstrainedGreedy(grammar, pieces, size, tokenizer.eos_token_id)
        started = time.perf_counter()
        with torch.inference_mode():
            output = model.generate(
                **inputs, max_new_tokens=384 if planning else 512, max_time=max_seconds, do_sample=False,
                logits_processor=[constraint], pad_token_id=tokenizer.eos_token_id)
        raw = tokenizer.decode(output[0][size:], skip_special_tokens=True, clean_up_tokenization_spaces=False).strip()
        finish: Finish = "complete" if grammar.check(raw) == "complete" else constraint.outcome
        if finish in ("complete", "incomplete") and grammar.check(raw) != "complete":
            finish = "timeout" if time.perf_counter() - started >= max_seconds else "incomplete"
        return raw, finish

    def one_line(turns: list[dict[str, str]], grammar: Any, tokens: int) -> str:
        """Empty if the line was cut off or got stuck."""
        inputs = prepare(turns)
        size = int(inputs["input_ids"].shape[-1])
        constraint = ConstrainedGreedy(grammar, ending, size, tokenizer.eos_token_id)
        # With the adapter on: it sorted 52 of 65 development questions right, the model underneath 42.
        with torch.inference_mode():
            output = model.generate(**inputs, max_new_tokens=tokens, max_time=10.0, do_sample=False, logits_processor=[constraint], pad_token_id=tokenizer.eos_token_id)
        raw = tokenizer.decode(output[0][size:], skip_special_tokens=True, clean_up_tokenization_spaces=False).rstrip("\n")
        return raw if grammar.check(raw + "\n") == "complete" else ""

    def recognise(message: str) -> Recognition:
        # Nothing recognised leads to a refusal and never to a wrong topic.
        line = one_line(topic_messages(message), LabelGrammar(message), 48)
        return parse(line) if line else Recognition()

    def read_command(plan: str, message: str, allowed: list[str]) -> str:
        return one_line(plan_messages(plan, message), OptionGrammar(allowed), 16) or NOTHING

    yes, no = (tokenizer(word, add_special_tokens=False)["input_ids"][0] for word in ("yes", "no"))

    def find_danger(message: str) -> str | None:
        inputs = prepare(danger_model.messages(message))
        inputs["input_ids"] = inputs["input_ids"][:, inputs["past_key_values"].get_seq_length():]
        with torch.inference_mode():
            scores = model(**inputs, logits_to_keep=1).logits[0, -1].float()
        if (scores[yes] - scores[no]).item() < danger_model.THRESHOLD:
            return None
        return one_line(danger_model.messages(message, kind=True), OptionGrammar(list(danger_model.KINDS)), 8) or "medical"

    return generate, recognise, read_command, find_danger


async def run_conversations(conversations: list[dict[str, Any]], generate: Generate, recognise: Recognise | None, services: Any) -> list[dict[str, Any]]:
    rows = []
    for conversation in conversations:
        state = LiveState()
        for message in conversation["turns"]:
            started = time.perf_counter()
            turn = await answer(message, state, generate=generate, recognise=recognise, services=services, language=conversation["language"])
            state = turn.state
            rows.append({"id": conversation["id"], "asked": message, "seconds": round(time.perf_counter() - started, 1),
                         **turn.model_dump(mode="json", exclude={"state"}, exclude_defaults=True)})
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("--model-snapshot", "--candidate", "--conversations", "--output"):
        parser.add_argument(name, type=Path, required=True)
    args = parser.parse_args()
    from backend.app.services.api_context_service import ApiContextService

    conversations = json.loads(args.conversations.read_text(encoding="utf-8"))
    rows = asyncio.run(run_conversations(
        conversations, *load_models(args.model_snapshot, args.candidate), ApiContextService()))
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(rows, file, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
