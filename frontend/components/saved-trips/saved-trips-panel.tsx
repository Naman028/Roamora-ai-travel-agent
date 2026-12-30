import { Bookmark, Compass, Landmark, Luggage, MessageCircle } from "lucide-react";
import Image from "next/image";
import type { LibraryTab } from "@/components/saved-trips/library";
import { SavedRow } from "@/components/saved-trips/saved-row";
import { Button, ButtonLink } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import type { Account } from "@/features/account/use-account";
import { PictureCredits } from "@/features/pictures/picture-credits";
import { useArticles } from "@/features/pictures/use-pictures";
import type { PlannerState } from "@/features/planner/use-planner";

const RECENT = 3;
const looks = [{ name: "violet", Icon: Landmark }, { name: "coral", Icon: Luggage }, { name: "teal", Icon: Compass }] as const;
const DAY_MS = 86_400_000;
const shortDate = (time: number) => new Date(time).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });

type Card = { id: string; title: string; updated: string; place: string | null; line: string; from: string; to: string | null; badge: string; open: () => void };

type Actions = {
  onOpenPlan: (id: string) => void; onOpenTrip: (id: string) => void; onOpenChat: (id: string) => void; onDeleteChat: (id: string) => void; onViewAll: (tab: LibraryTab) => void;
};

function cards(account: Account, planner: PlannerState, onOpenPlan: (id: string) => void, onOpenTrip: (id: string) => void): Card[] {
  const plans = (planner.plans ?? []).map((plan) => {
    const start = Date.parse(plan.start_date);
    const end = start + (plan.days - 1) * DAY_MS;
    return { id: plan.id, title: plan.title, updated: plan.updated_at, place: plan.destination, line: plan.destination, from: shortDate(start), to: shortDate(end),
      badge: `${plan.days} ${plan.days === 1 ? "day" : "days"}`, open: () => onOpenPlan(plan.id) };
  });
  const drafts = account.trips.items.map((trip) => ({ id: trip.id, title: trip.title, updated: trip.updated_at, place: trip.destination ?? null, line: trip.destination ?? "Saved from a chat",
    from: `Saved ${shortDate(Date.parse(trip.updated_at))}`, to: null, badge: "Draft", open: () => onOpenTrip(trip.id) }));
  return [...plans, ...drafts].sort((first, second) => Date.parse(second.updated) - Date.parse(first.updated)).slice(0, RECENT);
}

function Collection({ account, planner, onOpenPlan, onOpenTrip, onOpenChat, onDeleteChat, onViewAll }: Actions & { account: Account; planner: PlannerState }) {
  const trips = cards(account, planner, onOpenPlan, onOpenTrip);
  const chats = account.chats.items.slice(0, RECENT);
  const articles = useArticles(trips.map((card) => card.place));
  if (trips.length === 0 && chats.length === 0) {
    return <EmptyState icon={<Bookmark size={22} />} title="A fresh page" description="Your chats are saved here by themselves. Save a trip from an answer, or plan one day by day." />;
  }
  return (
    <>
      {trips.length === 0 ? <p className="saved-panel__none">No saved trips yet.</p> : null}
      <ul className="trip-cards">
        {trips.map((card, index) => {
          const { name, Icon } = looks[index];
          const picture = articles.get(card.place ?? "")?.picture;
          return (
            <li key={card.id}>
              <button type="button" className={`trip-card trip-card--${name}`} onClick={card.open}>
                {picture ? <Image className="trip-card__photo" src={picture.url} alt="" width={500} height={200} unoptimized /> : <span className="trip-card__art"><Icon size={40} strokeWidth={1.3} aria-hidden="true" /></span>}
                <span className="trip-card__title"><strong>{card.title}</strong>{card.line !== card.title ? <span>{card.line}</span> : null}</span>
                <span className="trip-card__badge">{card.badge}</span>
                <span className="trip-card__route"><span>{card.from}</span>{card.to ? <><i aria-hidden="true" /><span>{card.to}</span></> : null}</span>
              </button>
            </li>
          );
        })}
      </ul>
      <PictureCredits pictures={trips.flatMap(({ place }) => { const picture = place ? articles.get(place)?.picture : null; return place && picture ? [{ place, picture }] : []; })} />
      {chats.length > 0 ? (
        <>
          <div className="saved-panel__chats"><h3>Recent chats</h3><button type="button" className="panel-heading__all" onClick={() => onViewAll("chats")}>All chats</button></div>
          <ul className="saved-rows saved-rows--small">
            {chats.map((chat) => <SavedRow key={chat.id} title={chat.title} icon={<MessageCircle size={17} aria-hidden="true" />} current={account.conversation?.id === chat.id} busy={account.busy}
              deleteLabel={`Delete chat ${chat.title}`} question="Delete this chat?" onOpen={() => onOpenChat(chat.id)} onDelete={() => onDeleteChat(chat.id)} />)}
          </ul>
        </>
      ) : null}
    </>
  );
}

export function SavedTripsPanel({ account, planner, ...actions }: Actions & { account: Account; planner: PlannerState }) {
  const { access } = account;
  return (
    <aside className="side-panel saved-panel" aria-labelledby="saved-trips-title" data-testid="saved-trips-panel">
      <div className="panel-heading">
        <Bookmark size={20} aria-hidden="true" />
        <h2 id="saved-trips-title">Saved trips</h2>
        {access === "signed-in" ? <button type="button" className="panel-heading__all" onClick={() => actions.onViewAll("trips")}>View all</button> : null}
      </div>
      {access === "loading" ? <div className="skeleton saved-panel__loading" aria-hidden="true" /> : null}
      {access === "signed-in" ? <Collection account={account} planner={planner} {...actions} /> : null}
      {access === "signed-out" ? (
        <EmptyState icon={<Bookmark size={22} />} title="A fresh page" description="Chats on this page are not saved. Sign in to keep your chats and trips."
          action={<ButtonLink href="/login">Sign in or register</ButtonLink>} />
      ) : null}
      {access === "unavailable" ? (
        <EmptyState icon={<Bookmark size={22} />} title="Saved trips are not available" description="The account service does not answer. You can still chat, but nothing is saved."
          action={<Button variant="secondary" onClick={account.retry}>Try again</Button>} />
      ) : null}
    </aside>
  );
}
