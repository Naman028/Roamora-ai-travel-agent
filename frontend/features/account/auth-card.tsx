import Link from "next/link";
import type { ReactNode } from "react";
import { AmbientBackground } from "@/components/app-shell/ambient-background";
import { BotAvatar } from "@/components/chat/bot-avatar";

/** The frame of every page about signing in. `problem` is read out as soon as it appears. */
export function AuthCard({ title, intro, problem, wide = false, children }: { title: string; intro?: ReactNode; problem?: string; wide?: boolean; children: ReactNode }) {
  return <main className="login-page">
    <AmbientBackground />
    <div className={wide ? "login-card login-card--wide account-ui" : "login-card account-ui"}>
      <BotAvatar />
      <p className="login-card__brand">Roamora AI</p>
      <h1>{title}</h1>
      <div role="status">{intro && <p>{intro}</p>}</div>
      <div role="alert">{problem && <p className="login-card__problem">{problem}</p>}</div>
      {children}
      <Link href="/">Continue without an account</Link><br />
      <Link href="/privacy">Privacy</Link>
    </div>
  </main>;
}
