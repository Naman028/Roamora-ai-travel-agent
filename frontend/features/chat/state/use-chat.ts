"use client";
import { useReducer, useRef, useState } from "react";
import { ClientChatError, sendChatMessage } from "@/features/chat/api/send-chat-message";
import type { OnProgress } from "@/features/chat/contracts/chat-stream";
import type { ChatMessage, SavedReply } from "@/features/chat/types/chat.types";
import { DEFAULT_MODEL_VARIANT, type ModelVariant } from "@/features/model-selection/contracts/model-variant";
import { chatReducer, initialChatState } from "./chat-reducer";

/** Where the chat is kept. Without it, the chat stays in memory. */
export type ChatStore = {
  send: (id: string, message: string, model: ModelVariant, signal: AbortSignal, onProgress: OnProgress) => Promise<SavedReply>;
  reload: () => Promise<ChatMessage[]>;
  conflictCode: string;
};

const focusComposer = () => requestAnimationFrame(() => {
  // Never pull focus out of an open dialog.
  if (!document.querySelector('[aria-modal="true"]')) document.querySelector<HTMLTextAreaElement>("#travel-message")?.focus();
});

export function useChat(store: ChatStore | null) {
  const [draftText, setDraftText] = useState("");
  const [model, setModel] = useState<ModelVariant>(DEFAULT_MODEL_VARIANT);
  const [state, dispatch] = useReducer(chatReducer, initialChatState);
  const active = useRef<AbortController | null>(null);
  const cancelledDraftBlocked = useRef(false);
  /** Belongs to one chat and is never shown or stored. */
  const sessionId = useRef<string | null>(null);

  async function run(value: string, existing?: { id: string; model: ModelVariant }) {
    const message = value.trim();
    if (!message || active.current || (!existing && cancelledDraftBlocked.current)) return;
    const requestedModel = existing?.model ?? model;
    const userMessageId = existing?.id ?? crypto.randomUUID();
    const controller = new AbortController();
    // The parts and the final answer share one ID, so pictures that are already loaded stay.
    const assistant = { id: crypto.randomUUID(), role: "assistant", kind: "conversation", requestedModel } as const;
    const onProgress: OnProgress = (progress) => {
      if (controller.signal.aborted) return;
      if ("step" in progress) dispatch({ type: "progress", userMessageId, step: progress.step });
      else dispatch({ type: "part", userMessageId, assistantMessage: { ...assistant, status: "arriving", content: progress.part.assistant_message, payload: progress.part.dashboard_payload } });
    };
    active.current = controller;
    if (existing) dispatch({ type: "retry", userMessageId });
    else dispatch({ type: "submit", message: { id: userMessageId, role: "user", kind: "conversation", content: message, status: "pending", requestedModel, createdAt: new Date().toISOString() } });
    try {
      let reply: Omit<ChatMessage, "id" | "role" | "kind" | "status">;
      if (store) reply = await store.send(userMessageId, message, requestedModel, controller.signal, onProgress);
      else {
        sessionId.current ??= crypto.randomUUID();
        const result = await sendChatMessage({ message, model_variant: requestedModel, session_id: sessionId.current }, controller.signal, onProgress);
        reply = { content: result.data.assistant_message, payload: result.data.dashboard_payload, requestId: result.requestId, createdAt: new Date().toISOString() };
      }
      dispatch({ type: "succeed", userMessageId, assistantMessage: { ...reply, ...assistant, status: "completed" } });
      // Keep a next message that was typed while waiting.
      setDraftText((current) => current.trim() === message ? "" : current);
      cancelledDraftBlocked.current = false;
    } catch (error) {
      if (error instanceof ClientChatError && error.details.code === "CLIENT_CANCELLED") dispatch({ type: "cancel", userMessageId });
      else {
        const details = error instanceof ClientChatError ? error.details
          : { code: "UNEXPECTED_ERROR", message: "The chat request could not be completed.", requestId: "unavailable", retryable: true, fieldErrors: [] };
        if (store && details.code === store.conflictCode) {
          try { dispatch({ type: "load", messages: await store.reload() }); } catch { /* The error below is shown in any case. */ }
        }
        dispatch({ type: "fail", userMessageId, error: details });
      }
    } finally {
      active.current = null;
      focusComposer();
    }
  }

  const failed = state.messages.findLast((message) => message.status === "failed" && message.requestedModel !== undefined);
  return {
    state, model, setModel, draftText,
    trip: state.messages.findLast((message) => (message.payload?.itinerary?.length ?? 0) > 0) ?? null,
    canRetry: Boolean(state.error?.retryable && failed),
    write: (value: string) => { cancelledDraftBlocked.current = false; setDraftText(value); },
    suggest: (value: string) => { cancelledDraftBlocked.current = false; setDraftText(value); focusComposer(); },
    submit: () => void run(draftText),
    retry: () => { if (failed?.requestedModel) void run(failed.content, { id: failed.id, model: failed.requestedModel }); },
    cancel: () => { cancelledDraftBlocked.current = true; active.current?.abort(); },
    dismissError: () => { dispatch({ type: "dismiss-error" }); focusComposer(); },
    /** Shows a stored chat, or an empty one. */
    show: (messages: ChatMessage[] | null) => { sessionId.current = null; active.current?.abort(); dispatch(messages ? { type: "load", messages } : { type: "reset" }); },
  };
}
export type Chat = ReturnType<typeof useChat>;
