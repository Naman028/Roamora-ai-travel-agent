"use client";

import { useEffect, useRef } from "react";
import { ChatEmptyState } from "@/components/chat/chat-empty-state";
import { MessageBubble, type SaveTrip } from "@/components/chat/message-bubble";
import type { AnswerActions } from "@/features/answers/answer";
import type { ChatMessage } from "@/features/chat/types/chat.types";

export function MessageList({ messages, save, actionsFor }: { messages: ChatMessage[]; save: SaveTrip | null; actionsFor: (message: ChatMessage) => AnswerActions }) {
  const list = useRef<HTMLDivElement>(null);
  const lastId = messages.at(-1)?.id;
  // Shows the start of the newest message. Moves only the chat, never the page.
  useEffect(() => {
    const scroller = list.current?.parentElement;
    const last = list.current?.lastElementChild;
    if (scroller && last) scroller.scrollTop += last.getBoundingClientRect().top - scroller.getBoundingClientRect().top - 16;
  }, [lastId]);
  return (
    <div
      ref={list}
      className="message-list"
      aria-label="Conversation"
      role="log"
      aria-live="polite"
      aria-relevant="additions"
      aria-busy={messages.some((message) => message.status === "pending" || message.status === "arriving")}
      tabIndex={0}
    >
      {messages.every((message) => message.kind === "onboarding") ? <ChatEmptyState /> : null}
      {messages.map((message) => (
        <MessageBubble key={message.id} message={message} save={save} actions={actionsFor(message)} />
      ))}
    </div>
  );
}
