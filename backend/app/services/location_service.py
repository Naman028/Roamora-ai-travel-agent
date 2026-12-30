"""One place resolver for weather, hotels, events, facts and later the planner.

A stated country is a rule, not a hint: without a match there is no result. Two well-known places
with the same name are returned as a question, never guessed.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import unicodedata
from difflib import SequenceMatcher, get_close_matches
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Optional

import httpx
from pydantic import BaseModel, ConfigDict, Field

from backend.app.core.config import get_api_key
from backend.app.core.observability import log_operation_failure
from backend.app.core.tls import tls_context

logger = logging.getLogger(__name__)
LANGUAGES = ("en", "de", "fr", "it", "pt", "hi", "es", "th")
# Known in this many times more languages than the next one of the same name: "Rome" needs no question.
CLEAR_LEAD = 4
MINOR_LEAD, MINOR_NAMES = 3, 5  # enough against a place that hardly any language has a name for: Krabi in Estonia
SAME_PLACE_KM = 60
CITY_STATE_NAMES = 20  # "Singapore" is also a city; a hamlet called "India" in India is not what is meant
# Where the name in this language is the city's own: Córdoba in Spain, which the provider calls Cordova.
_HOME_LANGUAGE = {
    "DE": "de",
    "AT": "de",
    "FR": "fr",
    "IT": "it",
    "PT": "pt",
    "BR": "pt",
    "IN": "hi",
    "ES": "es",
    "MX": "es",
    "AR": "es",
    "CO": "es",
    "CL": "es",
    "PE": "es",
    "TH": "th",
}
# Everyday names that Unicode CLDR does not list.
_ALIASES = {
    "US": ("usa", "u.s.", "u.s.a.", "america", "amerika", "amérique", "états unis", "eeuu", "ee.uu.", "eua", "अमेरिका", "यूएसए", "อเมริกา", "สหรัฐ"),
    "GB": (
        "great britain",
        "britain",
        "großbritannien",
        "grande-bretagne",
        "gran bretagna",
        "grã-bretanha",
        "gran bretaña",
        "england",
        "inglaterra",
        "inghilterra",
        "angleterre",
        "ब्रिटेन",
        "इंग्लैंड",
        "อังกฤษ",
        "scotland",
        "schottland",
        "écosse",
        "scozia",
        "escócia",
        "escocia",
        "स्कॉटलैंड",
        "สกอตแลนด์",
        "northern ireland",
        "nordirland",
        "irlande du nord",
        "irlanda del nord",
        "irlanda do norte",
        "irlanda del norte",
        "उत्तरी आयरलैंड",
        "ไอร์แลนด์เหนือ",
    ),
    "AE": ("uae", "emirates", "vae", "emirate", "emirats", "emirati", "emirados", "emiratos", "यूएई", "ยูเออี"),
    "KR": ("korea",),
    "CZ": ("czech republic", "tschechische republik"),
    "NL": ("holland", "hollande", "olanda", "holanda"),
    "TR": ("turkey",),
    "IN": ("हिंदुस्तान", "हिन्दुस्तान", "อินเดีย"),
    "CD": ("dr congo",),
    "CI": ("ivory coast",),
    "MM": ("burma",),
    "RU": ("russian federation",),
}


def plain(text: str) -> str:
    """Case, Latin accents and the optional Hindi dot (फ़/फ) removed. Other Hindi and Thai marks are letters and stay."""
    folded = "".join(char for char in unicodedata.normalize("NFD", text.strip().casefold()) if not "\u0300" <= char <= "\u036f" and char != "\u093c")
    return re.sub(r"\s+", " ", folded)


@lru_cache(maxsize=1)
def names() -> dict[str, Any]:
    return json.loads((Path(__file__).resolve().parents[1] / "data" / "cldr_names.json").read_text(encoding="utf-8"))


def country_name(code: str, language: str = "en") -> str:
    return names()["countries"][code][LANGUAGES.index(language)]


@lru_cache(maxsize=1)
def _country_index() -> dict[str, str]:
    index = {plain(name): code for code, row in names()["countries"].items() for name in row}
    index.update({plain(name): code for code, row in _ALIASES.items() for name in row})
    # Spanish and Portuguese for Grenada, but nearly always the city in Spain. The answer names the country either way.
    index.pop("granada", None)
    return index


def _city_words(name: str) -> str:
    """ "Panama City", "City of Panama" and the Thai "country Singapore" are Panama and Singapore; "St." is Saint."""
    text = re.sub(r"^st\.? ", "saint ", plain(name))
    return re.sub(r"^(?:city|municipality|town|village) of |^(?:ประเทศ|จังหวัด|เมือง|เขต)| \(?(?:city|municipality|municipio)\)?$", "", text) or text


def country_code(name: str) -> Optional[str]:
    """ISO code for a country name in any supported language, or for a code written in capitals."""
    text = name.strip().strip(".()")
    if len(text) == 2 and text.isupper() and text in names()["countries"]:
        return text
    return "GB" if text == "UK" else _country_index().get(plain(name)) or _country_index().get(plain(text))


@lru_cache(maxsize=1)
def _country_pattern() -> re.Pattern[str]:
    # Latin names need word borders; Thai has none, and Hindi adds endings after a space.
    ordered = sorted((name for name in _country_index() if len(name) > 2), key=len, reverse=True)

    def bounded(name: str) -> str:
        if "\u0900" <= name[0] <= "\u097f":  # "चीन" is not in "प्राचीन"
            return rf"(?<![\u0900-\u097f]){re.escape(name)}(?![\u0900-\u097f])"
        return rf"(?<!\w){re.escape(name)}(?!\w)" if name.isascii() else re.escape(name)

    return re.compile("|".join(bounded(name) for name in ordered if name != "usa"))  # "usa" is a verb in three languages


def mentioned_countries(message: str) -> list[tuple[str, int, int]]:
    """(code, start, end) of every country named, in order. Positions are in ``plain(message)``."""
    text = plain(message)
    found = [(_country_index()[match[0]], match.start(), match.end()) for match in _country_pattern().finditer(text)]
    # "us" is a word; the country code is only meant in capitals.
    found += [("GB" if match[0] == "UK" else "US", match.start(), match.end()) for match in re.finditer(r"\b(?:USA?|UK)\b|(?<=\bthe )usa\b", message)]
    return sorted(found, key=lambda item: item[1])


# Words that may stand between a city and its country: "Rome in Italy", "Rome (Italy)", "โรม ประเทศอิตาลี".
_JOINS = re.compile(
    r"[\s,(\-–]*(?:(?:in|the|der|dem|den|die|en|au|aux|du|de|del|des|do|da|dos|em|no|na|nos|nel|nella|negli|di|la|las|le|les|el|los|में|के|की|का|ใน|ประเทศ)[\s,(]*){0,3}"
)


def stated_country(message: str, city: str) -> tuple[Optional[str], Optional[str]]:
    """(required, hint): the country the user gave for this city, or another one they only mentioned."""
    text, name = plain(message), plain(city.partition(",")[0])
    itself = country_code(city)  # "Grenade en Espagne": French for Granada and for Grenada
    named = [item for item in mentioned_countries(message) if item[0] != itself]
    codes = {code for code, _, _ in named}
    at = text.find(name)
    if at < 0:
        # The city was translated, so its position is unknown; one named country belongs to it.
        return (codes.pop(), None) if len(codes) == 1 and not itself else (None, None)
    for code, start, end in named:
        after, before = text[at + len(name) : start], text[end:at]
        if start >= at + len(name) and _JOINS.fullmatch(after) or end <= at and re.fullmatch(r"\s*(?:'s|में|के|की|का|,)?\s*", before):
            return code, None
    return None, codes.pop() if len(codes) == 1 and not itself else None


def stated_region(message: str, city: str) -> Optional[str]:
    """ "Maine" in "Portland, Maine tomorrow": capitalised words straight after the city and a comma."""
    match = re.search(re.escape(city.partition(",")[0]) + r",\s*(?!I\b)((?:[A-Z][\w.\-]*)(?:\s[A-Z][\w.\-]*){0,2})", message)
    return match[1] if match and not country_code(match[1]) else None


_NAME = r"[A-ZÀ-Þ][\w'’.\-]+(?: (?:(?:de|del|di|da|do|la|las|of) )*[A-ZÀ-Þ][\w'’.\-]+){0,3}"
_AFTER = re.compile(
    rf"(?<!\w)(?i:in|at|to|for|near|around|à|au|aux|dans|sur|en|a|em|no|na|para|nach|für|auf|per|pour|visiting|leaving|ha|has|hat|tiene|tem)\s+(?:the |die |den |la |le |las )?({_NAME})"
)
# "of Mumbai", but also "from Rome": looked at last.
_OF = re.compile(rf"(?<!\w)(?:of|from|von|aus|de|di|da|do|d['’])\s*({_NAME})")
_HINDI = re.compile(r"((?:[\u0900-\u097f]+ )?[\u0900-\u097f]+) (?:में|का|की|के|जा)(?![\u0900-\u097f])")
_THAI = re.compile(r"(?:ที่|ใน|ไป|จาก)([\u0e00-\u0e7f]{3,}?)(?=ใช้|ต้อง|ให้|กี่|คือ|พูด|เขา|มี|ตอน|ควร|เป็น|จะ|เบอร์|ตอนนี้|\s|$)")


def near_country(message: str) -> Optional[str]:
    """A country name with a typing error: "germny". Adjectives such as "German" are not one."""
    index = [name for name in _country_index() if len(name) > 5]
    for word in re.findall(r"[^\W\d_]{6,}", plain(message)):
        close = get_close_matches(word, index, n=1, cutoff=0.9)
        if close and not close[0].startswith(word) and not word.startswith(close[0]):
            return _country_index()[close[0]]
    return None


def capital_words(message: str) -> list[str]:
    """Every capitalised name, for questions that compare two places."""
    return [words.rstrip(".-'’") for words in re.findall(_NAME, message)]


def place_words(message: str) -> list[str]:
    """Words in a place position, last first. Only candidates: the place search decides whether they are places."""
    found = [match for pattern in (_AFTER, _THAI) for match in pattern.findall(message)]
    for match in _HINDI.findall(message):
        found += [match, match.split()[-1]] if " " in match else [match]
    if message == message.lower() and not found:
        # Typed without capitals: "in tokio". One or two words, the place search decides.
        for words in _AFTER.findall(message.title()):
            found += [" ".join(words.split()[:2]), words.split()[0]][len(words.split()) < 2 :]
    origins = [words for words in _OF.findall(message) if not any(words in other for other in found)]
    return list(dict.fromkeys(words.rstrip(".-'’") for words in [*reversed(found), *reversed(origins)]))[:4]


class Place(BaseModel):
    """One place on the map. ``key`` is the same for every service and language."""

    model_config = ConfigDict(frozen=True)
    name: str
    country: str = Field(pattern=r"^[A-Z]{2}$")
    region: Optional[str] = None
    latitude: float
    longitude: float

    @property
    def key(self) -> str:
        return f"{self.country}/{self.region or '-'}/{self.name}@{self.latitude:.2f},{self.longitude:.2f}"

    def label(self, language: str = "en", *, detailed: bool = False) -> str:
        parts = [self.name, self.region if detailed else None, country_name(self.country, language)]
        return ", ".join(part for part in parts if part)

    def distance_km(self, latitude: float, longitude: float) -> float:
        a, b = math.radians(self.latitude), math.radians(latitude)
        half = math.sin((a - b) / 2) ** 2 + math.cos(a) * math.cos(b) * math.sin(math.radians(self.longitude - longitude) / 2) ** 2
        return 12742 * math.asin(math.sqrt(min(half, 1)))


class Resolution(BaseModel):
    status: Literal["resolved", "ambiguous", "country", "not_found", "unavailable"]
    place: Optional[Place] = None
    options: list[Place] = Field(default_factory=list)
    country: Optional[str] = None
    known: int = 0  # languages that have a name for the place: how well known it is


# Letters by sound, in Thai, Hindi and Latin: enough to tell Jaipur from Shigaraki in a name written in another alphabet.
_SOUNDS = {
    letter: sound
    for sound, letters in {
        "k": "กขคฆकखगघcgkq",
        "s": "จฉชซฌศษสचछजझशषसjsz",
        "t": "ดตถทธฎฏฐฑฒटठडढतथदधdt",
        "n": "นณงनणङञंँn",
        "p": "บปผพภฝฟวपफबभवbfpvw",
        "m": "มमm",
        "r": "รลฬฤरलळऋlr",
    }.items()
    for letter in letters
}
_SPELLINGS = (("sch", "s"), ("tch", "s"), ("ch", "s"), ("sh", "s"), ("ph", "p"), ("th", "t"), ("ck", "k"), ("x", "ks"))


def _sound(name: str) -> str:
    text = re.sub(r"[ก-ฮ][ิุ]?์", "", plain(name)).replace("ิว", "ิ")  # letters that Thai writes and does not speak
    if text.isascii():
        for letters, sound in _SPELLINGS:
            text = text.replace(letters, sound)
        text = re.sub(r"[cg](?=[eiy])", "s", text)
    return re.sub(r"(.)\1+", r"\1", "".join(_SOUNDS.get(letter, "") for letter in text))


def sounds_like(written: str, name: str, *, clearly: bool = False) -> bool:
    """``clearly``: near enough to need no question back. Two consonants never are, because Agra and Acre have the same two."""
    one, other = _sound(written), _sound(name)
    return SequenceMatcher(None, one, other).ratio() >= (0.88 if clearly else 0.6) and (not clearly or min(len(one), len(other)) > 2)


class LocationService:
    """Place names to places, with the geocoder of the weather provider."""

    def __init__(self) -> None:
        self.api_key = get_api_key("OPENWEATHERMAP_API_KEY")
        self.url = "https://api.openweathermap.org/geo/1.0/direct"
        self._cache: dict[str, list[dict[str, Any]]] = {}

    async def resolve(self, query: str, *, country: Optional[str] = None, hint: Optional[str] = None) -> Resolution:
        """``country`` must match. ``hint`` only decides between places that are otherwise equally likely."""
        parts = [part.strip() for part in re.split(r"[,(]", query.replace(")", "")) if part.strip()]
        if not parts:
            return Resolution(status="not_found")
        if len(parts) == 1 and (code := country_code(parts[0])) and country in (None, code) and parts[0].upper() != parts[0]:
            found = await self._found(parts[0], [], code)
            same = [item for item in found or [] if item[1] >= CITY_STATE_NAMES and plain(item[0].name) == plain(parts[0])]
            return Resolution(status="resolved", place=same[0][0], country=code) if same else Resolution(status="country", country=code)
        city, *limits = parts
        found = await self._found(city, limits, country)
        if found is None:
            return Resolution(status="unavailable")
        if not found:
            return Resolution(status="not_found", country=country)
        found.sort(key=lambda item: -item[1])
        if len(found) > 1 and found[0][1] < (MINOR_LEAD if found[1][1] < MINOR_NAMES else CLEAR_LEAD) * max(found[1][1], 0.5):
            if not country and not limits and _city_words(found[0][0].name) != _city_words(city):
                # "Berlim" also lists a Russian village with copied translations; "Berlin" does not.
                again = await self.resolve(found[0][0].name, hint=hint)
                if again.place and again.place.key in {place.key for place, _ in found}:
                    return again
            near = [item for item in found if item[0].country == hint] if hint else []
            if len(near) != 1:
                options = [place for place, known in found if known * CLEAR_LEAD >= found[0][1]][:4]
                # Options that read the same cannot be told apart by the user.
                if len({place.label(detailed=True) for place in options}) < 2:
                    return Resolution(status="not_found", country=country)
                return Resolution(status="ambiguous", options=options, known=found[0][1])
            found = near
        return Resolution(status="resolved", place=found[0][0], known=found[0][1])

    async def is_called(self, city: str, written: str, language: str) -> Optional[bool]:
        """Whether ``written`` is the city's name in ``language``. ``None`` if the search knows no name in that language."""
        try:
            rows = await self._geocode(city)
            names = [name for row in rows if (name := (row.get("local_names") or {}).get(language))]
        except (httpx.HTTPError, KeyError, TypeError, ValueError, AttributeError):
            return None
        return any(SequenceMatcher(None, _city_words(name), _city_words(written)).ratio() >= 0.7 or sounds_like(written, name, clearly=True) for name in names) if names else None

    async def resolve_script(self, written: str, language: str, translations: list[str], *, country: Optional[str] = None) -> Resolution:
        """A name in Thai or Hindi letters, with the model's translations of it.

        A translation counts only if it sounds like the written name. If that alone is not clear, the user is asked."""
        possible: list[Resolution] = []
        for city in filter(None, translations):
            found = await self.resolve(city, country=country)
            if not found.place or found.known < MINOR_NAMES or not (sounds_like(written, city) or sounds_like(written, found.place.name)):
                continue
            called = await self.is_called(city, written, language)
            if called or called is None and (country or any(sounds_like(written, name, clearly=True) for name in (city, found.place.name))):
                return found
            if called is None and all(other.place != found.place for other in possible):
                possible.append(found)
        exact = await self.resolve(written, country=country)
        if exact.place or not possible:
            return exact
        return Resolution(status="ambiguous", options=[found.place for found in possible if found.place], known=possible[0].known)

    async def _found(self, city: str, limits: list[str], country: Optional[str]) -> Optional[list[tuple[Place, int]]]:
        try:
            return await self._search(city, limits, country)
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            log_operation_failure(logger, operation="place_search", error=exc)
            return None

    async def _search(self, city: str, limits: list[str], country: Optional[str]) -> list[tuple[Place, int]]:
        if not limits:
            return self._matches(city, await self._geocode(f"{city},{country}" if country else city), country)
        *regions, last = limits
        code, found = country_code(last), []
        if code and country in (None, code):
            found = self._matches(city, await self._geocode(f"{city},{code}"), code, regions)
        if re.fullmatch(r"[A-Z]{2}", last) and country in (None, "US"):
            # "San Jose, CA" can mean California as well as Canada.
            found += self._matches(city, await self._geocode(f"{city},{last},US"), "US", regions)
        # "Athens, Georgia" and "Birmingham, England" name a region.
        return found or self._matches(city, await self._geocode(f"{city},{country}" if country else city), country, limits)

    async def _geocode(self, query: str) -> list[dict[str, Any]]:
        key = plain(query)
        if key not in self._cache:
            if not self.api_key:
                raise ValueError("place_search_not_configured")
            async with httpx.AsyncClient(timeout=5.0, verify=tls_context()) as client:
                response = await client.get(self.url, params={"q": query, "limit": 5, "appid": self.api_key})
            response.raise_for_status()
            rows = response.json()
            if len(self._cache) >= 2000:
                self._cache.clear()
            self._cache[key] = rows
        return self._cache[key]

    @staticmethod
    def _matches(city: str, rows: list[dict[str, Any]], country: Optional[str], regions: Optional[list[str]] = None) -> list[tuple[Place, int]]:
        """Real matches with the number of languages that name them. The same city listed twice counts once."""
        wanted = _city_words(city)
        found: list[tuple[Place, int]] = []
        translated: set[str] = set()
        for row in rows:
            known = row.get("local_names") or {}
            # Hindi has several spellings of Tokyo and Paris; neighbouring languages list the others.
            called = [_city_words(name) for name in (row["name"], *(name for code, name in known.items() if code in LANGUAGES or not wanted.isascii()))]
            # The provider lists Tokyo in Hindi and Osaka in Thai with one unusual letter each. Only for well-known places.
            near = "\u0900" <= wanted[:1] <= "\u0e7f" and len(known) >= CITY_STATE_NAMES and any(SequenceMatcher(None, name, wanted).ratio() >= 0.75 for name in called)
            # The search answers "Bali" with Paris; a longer official name such as "Newcastle upon Tyne" is fine.
            if (
                not near
                and not any(name == wanted or name.startswith((wanted + " ", wanted + "-") if wanted.isascii() else wanted + " ") for name in called)
                and not (not wanted.isascii() and _city_words(known.get(_HOME_LANGUAGE.get(row["country"], ""), "")).startswith(wanted))
            ):  # the short name of Bangkok, in its own language only
                continue
            place = Place(name=re.sub(r"^City of ", "", known.get("en") or row["name"]), country=row["country"], region=row.get("state"), latitude=row["lat"], longitude=row["lon"])
            if country and place.country != country or any(plain(region) not in plain(place.region or "") for region in regions or ()):
                continue
            if not any(_city_words(name).startswith(wanted) for name in (row["name"], place.name, known.get(_HOME_LANGUAGE.get(place.country, ""), ""))):
                translated.add(place.key)
            twin = next(
                (
                    index
                    for index, (other, _) in enumerate(found)
                    if other.country == place.country
                    and other.distance_km(place.latitude, place.longitude) < (2 * SAME_PLACE_KM if _city_words(other.name) == _city_words(place.name) else SAME_PLACE_KM)
                ),
                None,
            )
            if twin is None:
                found.append((place, len(known)))
            elif len(known) > found[twin][1]:
                found[twin] = (place, len(known))
        # Mons is "Bergen" in German, but a city that calls itself Bergen comes first.
        own = max((known for place, known in found if place.key not in translated), default=0)
        return [item for item in found if item[0].key not in translated or item[1] > own * CLEAR_LEAD]


location_service = LocationService()


async def find_place(destination: str | Place) -> Optional[Place]:
    """For services: the place, or ``None`` when it is not certain."""
    if isinstance(destination, Place):
        return destination
    result = await location_service.resolve(destination)
    if result.place is None:
        logger.info("place_not_certain status=%s options=%s", result.status, len(result.options))
    return result.place


if __name__ == "__main__":  # python -m backend.app.services.location_service "Santiago, Chile" ...
    import sys

    async def show() -> None:
        for query in sys.argv[1:]:
            result = await location_service.resolve(query)
            print(query, "->", result.status, result.place.key if result.place else [place.label(detailed=True) for place in result.options] or result.country)

    asyncio.run(show())
