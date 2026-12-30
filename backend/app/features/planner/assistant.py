"""Chat beside a plan: emergencies first, then changes as a proposal, then travel questions.

The model only sorts the message or picks a command. It cannot change the plan: the user confirms every proposal.
"""

from __future__ import annotations

import asyncio
import logging
from functools import lru_cache
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends

from backend.app.core.observability import log_operation_failure
from backend.app.core.request_controls import generation_request_controller
from backend.app.core.security import require_api_key
from backend.app.features.accounts.auth import require_identity
from backend.app.features.facts.cards import fact_cards
from backend.app.features.planner import service, talks
from backend.app.features.planner.contracts import AssistantInput, AssistantReply, PlanDetail, PlanningData
from backend.app.features.planner.router import PlannerRoute, provider_data
from backend.app.features.safety.emergency import Emergency, emergency
from backend.app.features.safety.second_look import model_client, second_look

logger = logging.getLogger(__name__)

TEXT = {
    "proposal": {
        "en": "I can make this change. Nothing is saved yet: look at the preview and decide.",
        "de": "Das kann ich ändern. Noch ist nichts gespeichert: Sieh dir die Vorschau an und entscheide.",
        "fr": "Je peux faire ce changement. Rien n'est encore enregistré : regarde l'aperçu et décide.",
        "it": "Posso fare questa modifica. Non è ancora salvato nulla: guarda l'anteprima e decidi.",
        "pt": "Posso fazer essa mudança. Nada foi salvo ainda: veja a prévia e decida.",
        "hi": "मैं यह बदलाव कर सकता हूँ। अभी कुछ सहेजा नहीं गया है: पूर्वावलोकन देखकर तय करें।",
        "es": "Puedo hacer este cambio. Todavía no se ha guardado nada: mira la vista previa y decide.",
        "th": "เปลี่ยนให้ได้ ยังไม่มีการบันทึก กรุณาดูตัวอย่างแล้วตัดสินใจ",
    },
    "no_place": {
        "en": "I found no other place that fits this time. Try another time or remove the stop.",
        "de": "Ich habe keinen anderen Ort gefunden, der in diese Zeit passt. Probiere eine andere Zeit oder entferne den Stopp.",
        "fr": "Je n'ai trouvé aucun autre lieu pour cet horaire. Essaie un autre horaire ou retire l'étape.",
        "it": "Non ho trovato un altro luogo adatto a questo orario. Prova un altro orario o togli la tappa.",
        "pt": "Não encontrei outro lugar que caiba nesse horário. Tente outro horário ou remova a parada.",
        "hi": "इस समय के लिए कोई और जगह नहीं मिली। दूसरा समय चुनें या यह पड़ाव हटाएँ।",
        "es": "No encontré otro lugar que encaje a esa hora. Prueba otra hora o quita la parada.",
        "th": "ไม่พบสถานที่อื่นที่เหมาะกับเวลานี้ ลองเปลี่ยนเวลาหรือลบจุดนี้",
    },
    "unavailable": {
        "en": "The assistant is not available right now. You can still change the plan with the buttons.",
        "de": "Der Assistent ist gerade nicht verfügbar. Den Plan kannst du weiter mit den Schaltflächen ändern.",
        "fr": "L'assistant n'est pas disponible pour le moment. Tu peux toujours modifier le plan avec les boutons.",
        "it": "L'assistente non è disponibile in questo momento. Puoi comunque modificare il piano con i pulsanti.",
        "pt": "O assistente não está disponível agora. Você ainda pode mudar o plano com os botões.",
        "hi": "सहायक अभी उपलब्ध नहीं है। आप बटनों से योजना बदल सकते हैं।",
        "es": "El asistente no está disponible ahora. Aún puedes cambiar el plan con los botones.",
        "th": "ผู้ช่วยยังไม่พร้อมใช้งานในขณะนี้ คุณยังแก้แผนด้วยปุ่มได้",
    },
}


@lru_cache(maxsize=1)
def travel_services() -> Any:
    from backend.app.services.api_context_service import ApiContextService

    return ApiContextService()


router = APIRouter(route_class=PlannerRoute, prefix="/account/plans", tags=["plans"], dependencies=[Depends(require_api_key)])


