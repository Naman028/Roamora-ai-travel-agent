"use client";
import { Trash2 } from "lucide-react";
import { useState, type ReactNode } from "react";

const focus = (button: HTMLButtonElement | null) => button?.focus();

/** Asks inside the page: some browsers and embedded views block the browser's own question. The parent needs `position: relative`. */
export function DeleteButton({ label, question, busy, onDelete, children }: { label: string; question: string; busy: boolean; onDelete: () => void; children?: ReactNode }) {
  const [asking, setAsking] = useState<boolean | null>(null); // false: asked and answered, so the focus returns
  if (!asking) return <button type="button" ref={asking === false ? focus : undefined} className={children ? "plain delete-text" : "plain delete-icon"} aria-label={label} title={label} aria-disabled={busy || undefined} onClick={() => { if (!busy) setAsking(true); }}>
    <Trash2 size={17} aria-hidden="true" />{children}
  </button>;
  return <span className="delete-ask" role="group" aria-label={label} onKeyDown={(event) => { if (event.key === "Escape") { event.preventDefault(); setAsking(false); } }}>
    <span>{question}</span>
    <button type="button" className="plain" ref={focus} onClick={() => setAsking(false)}>Keep</button>
    <button type="button" className="plain delete-ask__yes" onClick={() => { setAsking(false); if (!busy) onDelete(); }}>Delete</button>
  </span>;
}
