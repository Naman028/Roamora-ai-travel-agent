import Image from "next/image";
import type { Notice, Place, Source } from "./contracts";
import { isOpenStreetMap, noticeText } from "./format";

export function ExternalLink({ href, children }: { href: string; children: React.ReactNode }) {
  return <a className="planner-link" href={href} target="_blank" rel="noopener noreferrer">{children}<span className="visually-hidden"> (opens in a new tab)</span></a>;
}

export function SampleLabel({ source }: { source: Source | undefined }) {
  return source?.origin === "simulated" ? <span className="planner-tag planner-tag--sample">Sample data</span> : null;
}

export function SourceLine({ source }: { source: Source }) {
  return <p className="planner-fine">
    Source: {source.url ? <ExternalLink href={source.url}>{source.name}</ExternalLink> : source.name}{source.licence && ` · ${source.licence}`}
  </p>;
}

export function PlacePicture({ place }: { place: Place }) {
  if (!place.picture) return null;
  const { url, alt, credit, licence, source_url: sourceUrl } = place.picture;
  return <figure className="planner-picture">
    <div><Image src={url} alt={alt} fill unoptimized sizes="360px" referrerPolicy="no-referrer" /></div>
    <figcaption>Picture: <ExternalLink href={sourceUrl}>{credit}</ExternalLink> · {licence}</figcaption>
  </figure>;
}

export function MapCredit({ sources }: { sources: Source[] }) {
  return sources.some(isOpenStreetMap)
    ? <p className="planner-fine">Place data © <ExternalLink href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</ExternalLink></p>
    : null;
}

const severityLabels: Record<Notice["severity"], string> = { error: "Problem", warning: "Check", info: "Note" };

export function Notices({ notices, label, name }: { notices: Notice[]; label: string; name?: (notice: Notice) => string }) {
  // The same sentence for the same thing is shown once.
  const lines = [...new Map(notices.map((notice) => {
    const text = `${name?.(notice) ?? ""}${noticeText(notice)}`;
    return [text, { text, severity: notice.severity }] as const;
  })).values()];
  if (lines.length === 0) return null;
  return <ul className="planner-notices" aria-label={label}>
    {lines.map((line) => <li key={line.text} className={`planner-notice--${line.severity}`}><strong>{severityLabels[line.severity]}:</strong> {line.text}</li>)}
  </ul>;
}
