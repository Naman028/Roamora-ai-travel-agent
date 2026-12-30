"use client";

const channelName = "roamora-auth";
let watching: BroadcastChannel | null = null;

export function announceAuthChange(): void {
  if (typeof BroadcastChannel === "undefined") return;
  // A channel never receives its own messages, so the page that signs out is not reloaded by its own signal.
  const channel = watching ?? new BroadcastChannel(channelName);
  channel.postMessage("session-changed");
  if (channel !== watching) channel.close();
}

export function watchAuthChanges(onChange: () => void): () => void {
  const channel = typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel(channelName);
  watching = channel;
  if (channel) channel.onmessage = (event: MessageEvent<unknown>) => {
    if (event.data === "session-changed") onChange();
  };
  const onShow = (event: PageTransitionEvent) => { if (event.persisted) onChange(); };
  // The page reloads on a change and loses typed text, so a return to the tab counts only where no channel can tell.
  const onVisible = () => { if (!channel && document.visibilityState === "visible") onChange(); };
  window.addEventListener("pageshow", onShow);
  document.addEventListener("visibilitychange", onVisible);
  return () => {
    channel?.close();
    if (watching === channel) watching = null;
    window.removeEventListener("pageshow", onShow);
    document.removeEventListener("visibilitychange", onVisible);
  };
}
