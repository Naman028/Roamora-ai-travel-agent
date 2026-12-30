import Image from "next/image";
import type { ReactNode } from "react";
import { DeleteButton } from "@/components/ui/delete-button";
import type { Picture } from "@/features/pictures/use-pictures";
import "./saved.css";

/** One saved thing: open it, or delete it after a question. */
export function SavedRow({ title, note, tag, icon, picture, current, busy, openLabel, deleteLabel, question, onOpen, onDelete }: {
  title: string; note?: string; tag?: string; icon: ReactNode; picture?: Picture | null; current?: boolean; busy: boolean;
  openLabel?: string; deleteLabel: string; question: string; onOpen: () => void; onDelete: () => void;
}) {
  return <li className="saved-row" data-current={current || undefined}>
    <button type="button" className="plain saved-row__open" aria-label={openLabel} aria-current={current || undefined} aria-disabled={busy || undefined} onClick={onOpen}>
      <span className="saved-row__art">{picture ? <Image src={picture.url} alt="" width={64} height={64} unoptimized /> : icon}</span>
      <span className="saved-row__text"><strong>{title}</strong>{note && <span>{note}</span>}</span>
      {tag && <span className="saved-row__tag">{tag}</span>}
    </button>
    <DeleteButton label={deleteLabel} question={question} busy={busy} onDelete={onDelete} />
  </li>;
}
