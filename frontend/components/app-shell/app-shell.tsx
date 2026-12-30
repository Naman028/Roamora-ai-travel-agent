"use client";

import { X } from "lucide-react";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { AccountMenu } from "@/components/account/account-menu";
import { AmbientBackground } from "@/components/app-shell/ambient-background";
import { Credits } from "@/components/app-shell/credits";
import { DesktopLayout } from "@/components/app-shell/desktop-layout";
import { MobileNavigation } from "@/components/app-shell/mobile-navigation";
import { ChatPanel } from "@/components/chat/chat-panel";
import { CurrentTripCard, type CurrentTrip } from "@/components/itinerary/current-trip-card";
import { Library, SavedTrip, type LibraryTab } from "@/components/saved-trips/library";
import { SavedTripsPanel } from "@/components/saved-trips/saved-trips-panel";
import { Drawer } from "@/components/ui/drawer";
import { CONVERSATION_CHANGED, useAccount, type Account } from "@/features/account/use-account";
import { useServiceStatus, type ServiceStatus } from "@/features/chat/api/use-service-status";
import { useChat } from "@/features/chat/state/use-chat";
import { TripMap } from "@/features/map/trip-map";
import type { TripMapData } from "@/features/map/contracts";
import { planMap, useDraftMap } from "@/features/map/use-pins";
import { MAX_DAYS } from "@/features/planner/contracts";
import type { PlanStart } from "@/features/planner/plan-form";
import { Planner } from "@/features/planner/planner";
import { usePlanner } from "@/features/planner/use-planner";
import type { AppPanel } from "@/lib/domain/models";

type View = "none" | "menu" | "map" | "library" | "trip" | "planner";

export function AppShell() {
  const service = useServiceStatus();
  const account = useAccount();
  // A new key when the sign-in ends or all data is deleted: nothing private stays on the page.
  return <Home key={account.session} account={account} {...service} />;
}

