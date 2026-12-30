"use client";
import Image from "next/image";
import { MapPin } from "lucide-react";
import { useState } from "react";
import { articleNear, placeTitles, useArticles, type Article, type Picture } from "@/features/pictures/use-pictures";
import type { Block } from "./blocks";
import type { Words } from "./labels";
import { OutLink } from "./text";

const ASKED = 9; // with the city and two spellings each, one request to Wikipedia
const SHOWN = 3;
const LICENCE = "https://creativecommons.org/licenses/by-sa/4.0/";

export function Photo({ picture, alt = "", width, height, className }: { picture: Picture | null; alt?: string; width: number; height: number; className: string }) {
  const [failed, setFailed] = useState(false);
  return picture && !failed
    ? <Image className={className} src={picture.url} alt={alt} width={width} height={height} unoptimized loading="lazy" referrerPolicy="no-referrer" onError={() => setFailed(true)} />
    : <span className={`${className} answer__no-photo`}><MapPin size={24} strokeWidth={1.5} aria-hidden="true" /></span>;
}

export function Credits({ articles, words: { say } }: { articles: { name: string; article: Article }[]; words: Words }) {
  const photos = [...new Map(articles.flatMap(({ name, article }) => article.picture ? [[article.picture.url, { name, picture: article.picture }] as const] : [])).values()];
  return <p className="answer__fine">
    {say("text")}: Wikipedia, <OutLink href={LICENCE} newTab={say("new_tab")}>CC BY-SA 4.0</OutLink>
    {photos.map(({ name, picture }) => <span key={picture.url}> · {say("photo")}: <OutLink href={picture.page} newTab={say("new_tab")}>{name}</OutLink>, {picture.author}, {picture.licence}</span>)}
  </p>;
}

/** The city and the days ask for the same list, so one request answers both. */
export const asked = (place: string, names: string[]) => names.filter((name) => name !== place).slice(0, ASKED);

/** The city itself, with a few of its places as pictures. Nothing is shown until both the article and its place are certain. */
export function DestinationCard({ place, names, words }: Block<"destination"> & { words: Words }) {
  const places = asked(place, names);
  const known = useArticles(placeTitles(places, place));
  const article = known.get(place);
  if (article === undefined) return <div className="skeleton answer__banner" aria-hidden="true" />;
  if (!article) return null;
  const sights = places.flatMap((name) => { const found = articleNear(known, name, place); return found ? [{ name, article: found }] : []; });
  // Two names can lead to one picture.
  const gallery = [{ name: place, article }, ...sights].filter(({ article: { picture } }, index, all) =>
    picture && all.findIndex((other) => other.article.picture?.url === picture.url) === index).slice(0, 1 + SHOWN);
  return <section aria-label={place}>
    {gallery.length > 0 ? <ul className="answer-gallery">{gallery.map(({ name, article: { picture } }) => <li key={name}><Photo picture={picture} width={500} height={200} className="answer__banner" /><span>{name}</span></li>)}</ul> : null}
    {article.text ? <p>{article.text} <OutLink href={article.page} newTab={words.say("new_tab")}>Wikipedia</OutLink></p> : null}
    <Credits articles={gallery} words={words} />
  </section>;
}
