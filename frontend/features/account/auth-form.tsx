"use client";
import { MailCheck } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { z } from "zod";
import { AmbientBackground } from "@/components/app-shell/ambient-background";
import { BotAvatar } from "@/components/chat/bot-avatar";
import { announceAuthChange } from "./auth-events";
import { Field } from "./form-field";
import { PASSWORD_MAX } from "./password";
import { RegisterForm, type Registration } from "./register-form";

const resultSchema = z.object({ confirmation_required: z.boolean() }).strict();
type Input = { action: "login"; email: string; password: string } | ({ action: "register" } & Registration);

export function AuthForm() {
  const router = useRouter();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [sentTo, setSentTo] = useState<string | null>(null);
  const change = (next: "login" | "register") => { setMode(next); setProblem(""); setSentTo(null); };

  async function send(input: Input) {
    setBusy(true); setProblem("");
    try {
      const response = await fetch("/api/auth", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input), cache: "no-store", signal: AbortSignal.timeout(20000) });
      if (response.status === 429) { setProblem("Too many attempts for this email address. Please wait ten minutes."); return; }
      if (response.status >= 500) throw new Error("unavailable");
      if (!response.ok) {
        // Never says whether the email address is registered.
        setProblem(input.action === "login" ? "Email or password is not correct, or the email is not confirmed yet."
          : response.status === 422 ? "This password is too easy to guess. Choose another one." : "The account could not be created. Check your details, or sign in if you already have an account.");
        return;
      }
      const result = resultSchema.parse(await response.json());
      if (result.confirmation_required) setSentTo(input.email);
      else { announceAuthChange(); router.replace("/"); router.refresh(); }
    } catch { setProblem("The account service does not answer. Please try again later."); }
    finally { setBusy(false); }
  }
  function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    void send({ action: "login", email: String(values.get("email")).trim(), password: String(values.get("password")) });
  }

  return <main className="login-page">
    <AmbientBackground />
    <div className={mode === "register" ? "login-card login-card--wide account-ui" : "login-card account-ui"}>
      <BotAvatar />
      <p className="login-card__brand">Roamora AI</p>
      <h1>{sentTo ? "Check your inbox" : mode === "login" ? "Welcome back" : "Create your account"}</h1>
      <div role="status">{sentTo && <p><MailCheck size={30} aria-hidden="true" /><br />If <strong>{sentTo}</strong> can be registered, a confirmation link is on its way. Open it to finish, then sign in.</p>}</div>
      {!sentTo && <>
        <p>{mode === "login" ? "Sign in to save your chats and trips, and to plan day by day." : "Save your chats and trips, and plan day by day."}</p>
        <div role="alert">{problem && <p className="login-card__problem">{problem}</p>}</div>
        {mode === "register" ? <RegisterForm busy={busy} onSubmit={(registration) => void send({ action: "register", ...registration })} />
          : <form method="post" onSubmit={signIn}>
            <Field label="Email" name="email" type="email" autoComplete="email" maxLength={254} required disabled={busy} />
            <Field label="Password" name="password" type="password" autoComplete="current-password" maxLength={PASSWORD_MAX} required disabled={busy} />
            <button className="planner-primary" disabled={busy} type="submit">{busy ? "Please wait…" : "Sign in"}</button>
          </form>}
      </>}
      <button disabled={busy} type="button" className="login-card__switch" onClick={() => change(mode === "login" ? "register" : "login")}>{mode === "login" ? "Create an account" : sentTo ? "Go to sign in" : "Already registered? Sign in"}</button>
      <Link href="/">Continue without an account</Link>
    </div>
  </main>;
}
