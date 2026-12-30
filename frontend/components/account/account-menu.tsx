"use client";
import { CalendarPlus, FolderHeart, LogOut, MessageCirclePlus, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { DeleteButton } from "@/components/ui/delete-button";
import { profileSchema } from "@/features/account/contracts";
import { request } from "@/features/account/request";
import type { Account } from "@/features/account/use-account";
import "@/components/saved-trips/saved.css";

function Item({ Icon, title, note, busy, onClick }: { Icon: LucideIcon; title: string; note?: string; busy?: boolean; onClick: () => void }) {
  return <button type="button" className="plain" aria-label={title} disabled={busy} onClick={onClick}>
    <span className="menu__icon"><Icon size={19} aria-hidden="true" /></span><span className="menu__text">{title}{note && <span>{note}</span>}</span>
  </button>;
}

export function AccountMenu({ account, onNewChat, onNewPlan, onViewAll, onSignOut, onDeleteData }: {
  account: Account; onNewChat: () => void; onNewPlan: () => void; onViewAll: () => void; onSignOut: () => void; onDeleteData: () => void;
}) {
  const { access, busy } = account;
  const [name, setName] = useState<string | null>(null);
  useEffect(() => {
    if (access !== "signed-in") return;
    const stop = new AbortController();
    // Without a name the menu only lacks its greeting.
    request("/api/auth", profileSchema, "GET", undefined, stop.signal).then((profile) => setName(profile.name), () => undefined);
    return () => stop.abort();
  }, [access]);
  return <div className="menu">
    {name && <p className="menu__hello">Hello, {name}</p>}
    <Item Icon={MessageCirclePlus} title="New chat" note="Start with an empty page" onClick={onNewChat} />
    {access === "signed-in" ? <>
      <Item Icon={CalendarPlus} title="New day plan" note="Plan a trip day by day, with a map" onClick={onNewPlan} />
      <Item Icon={FolderHeart} title="Saved trips and chats" note="Open or delete what you saved" onClick={onViewAll} />
      <hr />
      <Item Icon={LogOut} title="Sign out" busy={busy} onClick={onSignOut} />
      <hr />
      <section className="menu__data" aria-labelledby="delete-data"><h3 id="delete-data">Delete my data</h3>
        <p>Removes all your chats, saved trips and day plans. Your sign-in account remains.</p>
        <DeleteButton label="Delete all my data" question="Delete everything for ever?" busy={busy} onDelete={onDeleteData}>Delete all my data</DeleteButton>
      </section>
    </> : access === "loading" ? <p role="status">Checking your sign-in…</p> : <Link className="button button--primary" href="/login">Sign in or register</Link>}
  </div>;
}
