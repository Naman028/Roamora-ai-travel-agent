"use client";
import { Luggage, MessageCircle } from "lucide-react";
import { SavedRow } from "@/components/saved-trips/saved-row";
import type { Account } from "@/features/account/use-account";
import { PictureCredits } from "@/features/pictures/picture-credits";
import { useArticles } from "@/features/pictures/use-pictures";
import { RichAnswer } from "@/features/answers/answer";
import { answerBlocks } from "@/features/answers/blocks";
import { PlanList } from "@/features/planner/planner";
import type { PlannerState } from "@/features/planner/use-planner";

const PAGE = 50;
export type LibraryTab = "trips" | "chats";

function Pages({ label, offset, count, busy, onPage }: { label: string; offset: number; count: number; busy: boolean; onPage: (offset: number) => void }) {
  if (offset === 0 && count < PAGE) return null;
  return <nav aria-label={label}>
    <button type="button" disabled={busy || offset === 0} onClick={() => onPage(offset - PAGE)}>Previous</button>
    <span>Page {offset / PAGE + 1}</span>
    <button type="button" disabled={busy || count < PAGE || offset >= 10000} onClick={() => onPage(offset + PAGE)}>Next</button>
  </nav>;
}

const day = (date: string) => new Date(date).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
const time = (date: string) => new Date(date).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });

function age(date: string): "Today" | "Yesterday" | "Earlier" {
  const yesterday = new Date();
  yesterday.setDate(yesterday.getDate() - 1);
  const own = new Date(date).toDateString();
  return own === new Date().toDateString() ? "Today" : own === yesterday.toDateString() ? "Yesterday" : "Earlier";
}

export function Library({ account, planner, tab, onTab, onOpenPlan, onOpenTrip, onOpenChat, onDeleteChat }: {
  account: Account; planner: PlannerState; tab: LibraryTab; onTab: (tab: LibraryTab) => void;
  onOpenPlan: (id: string) => void; onOpenTrip: (id: string) => void; onOpenChat: (id: string) => void; onDeleteChat: (id: string) => void;
}) {
  const { chats, trips, busy } = account;
  const places = [...(planner.plans ?? []).map((plan) => plan.destination), ...trips.items.flatMap((trip) => trip.destination ? [trip.destination] : [])];
  const articles = useArticles(places);
  return <div className="library">
    <div className="library__tabs" role="group" aria-label="What to show">
      <button type="button" className="plain" aria-pressed={tab === "trips"} onClick={() => onTab("trips")}>Trips</button>
      <button type="button" className="plain" aria-pressed={tab === "chats"} onClick={() => onTab("chats")}>Chats</button>
    </div>
    {tab === "trips" ? <>
      <section aria-labelledby="library-plans"><h3 id="library-plans">Day plans</h3>
        {planner.plans?.length === 0 && <p className="library__empty">No day plans yet. Start one from the menu.</p>}
        {planner.problem && <p role="alert">{planner.problem.text}</p>}
        <PlanList planner={planner} articles={articles} onOpen={onOpenPlan} />
      </section>
      <section aria-labelledby="library-trips"><h3 id="library-trips">Saved from chats</h3>
        {trips.items.length === 0 && trips.offset === 0 && <p className="library__empty">Press “Save this trip” under an answer to keep it here.</p>}
        <ul className="saved-rows">{trips.items.map((trip) => <SavedRow key={trip.id} title={trip.title} note={`${trip.destination ? `${trip.destination} · ` : ""}saved ${day(trip.updated_at)}`} tag="Draft" busy={busy}
          icon={<Luggage size={21} aria-hidden="true" />} picture={articles.get(trip.destination ?? "")?.picture} openLabel={`Open trip ${trip.title}`} deleteLabel={`Delete trip ${trip.title}`} question="Delete this trip?"
          onOpen={() => onOpenTrip(trip.id)} onDelete={() => void account.deleteTrip(trip.id)} />)}</ul>
        <Pages label="Saved trip pages" offset={trips.offset} count={trips.items.length} busy={busy} onPage={(offset) => void account.pageTrips(offset)} />
      </section>
      <PictureCredits pictures={places.flatMap((place) => { const picture = articles.get(place)?.picture; return picture ? [{ place, picture }] : []; })} />
    </> : <>
      {chats.items.length === 0 && chats.offset === 0 && <p className="library__empty">No chats yet. Your chats are saved here by themselves.</p>}
      {(["Today", "Yesterday", "Earlier"] as const).map((group) => {
        const items = chats.items.filter((chat) => age(chat.updated_at) === group);
        return items.length > 0 && <section key={group} aria-label={group}><h3>{group}</h3>
          <ul className="saved-rows">{items.map((chat) => <SavedRow key={chat.id} title={chat.title} note={group === "Earlier" ? day(chat.updated_at) : time(chat.updated_at)} busy={busy}
            icon={<MessageCircle size={20} aria-hidden="true" />} current={account.conversation?.id === chat.id} openLabel={`Open chat ${chat.title}`} deleteLabel={`Delete chat ${chat.title}`} question="Delete this chat?"
            onOpen={() => onOpenChat(chat.id)} onDelete={() => onDeleteChat(chat.id)} />)}</ul>
        </section>;
      })}
      <Pages label="Chat pages" offset={chats.offset} count={chats.items.length} busy={busy} onPage={(offset) => void account.pageChats(offset)} />
      {chats.items.length > 0 && <p className="picture-credits">Trips that you saved from a chat stay when the chat is deleted.</p>}
    </>}
  </div>;
}

/** Every saved version, newest first. `sourceId` is the trip in the open chat that can be added as a new version. */
export function SavedTrip({ account, sourceId }: { account: Account; sourceId: string | null }) {
  const { trip, busy } = account;
  if (!trip) return <p>{busy ? "Loading…" : "This trip could not be loaded."}</p>;
  const canAdd = sourceId !== null && !trip.versions.some((version) => version.source_message_id === sourceId);
  return <div className="planner">
    {canAdd && <button type="button" disabled={busy || trip.version >= 100} onClick={() => void account.addVersion(sourceId)}>Add the trip from the open chat as version {trip.version + 1}</button>}
    {trip.versions.toReversed().map((version, index) => <details key={version.id} className="planner-panel saved-version" open={index === 0}>
      <summary>Version {version.version} · {new Date(version.created_at).toLocaleString()}</summary>
      <RichAnswer text={version.snapshot.assistant_message} blocks={answerBlocks(version.snapshot.dashboard_payload)} language="en" />
    </details>)}
  </div>;
}
