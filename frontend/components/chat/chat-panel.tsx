"use client";

import { ChatComposer, type ComposerTools } from "@/components/chat/chat-composer";
import { ChatHeader, type SidePanels } from "@/components/chat/chat-header";
import type { SaveTrip } from "@/components/chat/message-bubble";
import { MessageList } from "@/components/chat/message-list";
import { SuggestionChips } from "@/components/chat/suggestion-chips";
import type { ServiceStatus } from "@/features/chat/api/use-service-status";
import type { Chat } from "@/features/chat/state/use-chat";

export function ChatPanel({
  chat,
  status,
  modelChoice,
  signedIn,
  showSignIn = false,
  save = null,
  tools,
  onBuildPlan = null,
  onOpenMap = null,
  sidePanels,
  onOpenMenu,
}: {
  chat: Chat;
  status: ServiceStatus;
  modelChoice?: boolean;
  signedIn: boolean;
  showSignIn?: boolean;
  save?: SaveTrip | null;
  tools: ComposerTools;
  onBuildPlan?: (() => void) | null;
  /** Opens the map of the newest trip in the chat. */
  onOpenMap?: ((day: number) => void) | null;
  sidePanels?: SidePanels;
  onOpenMenu: () => void;
}) {
  const { error, messages, submissionStatus } = chat.state;
  return (
    <section
      className="chat-panel"
      aria-label="Roamora AI conversation"
      data-testid="chat-panel"
    >
      <ChatHeader status={status} showSignIn={showSignIn} sidePanels={sidePanels} onOpenMenu={onOpenMenu} />
      <div className="chat-panel__body">
        <MessageList messages={messages} save={save} actionsFor={(message) => ({ onAsk: chat.suggest, onOpenMap: message.id === chat.trip?.id ? onOpenMap : null })} />
      </div>
      <div className="chat-panel__footer">
        {error ? (
          <div className="chat-error" role="alert">
            <p>{error.message}</p>
            {error.fieldErrors.length > 0 ? (
              <ul>
                {error.fieldErrors.map((fieldError) => (
                  <li key={`${fieldError.field}-${fieldError.message}`}>
                    {fieldError.message}
                  </li>
                ))}
              </ul>
            ) : null}
            <div className="chat-error__actions">
              {chat.canRetry ? (
                <button type="button" onClick={chat.retry}>
                  Try again
                </button>
              ) : null}
              <button type="button" onClick={chat.dismissError}>
                Edit message
              </button>
            </div>
            {error.requestId !== "unavailable" ? (
              <details>
                <summary>Technical details</summary>
                <p>
                  Request ID:{" "}
                  <span className="request-id">{error.requestId}</span>
                </p>
              </details>
            ) : null}
          </div>
        ) : null}
        <SuggestionChips
          payload={chat.trip?.payload}
          onSelect={chat.suggest}
          onBuildPlan={onBuildPlan}
          disabled={submissionStatus === "submitting"}
        />
        <ChatComposer
          modelChoice={modelChoice}
          value={chat.draftText}
          submissionStatus={submissionStatus}
          signedIn={signedIn}
          model={chat.model}
          tools={tools}
          onModelChange={chat.setModel}
          onChange={chat.write}
          onSubmit={chat.submit}
          onCancel={chat.cancel}
        />
      </div>
    </section>
  );
}
