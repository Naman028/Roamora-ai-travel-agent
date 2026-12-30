"use client";
import { CircleAlert, Eye, EyeOff } from "lucide-react";
import { useId, useState, type InputHTMLAttributes, type ReactNode } from "react";

type FieldProps = InputHTMLAttributes<HTMLInputElement> & { label: string; error?: string | null; children?: ReactNode };

/** A labelled input with its problem directly below. `children` is help that is read out together with the field. */
export function Field({ label, error, children, type, ...input }: FieldProps) {
  const id = useId();
  const [visible, setVisible] = useState(false);
  const secret = type === "password";
  return <div className="field">
    <label htmlFor={id}>{label}</label>
    <div className="field__box">
      <input {...input} id={id} type={secret && visible ? "text" : type} aria-invalid={error ? true : undefined} aria-describedby={`${id}-help`} />
      {secret && <button type="button" className="plain" aria-label={`Show ${label.toLowerCase()}`} aria-pressed={visible} onClick={() => setVisible(!visible)}>{visible ? <EyeOff size={19} aria-hidden="true" /> : <Eye size={19} aria-hidden="true" />}</button>}
    </div>
    <div id={`${id}-help`}>{error && <p className="field__error"><CircleAlert size={15} aria-hidden="true" />{error}</p>}{children}</div>
  </div>;
}
