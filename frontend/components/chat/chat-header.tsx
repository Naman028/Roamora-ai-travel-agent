import { MoreHorizontal, Sparkles } from "lucide-react";
import { BotAvatar } from "@/components/chat/bot-avatar";
import { ButtonLink } from "@/components/ui/button";
import { IconButton } from "@/components/ui/icon-button";
import type { ServiceStatus } from "@/features/chat/api/use-service-status";

const statusLabels: Record<ServiceStatus, string> = { checking: "Connecting", online: "Online", offline: "Offline" };

export function ChatHeader({
  status,
  showSignIn,
  onOpenMenu,
}: {
  status: ServiceStatus;
  showSignIn: boolean;
  onOpenMenu: () => void;
}) {
  return (
    <header className="chat-header">
      <div className="brand-lockup">
        <BotAvatar />
        <div>
          <div className="brand-lockup__title">
            <h1>Roamora AI</h1>
            <Sparkles size={18} aria-hidden="true" />
          </div>
          <p>Your intelligent travel companion</p>
        </div>
      </div>
      <div className="chat-header__actions">
        {showSignIn ? (
          <ButtonLink href="/login" className="chat-header__sign-in">
            Sign in
          </ButtonLink>
        ) : null}
        <span className={`status-pill status-pill--${status}`}>
          <span aria-hidden="true" />
          {statusLabels[status]}
        </span>
        <IconButton label="Menu" onClick={onOpenMenu}>
          <MoreHorizontal size={19} />
        </IconButton>
      </div>
    </header>
  );
}