function Home({ account, status, modelChoice }: { account: Account; status: ServiceStatus; modelChoice: boolean }) {
  const router = useRouter();
  const [activePanel, setActivePanel] = useState<AppPanel>("chat");
  const [sidePanels, setSidePanels] = useState(true);
  const [wanted, setView] = useState<View>("none");
  const [libraryTab, setLibraryTab] = useState<LibraryTab>("trips");
  const [mapDay, setMapDay] = useState<number | null>(null);
  const [start, setStart] = useState<PlanStart | "empty" | undefined>();
  const [preferred, setPreferred] = useState<"plan" | "chat">("chat");
  const signedIn = account.access === "signed-in";
  // Everything but the menu and the map needs an account. A drawer opened during the sign-in check appears when the check is done.
  const view = wanted !== "none" && wanted !== "map" && !signedIn ? "menu" : wanted;
  const chat = useChat(signedIn ? { send: account.send, reload: account.reload, conflictCode: CONVERSATION_CHANGED } : null);
  const planner = usePlanner(account.signedOut, signedIn);
  const close = useCallback(() => setView("none"), []);

  // The newest day plan is the current trip until another one is opened.
  const { plan, plans, busy, problem, open } = planner;
  const newest = signedIn && view !== "planner" && !plan && !busy && !problem ? plans?.[0]?.id : undefined;
  useEffect(() => { if (newest) void open(newest); }, [newest, open]);

  const draft = chat.trip?.payload;
  const shownPlan = signedIn ? plan : null;
  const trip: CurrentTrip = draft && (preferred === "chat" || !shownPlan) ? { kind: "draft", payload: draft }
    : shownPlan ? { kind: "plan", plan: shownPlan } : null;

  const draftMap = useDraftMap(trip?.kind === "draft" ? trip.payload : null);
  const map: TripMapData = trip?.kind === "plan" ? planMap(trip.plan) : draftMap;

  function showPlan() { setPreferred("plan"); setStart(undefined); setView("planner"); }
  function openPlan(id: string) { void planner.open(id).then((opened) => { if (opened) showPlan(); }); }
  function openTrip(id: string) { void account.openTrip(id).then((opened) => { if (opened) setView("trip"); }); }
  function openChat(id: string) {
    void account.openChat(id).then((messages) => {
      if (!messages) return;
      chat.show(messages); setPreferred("chat"); setActivePanel("chat"); close();
    });
  }
  function newChat() { account.newChat(); chat.show(null); setActivePanel("chat"); close(); }
  function newPlan(from?: PlanStart) {
    setStart(from ?? "empty"); setView("planner");
  }
  function planFromChat() {
    const summary = draft?.trip_summary;
    newPlan(summary?.destination ? { destination: summary.destination, days: Math.min(MAX_DAYS, Math.max(1, summary.duration_days ?? 3)) } : undefined);
  }
  function deleteChat(id: string) {
    const isOpen = account.conversation?.id === id;
    void account.deleteChat(id).then((done) => { if (done && isOpen) chat.show(null); });
  }
  const viewAll = (tab: LibraryTab = "trips") => { setLibraryTab(tab); setView("library"); };
  const collection = { onOpenPlan: openPlan, onOpenTrip: openTrip, onOpenChat: openChat, onDeleteChat: deleteChat };

  return (
    <>
      <a className="skip-link" href="#main-content">
        Skip to travel workspace
      </a>
      <AmbientBackground />
      <main id="main-content" className="app-frame">
        <DesktopLayout
          activePanel={activePanel}
          sidePanels={sidePanels}
          currentTrip={<CurrentTripCard trip={trip} map={map} onOpenMap={(day) => { setMapDay(day); setView("map"); }} signedIn={signedIn} onOpenPlan={showPlan} onNewPlan={trip?.kind === "draft" ? planFromChat : () => newPlan()} />}
          chat={
            <ChatPanel
              chat={chat}
              status={status}
              modelChoice={modelChoice}
              signedIn={signedIn}
              showSignIn={account.access === "signed-out"}
              save={signedIn ? { saved: account.savedSources, busy: account.busy, onSave: (id) => void account.saveTrip(id) } : null}
              tools={{ onNewChat: newChat, onNewPlan: () => newPlan(), onOpenSavedTrips: () => viewAll() }}
              onBuildPlan={signedIn ? planFromChat : null}
              onOpenMap={trip?.kind === "draft" && map.pins.length > 0 ? (day) => { setMapDay(map.pins.some((pin) => pin.day === day) ? day : null); setView("map"); } : null}
              sidePanels={{ open: sidePanels, onToggle: () => setSidePanels((open) => !open) }}
              onOpenMenu={() => setView("menu")}
            />
          }
          savedTrips={<SavedTripsPanel account={account} planner={planner} onViewAll={viewAll} {...collection} />}
        />
      </main>
      <Credits />
      <MobileNavigation activePanel={activePanel} onChange={setActivePanel} />

      <Drawer open={view === "menu"} onClose={close} title={signedIn ? "Menu" : "Your account"} description={signedIn ? undefined : "Sign in to save your chats and to plan trips day by day."}>
        <AccountMenu account={account} onNewChat={newChat} onNewPlan={() => newPlan()} onViewAll={() => viewAll()}
          onSignOut={() => void account.signOut().then((done) => { if (done) { router.replace("/login"); router.refresh(); } })}
          onDeleteData={() => void account.deleteData()} />
      </Drawer>
      <Drawer wide open={view === "map" && map.pins.length > 0} onClose={close} title="Map">
        <TripMap map={map} startDay={mapDay} name={trip?.kind === "plan" ? trip.plan.title : draft?.trip_summary?.destination ?? "your trip"} />
      </Drawer>
      <Drawer open={view === "library"} onClose={close} title="Saved trips and chats">
        <Library account={account} planner={planner} tab={libraryTab} onTab={setLibraryTab} {...collection} />
      </Drawer>
      <Drawer open={view === "trip"} onClose={close} title={account.trip?.title ?? "Saved trip"} description="Saved from a chat. Drafts are suggestions: check them before you book.">
        <SavedTrip account={account} sourceId={chat.trip?.savedId ?? null} />
      </Drawer>
      <Drawer wide open={view === "planner"} onClose={close} title="Day planner">
        <Planner planner={planner} start={start} onShowPlan={showPlan} onSignedOut={account.signedOut} />
      </Drawer>
      <div className="notice" role="status">
        {account.notice ? <><p>{account.notice}</p><button type="button" aria-label="Close message" onClick={account.dismissNotice}><X size={17} aria-hidden="true" /></button></> : null}
      </div>
    </>
  );
}
