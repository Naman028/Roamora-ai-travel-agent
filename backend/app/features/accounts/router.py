from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID
from fastapi import APIRouter, Depends, Query, Request, Response
from starlette.concurrency import run_in_threadpool
from backend.app.core.request_controls import generation_request_controller
from backend.app.core.security import require_api_key
from backend.app.features.chat.service import chat_parts, stream, wants_stream, whole_answer
from backend.app.features.planner import talks
from backend.app.features.safety.emergency import emergency
from backend.app.features.safety.second_look import model_client
from backend.app.models.chat_models import ChatRequest, ChatResponse
from backend.app.services.generation_service import run_travel_generation
from .auth import require_identity
from .contracts import (
    ConversationDetail,
    ConversationList,
    ConversationView,
    MessageInput,
    MessageResult,
    TitleInput,
    TripDetail,
    TripInput,
    TripList,
    TripView,
    VersionInput,
    VersionView,
)
from . import service
from .request_boundary import AccountRoute

router = APIRouter(route_class=AccountRoute, prefix="/account", tags=["account"], dependencies=[Depends(require_api_key)])


async def message_limit(command: MessageInput, owner: UUID = Depends(require_identity)) -> AsyncIterator[None]:
    """All users share the API key of the web server, so the limit counts per user, together with the plan assistant."""
    if emergency(command.message):  # never held up by a limit
        yield
        return
    generation_request_controller.acquire(f"owner:{owner}")
    try:
        yield
    finally:
        generation_request_controller.release(f"owner:{owner}")


@router.get("/conversations", response_model=ConversationList)
def conversations(owner: UUID = Depends(require_identity), offset: int = Query(default=0, ge=0, le=10000)) -> ConversationList:
    return service.list_conversations(owner, offset)


@router.post("/conversations", response_model=ConversationView, status_code=201)
def create_conversation(command: TitleInput, owner: UUID = Depends(require_identity)) -> ConversationView:
    return service.create_conversation(owner, command.title)


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
def conversation(conversation_id: UUID, owner: UUID = Depends(require_identity)) -> ConversationDetail:
    return service.conversation_detail(owner, conversation_id)


@router.delete("/conversations/{conversation_id}", status_code=204)
def remove_conversation(conversation_id: UUID, owner: UUID = Depends(require_identity)) -> Response:
    service.delete_conversation(owner, conversation_id)
    talks.forget(f"account:{owner}", str(conversation_id))
    return Response(status_code=204)


@router.post("/conversations/{conversation_id}/messages", response_model=MessageResult, dependencies=[Depends(message_limit)])
async def send_message(conversation_id: UUID, command: MessageInput, request: Request, owner: UUID = Depends(require_identity), model: Any = Depends(model_client)) -> Any:
    prior = await run_in_threadpool(service.prepare_message, owner, conversation_id, command)
    if prior is not None:
        return prior
    # Isolate the legacy in-memory generation session from both anonymous callers and
    # concurrent/retried operations. Persisted history is displayed, not silently injected into prompts.
    chat = ChatRequest(session_id=f"account:{owner}:{command.operation_id}", message=command.message, model_variant=command.model_variant)
    if model is not None:
        talk = (f"account:{owner}", str(conversation_id))

        async def save(response: ChatResponse) -> MessageResult:
            return await run_in_threadpool(service.save_message, owner, conversation_id, command, response)

        if wants_stream(request):
            return stream(chat_parts(chat, talk, model), request, save)
        return await save(await whole_answer(chat, talk, model))
    response = await run_travel_generation(
        chat,
        request_id=getattr(request.state, "request_id", "unavailable"),
        disconnected=request.is_disconnected,
        operation_key=f"{owner}:{conversation_id}:{command.operation_id}",
    )
    return await run_in_threadpool(service.save_message, owner, conversation_id, command, response)


@router.get("/trips", response_model=TripList)
def trips(owner: UUID = Depends(require_identity), offset: int = Query(default=0, ge=0, le=10000)) -> TripList:
    return service.list_trips(owner, offset)


@router.post("/trips", response_model=TripView, status_code=201)
def create_trip(command: TripInput, owner: UUID = Depends(require_identity)) -> TripView:
    return service.create_trip(owner, command.title, command.source_message_id)


@router.get("/trips/{trip_id}", response_model=TripDetail)
def trip(trip_id: UUID, owner: UUID = Depends(require_identity)) -> TripDetail:
    return service.trip_detail(owner, trip_id)


@router.post("/trips/{trip_id}/versions", response_model=VersionView, status_code=201)
def add_version(trip_id: UUID, command: VersionInput, owner: UUID = Depends(require_identity)) -> VersionView:
    return service.append_version(owner, trip_id, command.source_message_id, command.expected_version)


@router.delete("/trips/{trip_id}", status_code=204)
def remove_trip(trip_id: UUID, owner: UUID = Depends(require_identity)) -> Response:
    service.delete_trip(owner, trip_id)
    return Response(status_code=204)


@router.delete("/data", status_code=204)
def remove_data(owner: UUID = Depends(require_identity)) -> Response:
    service.delete_data(owner)
    talks.forget(owner)
    talks.forget(f"account:{owner}")
    return Response(status_code=204)
