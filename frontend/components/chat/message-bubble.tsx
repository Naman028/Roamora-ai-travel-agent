import { BotAvatar } from "@/components/chat/bot-avatar";
import { ItineraryDraft } from "@/components/chat/itinerary-draft";
import type { ChatMessage } from "@/features/chat/types/chat.types";

const clock = (date: string) => new Date(date).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

export type SaveTrip = { saved: readonly string[]; busy: boolean; onSave: (messageId: string) => void };

export function MessageBubble({ message, save }: { message: ChatMessage; save: SaveTrip | null }) {
  const { payload, savedId } = message;
  const isSaved = savedId !== undefined && save?.saved.includes(savedId);
  return (
    <article
      className={`message message--${message.role}`}
      aria-label={`${message.role === "assistant" ? "Roamora" : "You"} said`}
    >
      {message.role === "assistant" ? <BotAvatar small /> : null}
      <div className="message__bubble">
        <p>{message.content}</p>
        {payload ? <ItineraryDraft payload={payload} /> : null}
        {save && savedId && payload?.itinerary?.length ? (
          <button type="button" className="button button--secondary" disabled={save.busy || isSaved} onClick={() => save.onSave(savedId)}>
            {isSaved ? "Saved to your trips" : "Save this trip"}
          </button>
        ) : null}
        {message.status === "pending" ? (
          <span className="message__meta">Planning…</span>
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
