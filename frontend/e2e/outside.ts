import type { Page } from "@playwright/test";

const PIXEL = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==", "base64");

/** Tests never reach the real map and picture servers: they forbid automated loading. */
export async function mockOutside(page: Page) {
  const picture = (route: Parameters<Parameters<Page["route"]>[1]>[0]) => route.fulfill({ contentType: "image/png", body: PIXEL });
  await page.route("https://tile.openstreetmap.org/**", picture);
  await page.route("https://thumb.wikimedia.org/**", picture);
  await page.route("https://en.wikipedia.org/**", (route) => {
    const query = new URL(route.request().url()).searchParams;
    const titles = (query.get("titles") ?? "").split("|");
    const headers = { "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "Api-User-Agent" };
    return route.fulfill({ headers, json: { query: { pages: titles.map((title) => query.get("prop") === "imageinfo"
      ? { title, imageinfo: [{ mime: "image/jpeg", thumburl: "https://thumb.wikimedia.org/x.jpg", descriptionurl: "https://commons.wikimedia.org/wiki/File:X.jpg", extmetadata: { Artist: { value: "<a href='x'>Sample Author</a>" }, LicenseShortName: { value: "CC BY-SA 4.0" } } }] }
      : { title, pageimage: "X.jpg", coordinates: [{ lat: 41.9, lon: 12.5 }], extract: `${title} is a sample text.` }) } } });
  });
}
