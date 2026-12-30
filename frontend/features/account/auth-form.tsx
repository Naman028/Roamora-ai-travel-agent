"use client";
import { MailCheck } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { z } from "zod";
import { AuthCard } from "./auth-card";
import { announceAuthChange } from "./auth-events";
import { Field } from "./form-field";
import { PASSWORD_MAX } from "./password";
import { RegisterForm, type Registration } from "./register-form";

const resultSchema = z.object({ confirmation_required: z.boolean() }).strict();
type Mode = "login" | "register" | "forgot";
type Input = { action: "login"; email: string; password: string } | ({ action: "register" } & Registration);
const texts: Record<Mode, { title: string; intro: string }> = {
  login: { title: "Welcome back", intro: "Sign in to save your chats and trips, and to plan day by day." },
  register: { title: "Create your account", intro: "Save your chats and trips, and plan day by day." },
  forgot: { title: "Forgot your password?", intro: "Enter your email address. You get a link to choose a new password." },
};
const TOO_MANY = "Too many attempts for this email address. Please wait ten minutes.";
// Some mail programs open links before their reader does. The address is confirmed then.
const LINK_USED = "This link was already used or has expired. Try to sign in: your email address may be confirmed already.";
const NO_ANSWER = "The account service does not answer. Please try again later.";

const send = (path: string, input: unknown) => fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input), cache: "no-store", signal: AbortSignal.timeout(20000) });

export function AuthForm({ linkUsed = false }: { linkUsed?: boolean }) {
  const router = useRouter();
  const [mode, setMode] = useState<Mode>("login");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState(linkUsed ? LINK_USED : "");
  const [sentTo, setSentTo] = useState<string | null>(null);
  const change = (next: Mode) => { setMode(next); setProblem(""); setSentTo(null); };

  /** Runs one request; the work returns the problem to show, if there is one. */
  async function run(work: () => Promise<string>) {
    setBusy(true); setProblem("");
    try { setProblem(await work()); } catch { setProblem(NO_ANSWER); } finally { setBusy(false); }
  }
  const enter = (input: Input) => run(async () => {
    const response = await send("/api/auth", input);
    if (response.status === 429) return TOO_MANY;
    if (response.status >= 500) return NO_ANSWER;
    // Never says whether the email address is registered.
    if (!response.ok) return input.action === "login" ? "Email or password is not correct, or the email is not confirmed yet."
      : response.status === 422 ? "This password is too easy to guess. Choose another one." : "The account could not be created. Check your details, or sign in if you already have an account.";
    const result = resultSchema.parse(await response.json());
    if (result.confirmation_required) setSentTo(input.email);
    else { announceAuthChange(); router.replace("/"); router.refresh(); }
    return "";
  });
  const askForLink = (email: string) => run(async () => {
    const response = await send("/api/auth/password", { email });
    if (response.ok) { setSentTo(email); return ""; }
    return response.status === 429 ? TOO_MANY : response.status === 422 ? "Enter an email address like name@example.com." : NO_ANSWER;
  });
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    const email = String(values.get("email")).trim();
    void (mode === "forgot" ? askForLink(email) : enter({ action: "login", email, password: String(values.get("password")) }));
  }

  const intro = sentTo === null ? texts[mode].intro : <><MailCheck size={30} aria-hidden="true" /><br />{mode === "forgot"
    ? <>If <strong>{sentTo}</strong> has an account, a link to choose a new password is on its way. Look in your spam folder too.</>
    : <>If <strong>{sentTo}</strong> can be registered, a confirmation link is on its way. Open it to finish, then sign in.</>}</>;
  return <AuthCard title={sentTo ? "Check your inbox" : texts[mode].title} intro={intro} problem={problem} wide={mode === "register"}>
    {!sentTo && (mode === "register" ? <RegisterForm busy={busy} onSubmit={(registration) => void enter({ action: "register", ...registration })} />
      : <form method="post" onSubmit={submit}>
        <Field label="Email" name="email" type="email" autoComplete="email" maxLength={254} required disabled={busy} />
        {mode === "login" && <>
          <Field label="Password" name="password" type="password" autoComplete="current-password" maxLength={PASSWORD_MAX} required disabled={busy} />
          <button type="button" className="plain login-card__forgot" disabled={busy} onClick={() => change("forgot")}>Forgot password?</button>
        </>}
        <button className="planner-primary" disabled={busy} type="submit">{busy ? "Please wait…" : mode === "login" ? "Sign in" : "Send link"}</button>
      </form>)}
    <button disabled={busy} type="button" className="login-card__switch" onClick={() => change(mode === "login" ? "register" : "login")}>
      {mode === "login" ? "Create an account" : mode === "forgot" || sentTo ? "Back to sign in" : "Already registered? Sign in"}</button>
  </AuthCard>;
}