@router.post("/{plan_id}/assistant", response_model=AssistantReply)
async def ask(
    plan_id: UUID,
    command: AssistantInput,
    owner: UUID = Depends(require_identity),
    data: PlanningData = Depends(provider_data),
    model: Any = Depends(model_client),
    services: Any = Depends(travel_services),
) -> AssistantReply:
    if danger := emergency(command.message):  # before the request limit, which must never hold up a call for help
        return await _emergency(owner, plan_id, command.message, danger, services)
    limit = f"owner:{owner}"  # all users share one API key, so the limit counts per user
    generation_request_controller.acquire(limit)
    try:
        if danger := await second_look(command.message, model):
            return await _emergency(owner, plan_id, command.message, danger, services)
        return await reply(owner, plan_id, command.message, data, model, services)
    finally:
        generation_request_controller.release(limit)


async def reply(owner: UUID, plan_id: UUID, message: str, data: PlanningData, model: Any, services: Any) -> AssistantReply:
    from backend.fine_tuning.v2.live import answer
    from backend.fine_tuning.v2.engine_client import ModelUnavailable
    from backend.fine_tuning.v2.safeguards import written_language

    detail = await service.plan_detail(owner, plan_id, data)
    language: Any = written_language(message)
    if model is None:
        return AssistantReply(kind="unavailable", message=TEXT["unavailable"][language or "en"])
    try:
        # Short commands hold too few common words: the "a" in "Make day 2 a rest day" is also Spanish.
        language = language or (await asyncio.to_thread(model.recognise, message)).language or "en"
        if proposal := await _change(owner, detail, message, data, model, language):
            return proposal
        state = _recall(owner, detail)
        turn = await answer(
            message,
            state,
            generate=model.generate,
            recognise=model.recognise,
            english_name=model.english_name,
            services=services,
            language=language,
            timezone=detail.itinerary.destination.timezone or "Europe/Berlin",
        )
    except ModelUnavailable as error:
        log_operation_failure(logger, operation="plan_assistant", error=error)
        return AssistantReply(kind="unavailable", message=TEXT["unavailable"][language or "en"])
    talks.keep(owner, plan_id, turn.state)
    kind: Literal["clarify", "answer"] = "clarify" if turn.status == "clarify" else "answer"
    facts = await asyncio.to_thread(fact_cards, turn, services, language)
    return AssistantReply(kind=kind, message=turn.message, language=language, facts=facts)


async def _change(owner: UUID, detail: PlanDetail, message: str, data: PlanningData, model: Any, language: Any) -> AssistantReply | None:
    from backend.fine_tuning.v2.plan_model import NOTHING, listing, options, to_operation

    trip = detail.itinerary
    command = await asyncio.to_thread(model.read_command, listing(trip), message, options(trip, message))
    if command == NOTHING:
        return None
    places: dict[UUID, str | None] = {}
    if command.startswith("replace"):
        probe = to_operation(command, trip, lambda _: "any")
        stop_id = probe.stop_id  # type: ignore[union-attr]
        found = (await service.suggestions(owner, detail.id, data, stop_id)).items
        best = next((item for item in found if item.recommended), None)
        places[stop_id] = best.place.id if best and best.place else None
    operation = to_operation(command, trip, places.get)
    if operation is None:
        return AssistantReply(kind="clarify", message=TEXT["no_place"][language])
    return AssistantReply(kind="proposal", message=TEXT["proposal"][language], operation=operation, language=language)


def _recall(owner: UUID, detail: PlanDetail) -> Any:
    """The talk so far, or a new one that already knows the trip."""
    from backend.app.services.location_service import Place
    from backend.fine_tuning.v2.candidate_contracts import PreparedApplicationState
    from backend.fine_tuning.v2.live import LiveState
    from backend.fine_tuning.v2.safeguards import ConversationState

    if kept := talks.recall(owner, detail.id):
        return kept
    trip, there = detail.itinerary, detail.itinerary.destination
    travel = PreparedApplicationState(
        destination=there.name[:100], departure_date=trip.days[0].date, return_date=trip.days[-1].date, travellers=min(trip.preferences.travellers, 12)
    )
    return LiveState(
        conversation=ConversationState(travel=travel),
        fact_country=there.country,
        place=Place(name=there.name, country=there.country, latitude=there.latitude, longitude=there.longitude),
    )


async def _emergency(owner: UUID, plan_id: UUID, message: str, danger: Emergency, services: Any) -> AssistantReply:
    """Must answer even when the database, the providers or the model are down."""
    from backend.fine_tuning.v2.live import emergency_reply

    country = None
    try:
        async with asyncio.timeout(1):
            country = await asyncio.to_thread(service.country, owner, plan_id)
    except Exception as error:  # nothing may stop this reply
        log_operation_failure(logger, operation="emergency_country", error=error)
    return AssistantReply(kind="emergency", message=(await emergency_reply(message, danger, services, country))[0])
