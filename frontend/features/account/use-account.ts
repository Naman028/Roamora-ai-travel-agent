"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { z } from "zod";
import { ClientChatError, waitingCancelled } from "@/features/chat/api/send-chat-message";
import type { OnProgress } from "@/features/chat/contracts/chat-stream";
import type { ChatMessage, SavedReply } from "@/features/chat/types/chat.types";
import type { ModelVariant } from "@/features/model-selection/contracts/model-variant";
import { announceAuthChange, watchAuthChanges } from "./auth-events";
import {
  conversationDetailSchema, conversationListSchema, conversationSchema, messageResultSchema, tripDetailSchema, tripListSchema, tripSchema, versionSchema,
  type Conversation, type ConversationSummary, type MessageInput, type Trip, type TripSummary,
} from "./contracts";
import { request, requestParts, WorkspaceError } from "./request";

export type Access = "loading" | "signed-in" | "signed-out" | "unavailable";
export const CONVERSATION_CHANGED = "CONVERSATION_CHANGED";
const CONVERSATION_LIMIT = 100;
const empty = z.null();
const chatsPath = "/api/account/conversations";
const tripsPath = "/api/account/trips";
const UNCONFIRMED = "The operation could not be confirmed. Reload the page to check what is saved before you try again.";

/** The first line of the first message, cut without splitting a character. */
export function chatTitle(message: string): string {
  const letters = Array.from(message.trim().split("\n")[0]);
  return letters.length > 60 ? `${letters.slice(0, 59).join("").trimEnd()}…` : letters.join("");
}

function shown(conversation: Conversation): ChatMessage[] {
  return conversation.messages.map((message) => ({
    id: message.id, role: message.role, kind: "conversation", content: message.content, status: "completed", createdAt: message.created_at,
    ...(message.response ? { payload: message.response.dashboard_payload, savedId: message.id } : {}),
  }));
}

function chatError(code: string, message: string, retryable: boolean, status: number | null) {
  return new ClientChatError({ code, message, requestId: "unavailable", retryable, fieldErrors: [] }, status);
}

