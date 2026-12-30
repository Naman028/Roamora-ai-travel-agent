import type { ReactNode } from "react";
import { words } from "./labels";

export function OutLink({ href, newTab = words("en").say("new_tab"), children }: { href: string; newTab?: string; children: ReactNode }) {
  return <a className="planner-link" href={href} target="_blank" rel="noopener noreferrer">{children}<span className="visually-hidden"> ({newTab})</span></a>;
}

/** Plain text with line breaks. Only https addresses become links. */
export function AnswerText({ text, newTab }: { text: string; newTab?: string }) {
  return <div className="preserve-lines">{text.split(/(https:\/\/[^\s<>"')\]]*[^\s<>"')\].,;:!?])/).map((part, index) =>
    index % 2 === 1 ? <OutLink key={index} href={part} newTab={newTab}>{part}</OutLink> : part)}</div>;
}
