"use client";
import { useEffect, useState } from "react";
import { z } from "zod";

/** Only pictures with a known author and licence are shown, always with both. */
export type Picture = { url: string; author: string; licence: string; page: string };
/** What Wikipedia says about a place. The text is under CC BY-SA 4.0 and is shown with a link to the article. */
export type Article = { page: string; text: string; at: { lat: number; lon: number }; picture: Picture | null };

const API = "https://en.wikipedia.org/w/api.php";
const WIDTH = 500;
const MAX_TITLES = 20;
const renamed = z.array(z.object({ from: z.string(), to: z.string() })).default([]);
const articlesSchema = z.object({ query: z.object({
  normalized: renamed, redirects: renamed,
  pages: z.array(z.object({ title: z.string(), pageimage: z.string().optional(), coordinates: z.array(z.object({ lat: z.number(), lon: z.number() })).optional(), extract: z.string().optional() })),
}) });
const filesSchema = z.object({ query: z.object({
  normalized: renamed,
  pages: z.array(z.object({ title: z.string(), imageinfo: z.array(z.object({
    mime: z.string(), thumburl: z.string().regex(/^https:\/\/(upload|thumb)\.wikimedia\.org\//), descriptionurl: z.string().regex(/^https:\/\/(commons\.wikimedia|en\.wikipedia)\.org\//),
    extmetadata: z.object({ Artist: z.object({ value: z.string() }).optional(), LicenseShortName: z.object({ value: z.string() }).optional() }),
  })).optional() })),
}) });

/** Kept while the page is open, so that every place is asked for once. `null`: there is no article about such a place. */
const known = new Map<string, Article | null>();
/** Requests on their way, so that two cards with the same places share one. */
const running = new Map<string, Promise<void>>();

async function ask<T>(schema: z.ZodType<T>, parameters: Record<string, string>): Promise<T> {
  const query = new URLSearchParams({ action: "query", format: "json", formatversion: "2", origin: "*", maxage: "86400", smaxage: "86400", ...parameters });
  // Asked by the browser, not by the server: Wikimedia wants a contact address from servers.
  const response = await fetch(`${API}?${query}`, { headers: { "Api-User-Agent": "travel-planner/1.0" }, credentials: "omit", signal: AbortSignal.timeout(10_000) });
  if (!response.ok) throw new Error("pictures_unavailable");
  return schema.parse(await response.json());
}

const plainText = (html: string) => (new DOMParser().parseFromString(html, "text/html").body.textContent ?? "").replace(/\s+/g, " ").trim();
/** "Rome (Italian: Roma) is …" reads better without the brackets behind the name. The credit says that the text is shortened. */
export const withoutPronunciation = (text: string) => text.replace(/^((?:(?! (?:is|are|was|were) )[^().]){1,60}?)\s*\((?:[^()]|\([^()]*\))*\)/, "$1").replace(/\s+/g, " ").trim();
const LONGEST = 280;
const ABBREVIATION = /(?:^|[\s(])\p{Lu}\p{L}{0,2}\.\s*$/u; // "St." does not end a sentence
/** At most two whole sentences, in any script. Only a longer sentence, or a script without full stops such as Thai, is cut at a space. */
export function twoSentences(text: string): string {
  const sentences: string[] = [];
  for (const { segment } of new Intl.Segmenter(undefined, { granularity: "sentence" }).segment(text)) {
    if (ABBREVIATION.test(sentences.at(-1) ?? "")) sentences.push(`${sentences.pop()}${segment}`);
    else sentences.push(segment);
  }
  const [first = "", second = ""] = sentences;
  const whole = [`${first}${second}`.trim(), first.trim()].find((part) => part.length <= LONGEST);
  if (whole !== undefined) return whole;
  const end = first.lastIndexOf(" ", LONGEST);
  return end > 0 ? `${first.slice(0, end).replace(/[\s,;:]+$/, "")}…` : first.trim();
}
const follow = (steps: { from: string; to: string }[], title: string) => steps.find((step) => step.from === title)?.to ?? title;

async function load(places: string[]): Promise<void> {
  const { query: articles } = await ask(articlesSchema, { titles: places.join("|"), redirects: "1", prop: "pageimages|coordinates|extracts", piprop: "name", pilicense: "free", pilimit: "50", colimit: "50", exintro: "1", explaintext: "1", exsentences: "3", exlimit: "20" });
  const files = new Map<string, string>();
  const found = new Map<string, Article>();
  for (const place of places) {
    const title = follow(articles.redirects, follow(articles.normalized, place));
    const article = articles.pages.find((page) => page.title === title);
    // An article without coordinates is not about a place.
    const at = article?.coordinates?.[0];
    if (!article || !at) continue;
    found.set(place, { page: `https://en.wikipedia.org/wiki/${encodeURIComponent(article.title.replaceAll(" ", "_"))}`, text: twoSentences(withoutPronunciation(article.extract ?? "")), at, picture: null });
    if (article.pageimage) files.set(place, `File:${article.pageimage}`);
  }
  const images = files.size === 0 ? null : (await ask(filesSchema, { titles: [...new Set(files.values())].join("|"), prop: "imageinfo", iiprop: "url|mime|extmetadata", iiurlwidth: String(WIDTH), iiextmetadatafilter: "Artist|LicenseShortName" })).query;
  for (const place of places) {
    const file = follow(images?.normalized ?? [], files.get(place) ?? "");
    const image = images?.pages.find((page) => page.title === file)?.imageinfo?.[0];
    const author = plainText(image?.extmetadata.Artist?.value ?? "").slice(0, 60);
    const licence = plainText(image?.extmetadata.LicenseShortName?.value ?? "");
    const article = found.get(place);
    known.set(place, article ? { ...article, picture: image && author && licence && /^image\/(jpeg|png|webp)$/.test(image.mime) ? { url: image.thumburl, author, licence, page: image.descriptionurl } : null } : null);
  }
}

const NEAR_KM = 80;
function near(first: Article["at"], second: Article["at"]): boolean {
  const width = Math.cos((first.lat * Math.PI) / 180);
  return Math.hypot(first.lat - second.lat, (first.lon - second.lon) * width) * 111 <= NEAR_KM;
}

/** "Pantheon" alone can be many things, so "Pantheon, Rome" is asked for as well. */
const titles = (name: string, city: string) => [`${name}, ${city}`, name];
export const placeTitles = (names: string[], city: string) => [city, ...names.flatMap((name) => titles(name, city))];

/** The article about a place in this city. An article about a place elsewhere is never used. */
export function articleNear(articles: ReadonlyMap<string, Article | null>, name: string, city: string): Article | null {
  const centre = articles.get(city)?.at;
  return centre ? titles(name, city).map((title) => articles.get(title)).find((article) => article && near(centre, article.at)) ?? null : null;
}

/** Texts and free pictures of places from Wikipedia. A place without an article simply has none; one that is still loading is not in the map. */
export function useArticles(places: (string | null | undefined)[]): ReadonlyMap<string, Article | null> {
  const [, setLoaded] = useState(0);
  const missing = [...new Set(places.filter((place): place is string => Boolean(place)))].filter((place) => !known.has(place) && !place.includes("|")).slice(0, MAX_TITLES).join("|");
  useEffect(() => {
    if (!missing) return;
    let active = true;
    const names = missing.split("|");
    // Without a picture the card keeps its drawing; asking again at once would not help.
    const answer = running.get(missing) ?? load(names).catch(() => names.forEach((name) => known.set(name, null))).finally(() => running.delete(missing));
    running.set(missing, answer);
    void answer.then(() => { if (active) setLoaded((count) => count + 1); });
    return () => { active = false; };
  }, [missing]);
  return known;
}
