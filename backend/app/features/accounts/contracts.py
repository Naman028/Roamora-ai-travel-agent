from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field
from backend.app.models.chat_models import ChatResponse, ModelVariant


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class TitleInput(Contract):
    title: str = Field(min_length=1, max_length=120)


class MessageInput(Contract):
    message: str = Field(min_length=1, max_length=4000)
    model_variant: ModelVariant
    operation_id: UUID
    expected_revision: int = Field(ge=0, le=1000)


class ConversationView(Contract):
    id: UUID
    title: str
    revision: int
    created_at: datetime
    updated_at: datetime


class MessageView(Contract):
    id: UUID
    role: Literal["user", "assistant"]
    content: str
    model_variant: ModelVariant
    response: ChatResponse | None
    created_at: datetime


class ConversationDetail(ConversationView):
    messages: list[MessageView]


class ConversationList(Contract):
    items: list[ConversationView]


class MessageResult(Contract):
    conversation_revision: int
    user_message: MessageView
    assistant_message: MessageView


class TripInput(TitleInput):
    source_message_id: UUID


class VersionInput(Contract):
    source_message_id: UUID
    expected_version: int = Field(ge=1, le=100)


class TripView(Contract):
    id: UUID
    title: str
    destination: str | None = Field(default=None, description="Only in the list")
    version: int
    created_at: datetime
    updated_at: datetime


class VersionView(Contract):
    id: UUID
    version: int
    source_message_id: UUID
    snapshot: ChatResponse
    created_at: datetime


class TripDetail(TripView):
    versions: list[VersionView]


class TripList(Contract):
    items: list[TripView]
