"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { z } from "zod";
import { conversationDetailSchema, conversationListSchema, conversationSchema, messageResultSchema, tripDetailSchema, tripListSchema, tripSchema, versionSchema, type Conversation, type Trip, messageInput } from "./contracts";
import type { ModelVariant } from "@/features/model-selection/contracts/model-variant";
import { Credits } from "@/components/app-shell/credits";
import { ConversationHistory, ConversationPanel, SavedTripLibrary } from "./workspace-panels";
import { announceAuthChange, watchAuthChanges } from "./auth-events";
import { request, WorkspaceError } from "./request";
import { Planner } from "@/features/planner/planner";

const empty = z.null();
type PendingGeneration = { conversationId: string; input: z.infer<typeof messageInput> };

export function Workspace() {
  const router = useRouter();
  const [conversations, setConversations] = useState<z.infer<typeof conversationListSchema>["items"]>([]);
  const [trips, setTrips] = useState<z.infer<typeof tripListSchema>["items"]>([]);
  const [conversation, setConversation] = useState<Conversation | null>(null);
  const [trip, setTrip] = useState<Trip | null>(null);
  const [pending, setPending] = useState<PendingGeneration | null>(null);
  const [busy, setBusy] = useState(true);
  const [status, setStatus] = useState("Loading your workspace…");
  const [historyOffset, setHistoryOffset] = useState(0);
  const [tripOffset, setTripOffset] = useState(0);
  const [access, setAccess] = useState<"loading" | "authenticated" | "unauthenticated" | "unavailable">("loading");
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [plannerKey, setPlannerKey] = useState(0);

  const clearPrivateState = useCallback(() => {
    setConversations([]); setTrips([]); setConversation(null); setTrip(null); setPending(null);
  }, []);
  useEffect(() => watchAuthChanges(() => {
    clearPrivateState(); setAccess("loading");
    // A full reload discards in-flight callbacks belonging to the previous identity.
    window.location.reload();
  }), [clearPrivateState]);
  async function refreshLists() {
    const [history, saved] = await Promise.all([
      request("/api/account/conversations", conversationListSchema), request("/api/account/trips", tripListSchema),
    ]);
    setConversations(history.items); setTrips(saved.items); setHistoryOffset(0); setTripOffset(0);
  }
  const failure = useCallback((error: unknown) => {
    if (error instanceof WorkspaceError && error.status === 401) {
      setAccess("unauthenticated"); clearPrivateState(); setStatus("Sign in to open your private workspace.");
    } else if (error instanceof WorkspaceError && error.status === 409) {
      setPending(null); setStatus("This conversation or trip changed. Reopen it before making another change.");
    } else {
      setAccess((current) => current === "authenticated" ? current : "unavailable");
      setStatus("The operation could not be confirmed. Refresh to check saved state before retrying. No automatic retry was made.");
    }
  }, [clearPrivateState]);
  useEffect(() => {
    let active = true;
    Promise.all([
      request("/api/account/conversations", conversationListSchema), request("/api/account/trips", tripListSchema),
    ]).then(([history, saved]) => {
      if (active) { setConversations(history.items); setTrips(saved.items); setAccess("authenticated"); setStatus(""); }
    }).catch((error: unknown) => { if (active) failure(error); })
      .finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [failure, loadAttempt]);
  async function action(work: () => Promise<void>) {
    if (busy || access !== "authenticated") return;
    setBusy(true); setStatus("");
    try { await work(); } catch (error) { failure(error); } finally { setBusy(false); }
  }
  async function generate(operation: PendingGeneration) {
    const result = await request(`/api/account/conversations/${operation.conversationId}/messages`, messageResultSchema, "POST", operation.input);
    if (result.assistant_message.model_variant !== operation.input.model_variant || result.assistant_message.response?.selected_model !== operation.input.model_variant) throw new WorkspaceError(502);
    setPending(null);
    setConversation(await request(`/api/account/conversations/${operation.conversationId}`, conversationDetailSchema));
    await refreshLists(); setStatus("Draft generated and conversation saved.");
  }
  function submit(message: string, model: ModelVariant) {
    if (!conversation || busy) return;
    const operation = { conversationId: conversation.id, input: { message, model_variant: model, operation_id: crypto.randomUUID(), expected_revision: conversation.revision } };
    setPending(operation); void action(() => generate(operation));
  }
  const latestAssistant = conversation?.messages.filter((message) => message.role === "assistant" && message.response).at(-1);

  return <main className="account-page workspace-page">
    <header className="account-toolbar">
      <Link href="/">← Roamora</Link><h1>Your travel workspace</h1>
      {access === "authenticated" && <button disabled={busy} onClick={() => void action(async () => {
        await request("/api/auth", empty, "DELETE"); announceAuthChange(); clearPrivateState(); setAccess("unauthenticated"); router.replace("/login"); router.refresh();
      })}>Sign out</button>}
    </header>
    <p>Saved trip drafts are AI suggestions. Verify prices, availability, routes and travel requirements before booking. Restored messages are for reference; include complete details in every new request.</p>
    <p role="status">{status}</p>
    {access === "unauthenticated" && <Link className="account-link" href="/login">Sign in or register</Link>}
    {access === "unavailable" && <div>
      <p>The account service is unavailable. Your identity and saved workspace have not been verified.</p>
      <Link className="account-link" href="/login">Sign in or register</Link>
      <button onClick={() => { setAccess("loading"); setBusy(true); setStatus("Loading your workspace…"); setLoadAttempt((attempt) => attempt + 1); }}>Retry loading workspace</button>
    </div>}
    {access === "authenticated" && <>
      <nav aria-label="Workspace sections" className="account-toolbar">
        <a className="account-link" href="#day-plans">Day plans</a><a className="account-link" href="#conversations">Conversations</a><a className="account-link" href="#saved-trips">Saved trips</a>
      </nav>
      <Planner key={plannerKey} onSignedOut={() => failure(new WorkspaceError(401))} />
      <div className="workspace-grid" id="conversations">
        <ConversationHistory items={conversations} offset={historyOffset} busy={busy}
          onCreate={(title) => void action(async () => {
            const created = await request("/api/account/conversations", conversationSchema, "POST", { title });
            setConversation({ ...created, messages: [] }); setPending(null); await refreshLists();
          })}
          onOpen={(id) => void action(async () => {
            setConversation(await request(`/api/account/conversations/${id}`, conversationDetailSchema)); setPending(null);
          })}
          onDelete={(id) => void action(async () => {
            await request(`/api/account/conversations/${id}`, empty, "DELETE");
            if (conversation?.id === id) { setConversation(null); setPending(null); }
            await refreshLists();
          })}
          onPage={(offset) => void action(async () => {
            const page = await request(`/api/account/conversations?offset=${offset}`, conversationListSchema);
            setConversations(page.items); setHistoryOffset(offset);
          })} />
        <ConversationPanel key={conversation?.id ?? "empty"} conversation={conversation} busy={busy} pending={pending !== null}
          onGenerate={submit}
          onRetry={() => { if (pending) void action(() => generate(pending)); }}
          onRefresh={() => { if (conversation) void action(async () => {
            setConversation(await request(`/api/account/conversations/${conversation.id}`, conversationDetailSchema)); setPending(null);
            setStatus("Conversation refreshed. Check for your previous result before submitting again.");
          }); }}
          onSave={() => { if (conversation && latestAssistant) void action(async () => {
            const saved = await request("/api/account/trips", tripSchema, "POST", { title: conversation.title, source_message_id: latestAssistant.id });
            setTrip(await request(`/api/account/trips/${saved.id}`, tripDetailSchema));
            await refreshLists(); setStatus("Trip draft saved as version 1.");
          }); }} />
      </div>
      <div id="saved-trips"><SavedTripLibrary items={trips} offset={tripOffset} trip={trip} busy={busy} canAppend={Boolean(latestAssistant)}
        onOpen={(id) => void action(async () => setTrip(await request(`/api/account/trips/${id}`, tripDetailSchema)))}
        onDelete={(id) => void action(async () => {
          await request(`/api/account/trips/${id}`, empty, "DELETE"); if (trip?.id === id) setTrip(null); await refreshLists();
        })}
        onAppend={() => { if (trip && latestAssistant) void action(async () => {
          await request(`/api/account/trips/${trip.id}/versions`, versionSchema, "POST", { source_message_id: latestAssistant.id, expected_version: trip.version });
          setTrip(await request(`/api/account/trips/${trip.id}`, tripDetailSchema)); await refreshLists(); setStatus("New immutable trip version saved.");
        }); }}
        onPage={(offset) => void action(async () => {
          const page = await request(`/api/account/trips?offset=${offset}`, tripListSchema); setTrips(page.items); setTripOffset(offset);
        })} /></div>
      <section>
        <h2>Delete workspace data</h2><p>This removes all your conversations, saved trips and day plans. Your sign-in account remains.</p>
        <button disabled={busy} onClick={() => {
          if (window.confirm("Permanently delete ALL your Roamora conversations, saved trip versions and day plans?")) void action(async () => {
            await request("/api/account/data", empty, "DELETE"); clearPrivateState(); setPlannerKey((key) => key + 1); await refreshLists(); setStatus("Workspace data deleted.");
          });
        }}>Delete all workspace data</button>
      </section>
    </>}
    <Credits />
  </main>;
}
