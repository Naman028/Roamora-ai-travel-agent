"use client";
import { Check, Circle } from "lucide-react";
import { useRef, useState, type FormEvent } from "react";
import { z } from "zod";
import { Field } from "./form-field";
import { PASSWORD_MAX, passwordRules } from "./password";

const empty = { first: "", last: "", email: "", password: "", repeat: "" };
type Name = keyof typeof empty;
export type Registration = { name: string; email: string; password: string };

export function RegisterForm({ busy, onSubmit }: { busy: boolean; onSubmit: (registration: Registration) => void }) {
  const [values, setValues] = useState(empty);
  /** Problems appear when a field is left or the form is sent, not while the first letters are typed. */
  const [checked, setChecked] = useState<ReadonlySet<Name>>(new Set());
  const form = useRef<HTMLFormElement>(null);
  const name = `${values.first.trim()} ${values.last.trim()}`.trim();
  const email = values.email.trim();
  const rules = passwordRules(values.password, { name, email });
  const problems: Record<Name, string | null> = {
    first: values.first.trim() ? null : "Enter your first name.",
    last: null,
    email: z.email().max(254).safeParse(email).success ? null : "Enter an email address like name@example.com.",
    password: rules.every((rule) => rule.met) ? null : "Choose a password that meets all three rules.",
    repeat: values.repeat && values.repeat === values.password ? null : values.repeat ? "The two passwords are not the same." : "Enter the password again.",
  };
  const names: Name[] = ["first", "last", "email", "password", "repeat"];
  const field = (key: Name) => ({
    name: key, value: values[key], disabled: busy, error: checked.has(key) ? problems[key] : null,
    onChange: (event: { target: { value: string } }) => setValues({ ...values, [key]: event.target.value }),
    onBlur: () => { if (values[key]) setChecked(new Set([...checked, key])); },
  });
  function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setChecked(new Set(names));
    const wrong = names.find((key) => problems[key]);
    if (wrong) form.current?.querySelector<HTMLInputElement>(`[name="${wrong}"]`)?.focus();
    else onSubmit({ name, email, password: values.password });
  }
  // method="post": sent before the page is ready, the password must never end up in the address.
  return <form ref={form} method="post" noValidate onSubmit={submit}>
    <div className="field-pair">
      <Field label="First name" autoComplete="given-name" maxLength={39} required {...field("first")} />
      <Field label="Last name (optional)" autoComplete="family-name" maxLength={40} {...field("last")} />
    </div>
    <Field label="Email" type="email" autoComplete="email" maxLength={254} required {...field("email")} />
    <Field label="Password" type="password" autoComplete="new-password" maxLength={PASSWORD_MAX} required {...field("password")}>
      <ul className="password-rules">{rules.map(({ label, met }) => <li key={label} data-met={met || undefined}>
        {met ? <Check size={15} aria-hidden="true" /> : <Circle size={15} aria-hidden="true" />}{label}<span className="visually-hidden">{met ? " (done)" : " (still missing)"}</span>
      </li>)}</ul>
    </Field>
    <Field label="Repeat password" type="password" autoComplete="new-password" maxLength={PASSWORD_MAX} required {...field("repeat")} />
    <button className="planner-primary" disabled={busy} type="submit">{busy ? "Please wait…" : "Create account"}</button>
  </form>;
}
