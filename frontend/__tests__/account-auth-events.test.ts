import { afterEach, describe, expect, it, vi } from "vitest";
import { announceAuthChange, watchAuthChanges } from "@/features/account/auth-events";

class Channel {
  static instances: Channel[] = [];
  onmessage: ((event: { data: unknown }) => void) | null = null;
  postMessage = vi.fn();
  close = vi.fn();
  constructor(readonly name: string) { Channel.instances.push(this); }
}

describe("identity boundary changes", () => {
  afterEach(() => { vi.unstubAllGlobals(); Channel.instances = []; });

  it("broadcasts only a content-free change signal and closes the sender", () => {
    vi.stubGlobal("BroadcastChannel", Channel);
    announceAuthChange();
    const channel = Channel.instances[0];
    expect(channel?.name).toBe("roamora-auth");
    expect(channel?.postMessage).toHaveBeenCalledWith("session-changed");
    expect(channel?.close).toHaveBeenCalledOnce();
  });

  it("sends through the channel of its own page, which does not receive it", () => {
    vi.stubGlobal("BroadcastChannel", Channel);
    const stop = watchAuthChanges(vi.fn());
    announceAuthChange();
    expect(Channel.instances).toHaveLength(1);
    expect(Channel.instances[0].postMessage).toHaveBeenCalledWith("session-changed");
    expect(Channel.instances[0].close).not.toHaveBeenCalled();
    stop();
    announceAuthChange();
    expect(Channel.instances).toHaveLength(2);
  });

  it("ignores unrelated channel messages and stops listening on unmount", () => {
    vi.stubGlobal("BroadcastChannel", Channel);
    const changed = vi.fn();
    const stop = watchAuthChanges(changed);
    const channel = Channel.instances[0];
    channel?.onmessage?.({ data: { token: "untrusted" } });
    expect(changed).not.toHaveBeenCalled();
    channel?.onmessage?.({ data: "session-changed" });
    expect(changed).toHaveBeenCalledOnce();
    stop();
    expect(channel?.close).toHaveBeenCalledOnce();
    window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));
    expect(changed).toHaveBeenCalledOnce();
  });

  it.each([[Channel, 0], [undefined, 1]])("reloads on return to the tab only without a channel", (channel, calls) => {
    vi.stubGlobal("BroadcastChannel", channel);
    const changed = vi.fn();
    const stop = watchAuthChanges(changed);
    document.dispatchEvent(new Event("visibilitychange"));
    expect(changed).toHaveBeenCalledTimes(calls);
    stop();
  });

  it("revalidates pages restored from browser history", () => {
    vi.stubGlobal("BroadcastChannel", Channel);
    const changed = vi.fn();
    const stop = watchAuthChanges(changed);
    window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));
    expect(changed).toHaveBeenCalledOnce();
    stop();
  });
});
