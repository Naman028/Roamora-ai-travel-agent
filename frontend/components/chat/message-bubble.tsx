import { useMemo } from "react";
import { BotAvatar } from "@/components/chat/bot-avatar";
import { RichAnswer, type AnswerActions } from "@/features/answers/answer";
import { answerBlocks } from "@/features/answers/blocks";
import type { ChatStep } from "@/features/chat/contracts/chat-stream";
import type { ChatMessage } from "@/features/chat/types/chat.types";

const clock = (date: string) => new Date(date).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

/** The server names a step when its work starts. */
const STEPS: Record<ChatStep, string> = { reading: "Reading your message…", places: "Looking up places and planning…", lookup: "Looking up prices…" };

export type SaveTrip = { saved: readonly string[]; busy: boolean; onSave: (messageId: string) => void };

export function MessageBubble({ message, save, actions }: { message: ChatMessage; save: SaveTrip | null; actions?: AnswerActions }) {
  const { payload, savedId } = message;
  const blocks = useMemo(() => payload ? answerBlocks(payload) : [], [payload]);
  const isSaved = savedId !== undefined && save?.saved.includes(savedId);
  return (
    <article
      className={`message message--${message.role}${blocks.length > 0 ? " message--rich" : ""}`}
      aria-label={`${message.role === "assistant" ? "Roamora" : "You"} said`}
    >
      {message.role === "assistant" ? <BotAvatar small /> : null}
      <div className="message__bubble">
        <RichAnswer text={message.content} blocks={blocks} language={payload?.language ?? "en"} actions={actions} />
        {message.status === "arriving" ? <span className="message__meta">More is on its way…</span> : null}
        {save && savedId && payload?.itinerary?.length ? (
          <button type="button" className="button button--secondary" disabled={save.busy || isSaved} onClick={() => save.onSave(savedId)}>
            {isSaved ? "Saved to your trips" : "Save this trip"}
          </button>
        ) : null}
        {message.status === "pending" ? (
          <span className="message__meta">{message.step ? STEPS[message.step] : "Planning…"}</span>
        ) : null}
        {message.status === "failed" ? (
          <span className="message__meta">Not sent successfully</span>
        ) : null}
        {message.status === "cancelled" ? (
          <span className="message__meta">Waiting cancelled</span>
        ) : null}
        {message.status === "completed" && message.createdAt ? (
          <time className="message__meta message__time" dateTime={message.createdAt}>{clock(message.createdAt)}</time>
        ) : null}
      </div>
    </article>
  );
}
