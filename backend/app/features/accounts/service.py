from __future__ import annotations

from uuid import UUID
from datetime import timedelta
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from backend.app.models.chat_models import ChatResponse
from .auth import failure
from .contracts import ConversationDetail, ConversationList, ConversationView, MessageInput, MessageResult, MessageView, TripDetail, TripList, TripView, VersionView
from .database import transaction
from .models import Conversation, Message, Profile, Trip, TripVersion, now


def owned_conversation(session: Session, owner: UUID, conversation_id: UUID, *, lock: bool = False) -> Conversation:
    query = select(Conversation).where(Conversation.id == conversation_id, Conversation.owner_id == owner)
    if lock:
        query = query.with_for_update()
    item = session.scalar(query)
    if item is None:
        raise failure(404, "NOT_FOUND", "The conversation was not found.")
    return item


def owned_trip(session: Session, owner: UUID, trip_id: UUID, *, lock: bool = False) -> Trip:
    query = select(Trip).where(Trip.id == trip_id, Trip.owner_id == owner)
    if lock:
        query = query.with_for_update()
    item = session.scalar(query)
    if item is None:
        raise failure(404, "NOT_FOUND", "The trip was not found.")
    return item


def ensure_profile(session: Session, owner: UUID) -> None:
    # ON CONFLICT is needed for concurrent first writes; no email or auth credentials are copied.
    from sqlalchemy.dialects.postgresql import insert

    session.execute(insert(Profile).values(id=owner, created_at=now()).on_conflict_do_nothing(index_elements=[Profile.id]))


def list_conversations(owner: UUID, offset: int) -> ConversationList:
    with transaction(owner) as session:
        items = session.scalars(select(Conversation).where(Conversation.owner_id == owner).order_by(Conversation.updated_at.desc(), Conversation.id).offset(offset).limit(50))
        return ConversationList(items=[ConversationView.model_validate(item) for item in items])


def create_conversation(owner: UUID, title: str) -> ConversationView:
    with transaction(owner) as session:
        ensure_profile(session, owner)
        item = Conversation(owner_id=owner, title=title)
        session.add(item)
        session.flush()
        return ConversationView.model_validate(item)


def conversation_detail(owner: UUID, conversation_id: UUID) -> ConversationDetail:
    with transaction(owner) as session:
        item = owned_conversation(session, owner, conversation_id)
        messages = session.scalars(select(Message).where(Message.owner_id == owner, Message.conversation_id == conversation_id).order_by(Message.sequence).limit(200))
        return ConversationDetail(**ConversationView.model_validate(item).model_dump(), messages=[MessageView.model_validate(message) for message in messages])


def delete_conversation(owner: UUID, conversation_id: UUID) -> None:
    with transaction(owner) as session:
        session.delete(owned_conversation(session, owner, conversation_id, lock=True))


def existing_operation(session: Session, owner: UUID, conversation_id: UUID, command: MessageInput, revision: int) -> MessageResult | None:
    rows = list(session.scalars(select(Message).where(Message.owner_id == owner, Message.conversation_id == conversation_id, Message.operation_id == command.operation_id)))
    if not rows:
        return None
    user = next((item for item in rows if item.role == "user"), None)
    assistant = next((item for item in rows if item.role == "assistant"), None)
    if user is None or assistant is None or user.content != command.message or user.model_variant != command.model_variant:
        raise failure(409, "OPERATION_CONFLICT", "This request identifier was already used for different content.")
    return MessageResult(conversation_revision=revision, user_message=MessageView.model_validate(user), assistant_message=MessageView.model_validate(assistant))


def prepare_message(owner: UUID, conversation_id: UUID, command: MessageInput) -> MessageResult | None:
    with transaction(owner) as session:
        item = owned_conversation(session, owner, conversation_id)
        prior = existing_operation(session, owner, conversation_id, command, item.revision)
        if prior:
            return prior
        check_revision(item, command)
        return None


def check_revision(item: Conversation, command: MessageInput) -> None:
    if item.revision != command.expected_revision:
        raise failure(409, "REVISION_CONFLICT", "The conversation changed. Reload it before sending again.")
    if item.revision >= 100:
        raise failure(409, "CONVERSATION_LIMIT", "This conversation has reached its message limit. Start a new conversation.")


