import type { ReactNode } from "react";
import { MobilePanel } from "@/components/app-shell/mobile-panel";
import type { AppPanel } from "@/lib/domain/models";

export function DesktopLayout({
  activePanel,
  sidePanels,
  currentTrip,
  chat,
  savedTrips,
}: {
  activePanel: AppPanel;
  /** Phones show one panel at a time and ignore this. */
  sidePanels: boolean;
  currentTrip: ReactNode;
  chat: ReactNode;
  savedTrips: ReactNode;
}) {
  return (
    <div className={sidePanels ? "shell-grid" : "shell-grid shell-grid--chat"} data-testid="application-layout">
      <MobilePanel
        panel="current-trip"
        activePanel={activePanel}
        className="shell-slot--current"
      >
        {currentTrip}
      </MobilePanel>
      <MobilePanel
        panel="chat"
        activePanel={activePanel}
        className="shell-slot--chat"
      >
        {chat}
      </MobilePanel>
      <MobilePanel
        panel="saved-trips"
        activePanel={activePanel}
        className="shell-slot--saved"
      >
        {savedTrips}
      </MobilePanel>
    </div>
  );
}
