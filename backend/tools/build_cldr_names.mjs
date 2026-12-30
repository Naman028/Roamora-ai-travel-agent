// Writes country, currency and language names in all supported languages from Unicode CLDR.
// Run after a Node upgrade: node backend/tools/build_cldr_names.mjs
// Data: Unicode CLDR, Unicode License v3 (https://www.unicode.org/license.txt).
import { readFileSync, writeFileSync } from "node:fs";

const languages = ["en", "de", "fr", "it", "pt", "hi", "es", "th"];
const letters = [..."abcdefghijklmnopqrstuvwxyz"];
const pairs = letters.flatMap((a) => letters.map((b) => a + b));
const countries = readFileSync(process.argv[2], "utf8").split("\n").filter((row) => row && !row.startsWith("#")).map((row) => row.slice(0, 2));

function names(type, codes, style) {
  const table = {};
  const shown = languages.map((language) => new Intl.DisplayNames([language], { type, style, fallback: "none" }));
  for (const code of codes) {
    const row = shown.map((display) => display.of(code));
    if (row.every(Boolean)) table[code] = row;
  }
  return table;
}

const threeLetter = ["fil", "haw", "yue", "gsw", "kok", "mai", "sat", "brx", "doi", "mni", "ast"];
writeFileSync(new URL("../app/data/cldr_names.json", import.meta.url), JSON.stringify({
  source: `Unicode CLDR ${process.versions.cldr}, Unicode License v3`, languages,
  countries: names("region", countries), countries_short: names("region", countries, "short"),
  currencies: names("currency", Intl.supportedValuesOf("currency")),
  spoken: names("language", [...pairs, ...threeLetter]),
}) + "\n");
