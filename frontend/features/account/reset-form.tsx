"use client";
import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { AuthCard } from "./auth-card";
import { announceAuthChange } from "./auth-events";
import { Field } from "./form-field";
import { PASSWORD_MAX, passwordRules } from "./password";
import { PasswordRules } from "./password-rules";

const NEW_LINK = "Go to sign in and choose “Forgot password?” to get a new one.";
type Step = "reading" | "choose" | "no-link" | "done";

/** The page behind the link in the e-mail. The token stands after "#", which browsers never send to a server. */
export function ResetForm() {
  const token = useRef("");
  const [step, setStep] = useState<Step>("reading");
  const [password, setPassword] = useState("");
  const [repeat, setRepeat] = useState("");
  const [checked, setChecked] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  useEffect(() => {
    const read = () => {
      const found = new URLSearchParams(window.location.hash.slice(1)).get("token_hash");
      if (found) {
        token.current = found;
        // Out of the address bar and the history: whoever has the token can set the password.
        window.history.replaceState(null, "", window.location.pathname);
      }
      setStep(token.current ? "choose" : "no-link");
    };
    read();
    window.addEventListener("hashchange", read);
    return () => window.removeEventListener("hashchange", read);
  }, []);
  const rules = passwordRules(password);
  const weak = rules.some((rule) => !rule.met);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setChecked(true); setProblem("");
    if (weak || password !== repeat) { event.currentTarget.querySelector<HTMLInputElement>(`[name="${weak ? "password" : "repeat"}"]`)?.focus(); return; }
    setBusy(true);
    try {
      const response = await fetch("/api/auth/password", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ token: token.current, password }), cache: "no-store", signal: AbortSignal.timeout(30000) });
      if (response.ok) { setPassword(""); setRepeat(""); setStep("done"); announceAuthChange(); }
      else if (response.status === 400) setProblem(`This link has expired or was already used. ${NEW_LINK}`);
      else if (response.status === 409) setProblem(`This password was not accepted: it is your current one or known from a data leak. The link is used up now. ${NEW_LINK}`);
      else if (response.status === 422) setProblem("This password is too easy to guess. Choose another one.");
      else throw new Error("unavailable");
    } catch { setProblem(`It is not certain that the password was changed. Try to sign in with the new one. If that fails, you need a new link: ${NEW_LINK}`); }
    finally { setBusy(false); }
  }

  const intro = { reading: "Reading your link…", choose: "Afterwards you are signed out on all devices.", "no-link": `This page needs the link from the email. ${NEW_LINK}`, done: "Your new password is saved. Sign in with it now." }[step];
  return <AuthCard title={step === "done" ? "Password changed" : "Choose a new password"} intro={intro} problem={problem}>
    {step === "choose" && <form method="post" noValidate onSubmit={submit}>
      <Field label="New password" name="password" type="password" autoComplete="new-password" maxLength={PASSWORD_MAX} required disabled={busy} value={password} onChange={(event) => setPassword(event.target.value)}
        error={checked && weak ? "Choose a password that meets both rules." : null}><PasswordRules rules={rules} /></Field>
      <Field label="Repeat password" name="repeat" type="password" autoComplete="new-password" maxLength={PASSWORD_MAX} required disabled={busy} value={repeat} onChange={(event) => setRepeat(event.target.value)}
        error={checked && password !== repeat ? "The two passwords are not the same." : null} />
      <button className="planner-primary" disabled={busy} type="submit">{busy ? "Please wait…" : "Save new password"}</button>
    </form>}
    {step !== "reading" && <><Link href="/login">Go to sign in</Link><br /></>}
  </AuthCard>;
}
