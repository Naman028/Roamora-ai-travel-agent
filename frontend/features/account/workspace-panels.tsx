"use client";
import { useState } from "react";
import type { z } from "zod";
import { modelVariantSchema, type ModelVariant } from "@/features/model-selection/contracts/model-variant";
import type { conversationListSchema, tripListSchema, Conversation, Trip } from "./contracts";

function Pages({ label, offset, hasNext, busy, onPage }: { label: string; offset: number; hasNext: boolean; busy: boolean; onPage: (offset: number) => void }) {
  return <nav aria-label={label}>
    <button disabled={busy || offset === 0} onClick={() => onPage(offset - 50)}>Previous</button>
    <span>Page {offset / 50 + 1}</span>
    <button disabled={busy || !hasNext || offset >= 10000} onClick={() => onPage(offset + 50)}>Next</button>
  </nav>;
}

export function ConversationHistory({ items, offset, busy, onCreate, onOpen, onDelete, onPage }: {
  items: z.infer<typeof conversationListSchema>["items"]; offset: number; busy: boolean;
  onCreate: (title: string) => void; onOpen: (id: string) => void; onDelete: (id: string) => void; onPage: (offset: number) => void;
}) {
  const [title, setTitle] = useState("");
  return <aside>
    <h2>Conversation history</h2>
    <form onSubmit={(event) => { event.preventDefault(); onCreate(title.trim()); }}>
      <label>New conversation title<input value={title} onChange={(event) => setTitle(event.target.value)} required maxLength={120} disabled={busy} /></label>
      <button disabled={busy || !title.trim()}>Create conversation</button>
    </form>
    {items.length === 0 && !busy && <p>No conversations yet.</p>}
    <ul>{items.map((item) => <li key={item.id}>
      <button disabled={busy} onClick={() => onOpen(item.id)}>{item.title}</button>
      <button aria-label={`Delete conversation ${item.title}`} disabled={busy} onClick={() => {
        if (window.confirm("Delete this conversation? Saved trip versions remain.")) onDelete(item.id);
      }}>Delete</button>
    </li>)}</ul>
    <Pages label="Conversation pages" offset={offset} hasNext={items.length === 50} busy={busy} onPage={onPage} />
  </aside>;
}

export function ConversationPanel({ conversation, busy, pending, onGenerate, onRetry, onRefresh, onSave }: {
  conversation: Conversation | null; busy: boolean; pending: boolean;
  onGenerate: (message: string, model: ModelVariant) => void; onRetry: () => void; onRefresh: () => void; onSave: () => void;
}) {
  const [model, setModel] = useState<ModelVariant>("fine_tuned");
  const [prompt, setPrompt] = useState("");
  const hasDraft = conversation?.messages.some((message) => message.role === "assistant" && message.response);
  return <section aria-label="Conversation">
    <h2>{conversation?.title ?? "Choose a conversation"}</h2>
    {conversation && <>
      <ol className="message-list">{conversation.messages.map((message) => <li key={message.id}>
        <strong>{message.role === "user" ? "You" : `Roamora · ${message.model_variant}`}</strong>
        <p className="preserve-lines">{message.content}</p>
        {message.response && <details><summary>Stored draft details</summary><pre>{JSON.stringify(message.response.dashboard_payload, null, 2)}</pre></details>}
      </li>)}</ol>
      <form onSubmit={(event) => { event.preventDefault(); onGenerate(prompt.trim(), model); }}>
        <label>Model<select disabled={busy || pending} value={model} onChange={(event) => {
          const next = modelVariantSchema.safeParse(event.target.value);
          if (next.success) setModel(next.data);
        }}>
          <option value="fine_tuned">Fine-tuned local LLaMA</option><option value="base">Base local LLaMA</option>
        </select></label>
        <label>Travel request<textarea required maxLength={4000} value={prompt} disabled={busy || pending} onChange={(event) => setPrompt(event.target.value)} /></label>
        <button disabled={busy || pending || !prompt.trim()}>Generate and save draft</button>
      </form>
      {pending && !busy && <div>
        <p>A previous generation was not confirmed. Retrying uses the same operation ID, model and request.</p>
        <button onClick={onRetry}>Retry original operation</button><button onClick={onRefresh}>Refresh and check result</button>
      </div>}
      {hasDraft && <button disabled={busy} onClick={onSave}>Save latest response as a new trip</button>}
    </>}
  </section>;
}

export function SavedTripLibrary({ items, offset, trip, busy, canAppend, onOpen, onDelete, onAppend, onPage }: {
  items: z.infer<typeof tripListSchema>["items"]; offset: number; trip: Trip | null; busy: boolean; canAppend: boolean;
  onOpen: (id: string) => void; onDelete: (id: string) => void; onAppend: () => void; onPage: (offset: number) => void;
}) {
  return <section>
    <h2>Saved trips</h2>
    {items.length === 0 && !busy && <p>No saved trips yet.</p>}
    <ul>{items.map((item) => <li key={item.id}>
      <button disabled={busy} onClick={() => onOpen(item.id)}>{item.title} · v{item.version}</button>
      <button disabled={busy} aria-label={`Delete trip ${item.title}`} onClick={() => {
        if (window.confirm("Permanently delete this trip and every saved version?")) onDelete(item.id);
      }}>Delete</button>
    </li>)}</ul>
    <Pages label="Saved trip pages" offset={offset} hasNext={items.length === 50} busy={busy} onPage={onPage} />
    {trip && <article>
      <h3>{trip.title}</h3>
      {canAppend && <button disabled={busy || trip.version >= 100} onClick={onAppend}>Append latest response as version {trip.version + 1}</button>}
      {trip.versions.map((version) => <details key={version.id}>
        <summary>Version {version.version} · {new Date(version.created_at).toLocaleString()} · {version.snapshot.selected_model}</summary>
        <p className="preserve-lines">{version.snapshot.assistant_message}</p>
        <pre>{JSON.stringify(version.snapshot.dashboard_payload, null, 2)}</pre>
      </details>)}
    </article>}
  </section>;
}
