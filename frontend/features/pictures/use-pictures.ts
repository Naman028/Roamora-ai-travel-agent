"use client";
import { useEffect, useState } from "react";
import { z } from "zod";

/** Only pictures with a known author and licence are shown, always with both. */
export type Picture = { url: string; author: string; licence: string; page: string };

const API = "https://en.wikipedia.org/w/api.php";
const WIDTH = 500;
const MAX_TITLES = 20;
const renamed = z.array(z.object({ from: z.string(), to: z.string() })).default([]);
const articlesSchema = z.object({ query: z.object({
  normalized: renamed, redirects: renamed,
  pages: z.array(z.object({ title: z.string(), pageimage: z.string().optional(), coordinates: z.array(z.unknown()).optional() })),
}) });
const filesSchema = z.object({ query: z.object({
  normalized: renamed,
  pages: z.array(z.object({ title: z.string(), imageinfo: z.array(z.object({
    mime: z.string(), thumburl: z.string().regex(/^https:\/\/(upload|thumb)\.wikimedia\.org\//), descriptionurl: z.string().regex(/^https:\/\/(commons\.wikimedia|en\.wikipedia)\.org\//),
    extmetadata: z.object({ Artist: z.object({ value: z.string() }).optional(), LicenseShortName: z.object({ value: z.string() }).optional() }),
  })).optional() })),
}) });

/** Kept while the page is open, so that every place is asked for once. `null`: there is no usable picture. */
const known = new Map<string, Picture | null>();

async function ask<T>(schema: z.ZodType<T>, parameters: Record<string, string>): Promise<T> {
  const query = new URLSearchParams({ action: "query", format: "json", formatversion: "2", origin: "*", maxage: "86400", smaxage: "86400", ...parameters });
  // Asked by the browser, not by the server: Wikimedia wants a contact address from servers.
  const response = await fetch(`${API}?${query}`, { headers: { "Api-User-Agent": "travel-planner/1.0" }, credentials: "omit", signal: AbortSignal.timeout(10_000) });
  if (!response.ok) throw new Error("pictures_unavailable");
  return schema.parse(await response.json());
}

const plainText = (html: string) => (new DOMParser().parseFromString(html, "text/html").body.textContent ?? "").replace(/\s+/g, " ").trim();
const follow = (steps: { from: string; to: string }[], title: string) => steps.find((step) => step.from === title)?.to ?? title;

async function load(places: string[]): Promise<void> {
  const { query: articles } = await ask(articlesSchema, { titles: places.join("|"), redirects: "1", prop: "pageimages|coordinates", piprop: "name", pilicense: "free", pilimit: "50", colimit: "50" });
  const files = new Map<string, string>();
  for (const place of places) {
    const title = follow(articles.redirects, follow(articles.normalized, place));
    const article = articles.pages.find((page) => page.title === title);
    // An article without coordinates is not about a place.
    if (article?.pageimage && article.coordinates?.length) files.set(place, `File:${article.pageimage}`);
  }
  const found = files.size === 0 ? null : (await ask(filesSchema, { titles: [...new Set(files.values())].join("|"), prop: "imageinfo", iiprop: "url|mime|extmetadata", iiurlwidth: String(WIDTH), iiextmetadatafilter: "Artist|LicenseShortName" })).query;
  for (const place of places) {
    const file = follow(found?.normalized ?? [], files.get(place) ?? "");
    const image = found?.pages.find((page) => page.title === file)?.imageinfo?.[0];
    const author = plainText(image?.extmetadata.Artist?.value ?? "").slice(0, 60);
    const licence = plainText(image?.extmetadata.LicenseShortName?.value ?? "");
    known.set(place, image && author && licence && /^image\/(jpeg|png|webp)$/.test(image.mime) ? { url: image.thumburl, author, licence, page: image.descriptionurl } : null);
  }
}

/** Free pictures of places from Wikipedia. A place without one simply has none. */
export function usePictures(places: (string | null | undefined)[]): ReadonlyMap<string, Picture | null> {
  const [, setLoaded] = useState(0);
  const missing = [...new Set(places.filter((place): place is string => Boolean(place)))].filter((place) => !known.has(place) && !place.includes("|")).slice(0, MAX_TITLES).join("|");
  useEffect(() => {
    if (!missing) return;
    let active = true;
    const names = missing.split("|");
    // Without a picture the card keeps its drawing; asking again at once would not help.
    void load(names).catch(() => names.forEach((name) => known.set(name, null))).finally(() => { if (active) setLoaded((count) => count + 1); });
    return () => { active = false; };
  }, [missing]);
  return known;
}