def save_message(owner: UUID, conversation_id: UUID, command: MessageInput, response: ChatResponse) -> MessageResult:
    if response.selected_model != command.model_variant:
        raise failure(502, "MODEL_MISMATCH", "The response did not match the selected model.")
    if len(response.model_dump_json().encode("utf-8")) > 24576:
        raise failure(502, "RESPONSE_TOO_LARGE", "The response was too large to save.")
    with transaction(owner) as session:
        item = owned_conversation(session, owner, conversation_id, lock=True)
        prior = existing_operation(session, owner, conversation_id, command, item.revision)
        if prior:
            return prior
        check_revision(item, command)
        user = Message(
            owner_id=owner,
            conversation_id=conversation_id,
            operation_id=command.operation_id,
            sequence=item.revision * 2,
            role="user",
            content=command.message,
            model_variant=command.model_variant,
            response=None,
        )
        assistant = Message(
            owner_id=owner,
            conversation_id=conversation_id,
            operation_id=command.operation_id,
            sequence=item.revision * 2 + 1,
            role="assistant",
            content=response.assistant_message,
            model_variant=command.model_variant,
            response=response.model_dump(mode="json"),
        )
        session.add_all([user, assistant])
        item.revision += 1
        item.updated_at = now()
        # Explicit timestamps retain user-before-assistant ordering, including on fast generation.
        user.created_at = now()
        assistant.created_at = user.created_at + timedelta(microseconds=1)
        session.flush()
        return MessageResult(conversation_revision=item.revision, user_message=MessageView.model_validate(user), assistant_message=MessageView.model_validate(assistant))


def snapshot_from_message(session: Session, owner: UUID, source: UUID) -> dict[str, object]:
    message = session.scalar(select(Message).where(Message.id == source, Message.owner_id == owner, Message.role == "assistant"))
    if message is None or message.response is None:
        raise failure(404, "NOT_FOUND", "The source response was not found.")
    snapshot = ChatResponse.model_validate(message.response)
    if not snapshot.dashboard_payload.itinerary:
        raise failure(409, "ITINERARY_REQUIRED", "The selected response does not contain an itinerary.")
    return snapshot.model_dump(mode="json")


def list_trips(owner: UUID, offset: int) -> TripList:
    with transaction(owner) as session:
        destination = TripVersion.snapshot["dashboard_payload"]["trip_summary"]["destination"].as_string()
        rows = session.execute(
            select(Trip, destination)
            .join(TripVersion, (TripVersion.trip_id == Trip.id) & (TripVersion.version == Trip.version))
            .where(Trip.owner_id == owner)
            .order_by(Trip.updated_at.desc(), Trip.id)
            .offset(offset)
            .limit(50)
        )
        return TripList(items=[TripView.model_validate(trip).model_copy(update={"destination": place}) for trip, place in rows])


def trip_detail(owner: UUID, trip_id: UUID) -> TripDetail:
    with transaction(owner) as session:
        trip = owned_trip(session, owner, trip_id)
        rows = session.scalars(select(TripVersion).where(TripVersion.owner_id == owner, TripVersion.trip_id == trip_id).order_by(TripVersion.version).limit(100))
        return TripDetail(**TripView.model_validate(trip).model_dump(), versions=[VersionView.model_validate(item) for item in rows])


def create_trip(owner: UUID, title: str, source: UUID) -> TripView:
    with transaction(owner) as session:
        snapshot = snapshot_from_message(session, owner, source)
        trip = Trip(owner_id=owner, title=title)
        session.add(trip)
        session.flush()
        session.add(TripVersion(owner_id=owner, trip_id=trip.id, version=1, source_message_id=source, snapshot=snapshot))
        return TripView.model_validate(trip)


def append_version(owner: UUID, trip_id: UUID, source: UUID, expected_version: int) -> VersionView:
    with transaction(owner) as session:
        trip = owned_trip(session, owner, trip_id, lock=True)
        if trip.version != expected_version:
            raise failure(409, "VERSION_CONFLICT", "The trip changed. Reload it before saving again.")
        if trip.version >= 100:
            raise failure(409, "VERSION_LIMIT", "This trip has reached its version limit.")
        snapshot = snapshot_from_message(session, owner, source)
        trip.version += 1
        trip.updated_at = now()
        version = TripVersion(owner_id=owner, trip_id=trip.id, version=trip.version, source_message_id=source, snapshot=snapshot)
        session.add(version)
        session.flush()
        return VersionView.model_validate(version)


def delete_trip(owner: UUID, trip_id: UUID) -> None:
    with transaction(owner) as session:
        session.delete(owned_trip(session, owner, trip_id, lock=True))


def delete_data(owner: UUID) -> None:
    with transaction(owner) as session:
        session.execute(delete(Profile).where(Profile.id == owner))