export function useAccount() {
  const [access, setAccess] = useState<Access>("loading");
  const [attempt, setAttempt] = useState(0);
  const [chats, setChats] = useState<{ items: ConversationSummary[]; offset: number }>({ items: [], offset: 0 });
  const [trips, setTrips] = useState<{ items: TripSummary[]; offset: number }>({ items: [], offset: 0 });
  const [trip, setTrip] = useState<Trip | null>(null);
  const [conversation, setConversation] = useState<ConversationSummary | null>(null);
  const [savedSources, setSavedSources] = useState<readonly string[]>([]);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [session, setSession] = useState(0);
  // The state above is one render late for a double click; this flag is not.
  const running = useRef(false);
  /** The chat that messages go to, also while a send is running that began before this chat existed. */
  const openId = useRef<string | null>(null);
  /** Kept until the answer is confirmed, so that a retry repeats the same operation and is saved only once. */
  const pending = useRef<{ conversationId: string; input: MessageInput } | null>(null);

  const clear = useCallback(() => {
    setChats({ items: [], offset: 0 }); setTrips({ items: [], offset: 0 }); setTrip(null); setConversation(null); setSavedSources([]);
    pending.current = null; openId.current = null; setSession((current) => current + 1);
  }, []);
  const signedOut = useCallback(() => { clear(); setAccess("signed-out"); setNotice("You are signed out. Sign in to open your saved chats and trips."); }, [clear]);

  useEffect(() => watchAuthChanges(() => {
    clear(); setAccess("loading");
    // A full reload discards in-flight callbacks belonging to the previous identity.
    window.location.reload();
  }), [clear]);

  const refresh = useCallback(async () => {
    const [history, saved] = await Promise.all([request(chatsPath, conversationListSchema), request(tripsPath, tripListSchema)]);
    setChats({ items: history.items, offset: 0 }); setTrips({ items: saved.items, offset: 0 });
  }, []);
  useEffect(() => {
    let active = true;
    Promise.all([request(chatsPath, conversationListSchema), request(tripsPath, tripListSchema)]).then(([history, saved]) => {
      if (!active) return;
      setChats({ items: history.items, offset: 0 }); setTrips({ items: saved.items, offset: 0 }); setAccess("signed-in");
    }).catch((error: unknown) => {
      if (active) setAccess(error instanceof WorkspaceError && error.status === 401 ? "signed-out" : "unavailable");
    });
    return () => { active = false; };
  }, [attempt]);

  async function run(work: () => Promise<string>): Promise<boolean> {
    if (running.current || access !== "signed-in") return false;
    running.current = true; setBusy(true); setNotice("");
    try {
      const done = await work();
      setNotice(done);
      // Good news closes by itself; problems stay until they are read.
      setTimeout(() => setNotice((current) => current === done ? "" : current), 6000);
      return true;
    }
    catch (error) {
      if (error instanceof WorkspaceError && error.status === 401) signedOut();
      else if (error instanceof WorkspaceError && error.status === 409) setNotice("This chat or trip changed in the meantime. Open it again before you change it.");
      else if (error instanceof WorkspaceError && error.status === 404) setNotice("This was not found. It may have been deleted.");
      else setNotice(UNCONFIRMED);
      return false;
    } finally { running.current = false; setBusy(false); }
  }

  async function loadConversation(id: string): Promise<ChatMessage[]> {
    const detail = await request(`${chatsPath}/${id}`, conversationDetailSchema);
    setConversation(detail); pending.current = null; openId.current = id;
    return shown(detail);
  }

  async function send(id: string, message: string, model: ModelVariant, signal: AbortSignal, onProgress?: OnProgress): Promise<SavedReply> {
    try {
      if (pending.current?.input.operation_id !== id) {
        if (conversation && conversation.revision >= CONVERSATION_LIMIT) throw chatError("CONVERSATION_LIMIT", "This chat is full. Start a new chat.", false, null);
        const target = conversation ?? await request(chatsPath, conversationSchema, "POST", { title: chatTitle(message) }, signal);
        setConversation(target); openId.current = target.id;
        pending.current = { conversationId: target.id, input: { message, model_variant: model, operation_id: id, expected_revision: target.revision } };
      }
      const { conversationId, input } = pending.current;
      const result = await requestParts(`${chatsPath}/${conversationId}/messages`, messageResultSchema, input, signal, onProgress);
      const { assistant_message: answer } = result;
      if (signal.aborted) throw waitingCancelled();
      if (answer.model_variant !== input.model_variant || answer.response?.selected_model !== input.model_variant) throw new WorkspaceError(502);
      pending.current = null;
      setConversation((current) => current?.id === conversationId ? { ...current, revision: result.conversation_revision } : current);
      // The answer is saved already; a list that cannot be refreshed must not turn it into an error.
      void refresh().catch(() => undefined);
      return { content: answer.content, payload: answer.response.dashboard_payload, savedId: answer.id, createdAt: answer.created_at };
    } catch (error) {
      if (signal.aborted) throw waitingCancelled();
      if (error instanceof ClientChatError) throw error;
      const status = error instanceof WorkspaceError ? error.status : null;
      if (status === 401) { signedOut(); throw chatError("AUTH_REQUIRED", "Your sign-in has ended. Sign in again to save this chat.", false, status); }
      if (status === 409) throw chatError(CONVERSATION_CHANGED, "This chat changed in the meantime, so it was loaded again. Your message is still in the box.", false, status);
      if (status === 404) throw chatError("NOT_FOUND", "This chat was not found. It may have been deleted. Start a new chat.", false, status);
      if (status === 429) throw chatError("RATE_LIMITED", "Too many requests. Wait a moment and try again.", true, status);
      if (status === 422 || status === 413) throw chatError("NOT_ACCEPTED", "This message was not accepted. Change it and try again.", false, status);
      throw chatError("UNCONFIRMED", "It is not certain that the answer was saved. Trying again is safe: it is saved only once.", true, status);
    }
  }

  return {
    access, session, chats, trips, trip, conversation, savedSources, busy, notice, run, signedOut, send,
    dismissNotice: () => setNotice(""),
    retry: () => { setAccess("loading"); setAttempt((current) => current + 1); },
    newChat: () => { setConversation(null); pending.current = null; openId.current = null; },
    reload: () => openId.current ? loadConversation(openId.current) : Promise.resolve([]),
    openChat: async (id: string) => {
      let messages: ChatMessage[] | null = null;
      await run(async () => { messages = await loadConversation(id); return ""; });
      return messages;
    },
    deleteChat: (id: string) => run(async () => {
      await request(`${chatsPath}/${id}`, empty, "DELETE");
      if (conversation?.id === id) { setConversation(null); pending.current = null; openId.current = null; }
      await refresh(); return "Chat deleted.";
    }),
    pageChats: (offset: number) => run(async () => { setChats({ items: (await request(`${chatsPath}?offset=${offset}`, conversationListSchema)).items, offset }); return ""; }),
    openTrip: (id: string) => run(async () => { setTrip(await request(`${tripsPath}/${id}`, tripDetailSchema)); return ""; }),
    saveTrip: (sourceId: string) => run(async () => {
      await request(tripsPath, tripSchema, "POST", { title: conversation?.title ?? "Trip draft", source_message_id: sourceId });
      setSavedSources((current) => [...current, sourceId]);
      await refresh(); return "Trip draft saved.";
    }),
    addVersion: (sourceId: string) => run(async () => {
      if (!trip) return "";
      await request(`${tripsPath}/${trip.id}/versions`, versionSchema, "POST", { source_message_id: sourceId, expected_version: trip.version });
      setTrip(await request(`${tripsPath}/${trip.id}`, tripDetailSchema)); await refresh(); return "New version saved.";
    }),
    deleteTrip: (id: string) => run(async () => {
      await request(`${tripsPath}/${id}`, empty, "DELETE");
      if (trip?.id === id) setTrip(null);
      await refresh(); return "Trip deleted.";
    }),
    pageTrips: (offset: number) => run(async () => { setTrips({ items: (await request(`${tripsPath}?offset=${offset}`, tripListSchema)).items, offset }); return ""; }),
    signOut: () => run(async () => { await request("/api/auth", empty, "DELETE"); announceAuthChange(); clear(); setAccess("signed-out"); return ""; }),
    deleteData: () => run(async () => { await request("/api/account/data", empty, "DELETE"); clear(); return "All your chats, saved trips and day plans are deleted."; }),
  };
}
export type Account = ReturnType<typeof useAccount>;
