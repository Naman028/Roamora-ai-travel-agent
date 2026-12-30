"use client";

import { Bookmark, CalendarDays, Plus, Send, X } from "lucide-react";
import {
  useRef,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import { IconButton } from "@/components/ui/icon-button";
import { CHAT_MESSAGE_MAX_LENGTH } from "@/features/chat/contracts/chat-contracts";
import type { ChatState } from "@/features/chat/types/chat.types";
import { ModelSelector } from "@/features/model-selection/components/model-selector";
import type { ModelVariant } from "@/features/model-selection/contracts/model-variant";

/** Always visible: it must not depend on recognising a message. */
export const SAFETY_LINE = "In danger? Call the local emergency number now. Roamora cannot call for help.";
export const MAX_MESSAGE_LENGTH = CHAT_MESSAGE_MAX_LENGTH;

export type ComposerTools = { onNewChat: () => void; onNewPlan: () => void; onOpenSavedTrips: () => void };

export function ChatComposer({
  value,
  submissionStatus,
  signedIn,
  modelChoice = true,
  model,
  tools,
  onModelChange,
  onChange,
  onSubmit,
  onCancel,
}: {
  value: string;
  submissionStatus: ChatState["submissionStatus"];
  signedIn: boolean;
  modelChoice?: boolean;
  model: ModelVariant;
  tools: ComposerTools;
  onModelChange: (model: ModelVariant) => void;
  onChange: (value: string) => void;
  onSubmit: () => void;
  onCancel: () => void;
}) {
  const formRef = useRef<HTMLFormElement>(null);
  const isSubmitting = submissionStatus === "submitting";

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (value.trim() && !isSubmitting) {
      onSubmit();
    }
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    // While an input method is composing, Enter confirms the characters.
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      formRef.current?.requestSubmit();
    }
  }

  return (
    <form
      ref={formRef}
      className="composer"
      onSubmit={handleSubmit}
      aria-label="Travel planning composer"
    >
      <label className="sr-only" htmlFor="travel-message">
        Ask Roamora about your travel idea
      </label>
      <textarea
        id="travel-message"
        name="message"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={handleKeyDown}
        maxLength={MAX_MESSAGE_LENGTH}
        rows={1}
        placeholder="Ask anything about travel…"
        aria-describedby="composer-help composer-count composer-status"
      />
      <div className="composer__toolbar">
        <div className="composer__tools">
          <IconButton label="Start a new chat" className="composer__new" onClick={tools.onNewChat}>
            <Plus size={20} />
          </IconButton>
          <IconButton label="Plan a trip day by day" onClick={tools.onNewPlan}>
            <CalendarDays size={19} />
          </IconButton>
          <IconButton label="Show saved chats and trips" onClick={tools.onOpenSavedTrips}>
            <Bookmark size={19} />
          </IconButton>
          {modelChoice ? <ModelSelector value={model} onChange={onModelChange} /> : null}
          <span id="composer-count" className="composer__count">
            {value.length.toLocaleString()} /{" "}
            {MAX_MESSAGE_LENGTH.toLocaleString()}
          </span>
        </div>
        {isSubmitting ? (
          <button
            type="button"
            className="composer__send composer__cancel"
            onClick={onCancel}
            aria-label="Cancel travel request"
          >
            <X size={20} aria-hidden="true" />
          </button>
        ) : (
          <button
            type="submit"
            className="composer__send"
            disabled={!value.trim()}
            aria-label="Send travel idea"
          >
            <Send size={21} aria-hidden="true" />
          </button>
        )}
      </div>
      <p id="composer-help" className="visually-hidden">
        Enter to send · Shift+Enter for a new line
      </p>
      <p className="composer__status">{SAFETY_LINE}</p>
      <p
        id="composer-status"
        className={submissionStatus === "submitting" || submissionStatus === "cancelled" ? "composer__status" : "composer__status composer__status--idle"}
        role="status"
        aria-live="polite"
      >
        {submissionStatus === "submitting"
          ? "Roamora is planning. You can cancel waiting."
          : submissionStatus === "cancelled"
            ? "You stopped waiting. Backend work may still continue."
            : signedIn
              ? "This chat is saved in your account. Name the place and dates in every request."
              : "This conversation is kept only in memory and clears on refresh. Sign in to save it."}
      </p>
    </form>
  );
}
