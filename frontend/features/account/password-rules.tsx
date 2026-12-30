import { Check, Circle } from "lucide-react";

export function PasswordRules({ rules }: { rules: { label: string; met: boolean }[] }) {
  return <ul className="password-rules">{rules.map(({ label, met }) => <li key={label} data-met={met || undefined}>
    {met ? <Check size={15} aria-hidden="true" /> : <Circle size={15} aria-hidden="true" />}{label}<span className="visually-hidden">{met ? " (done)" : " (still missing)"}</span>
  </li>)}</ul>;
}
