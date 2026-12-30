"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { z } from "zod";
import { announceAuthChange } from "./auth-events";

const resultSchema = z.object({ confirmation_required: z.boolean() }).strict();

export function AuthForm() {
  const router = useRouter();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    setBusy(true); setStatus("");
    try {
      const response = await fetch("/api/auth", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action: mode, email: values.get("email"), password: values.get("password") }), cache: "no-store", signal: AbortSignal.timeout(20000) });
      if (response.status === 429) { setStatus("Too many attempts for this email address. Please wait ten minutes."); return; }
      if (response.status >= 500) throw new Error("unavailable");
      if (!response.ok) { setStatus("Sign-in could not be completed. Check your details and account configuration."); return; }
      const payload: unknown = await response.json();
      const result = resultSchema.parse(payload);
      if (result.confirmation_required) setStatus("Check your email to confirm registration, then sign in here.");
      else { announceAuthChange(); router.replace("/workspace"); router.refresh(); }
    } catch { setStatus("Account service unavailable. Please try again later."); }
    finally { setBusy(false); }
  }
  return <main className="account-page">
    <Link href="/">← Roamora</Link>
    <h1>{mode === "login" ? "Welcome back" : "Create your account"}</h1>
    <p>Keep your travel conversations and saved trip drafts together.</p>
    <form onSubmit={submit} className="account-form">
      <label>Email<input required name="email" type="email" maxLength={254} autoComplete="email" disabled={busy} />
      </label>
      <label>Password<input required name="password" type="password" minLength={mode === "register" ? 12 : 1} maxLength={128} autoComplete={mode === "register" ? "new-password" : "current-password"} disabled={busy} />
      </label>{mode === "register" && <p>Use at least 12 characters. Email confirmation may be required.</p>}<button disabled={busy} type="submit">{busy ? "Please wait…" : mode === "login" ? "Sign in" : "Register"}</button>
      <button disabled={busy} type="button" onClick={() => { setMode(mode === "login" ? "register" : "login"); setStatus(""); }}>{mode === "login" ? "Create an account" : "Already registered? Sign in"}</button>
    </form>
    <p role="status">{status}</p>
  </main>;
}
