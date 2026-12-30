"""Places are resolved the same way for every service, and a stated country is never ignored."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from backend.app.services import location_service as module
from backend.app.services.location_service import (
    LocationService,
    Place,
    country_code,
    find_place,
    mentioned_countries,
    near_country,
    place_words,
    stated_country,
    stated_region,
)


def row(name: str, country: str, known: int = 0, region: str | None = None, at: tuple[float, float] = (0, 0), **names: str) -> dict[str, Any]:
    return {"name": name, "country": country, "state": region, "lat": at[0], "lon": at[1], "local_names": {**{f"x{number}": name for number in range(known)}, **names}}


SANTIAGO = [row("Santiago", "CR", at=(10, -84)), row("Santiago", "CL", 47, "Santiago Metropolitan Region", (-33, -70)), row("Santiago de los Caballeros", "DO", 5, at=(19, -70))]
SAN_JOSE = [row("San Jose", "US", 12, "California", (37, -121)), row("San José", "CR", 44, at=(9, -84)), row("San José", "CO", 0, "Casanare", (5, -72))]


def service(monkeypatch: pytest.MonkeyPatch, rows: dict[str, Any]) -> LocationService:
    def reply(request: httpx.Request) -> httpx.Response:
        found = rows.get(request.url.params["q"], [])
        return httpx.Response(found, json={}) if isinstance(found, int) else httpx.Response(200, json=found)

    client = httpx.AsyncClient
    monkeypatch.setattr(module.httpx, "AsyncClient", lambda **_: client(transport=httpx.MockTransport(reply)))
    made = LocationService()
    made.api_key = "test"
    return made


@pytest.mark.parametrize(
    ("query", "required", "rows", "status", "country"),
    [
        ("Santiago", None, {"Santiago": SANTIAGO}, "resolved", "CL"),
        ("Santiago, Chile", None, {"Santiago,CL": SANTIAGO}, "resolved", "CL"),
        ("Santiago", "CL", {"Santiago,CL": SANTIAGO}, "resolved", "CL"),
        ("Santiago, Germany", None, {"Santiago,DE": SANTIAGO, "Santiago": SANTIAGO}, "not_found", None),
        ("Santiago", "DE", {"Santiago,DE": SANTIAGO, "Santiago": SANTIAGO}, "not_found", None),
        ("San José", None, {"San José": SAN_JOSE}, "ambiguous", None),
        ("San Jose, CA", None, {"San Jose,CA": [], "San Jose,CA,US": SAN_JOSE[:1]}, "resolved", "US"),
        ("Athens, Georgia", None, {"Athens,GE": [], "Athens": [row("Athens", "GR", 99, "Attica"), row("Athens", "US", 3, "Georgia")]}, "resolved", "US"),
        ("Bali", None, {"Bali": [row("Paris", "FR", 90, bm="Bali")]}, "not_found", None),
        ("Japan", None, {}, "country", None),
        ("Singapore", None, {"Singapore,SG": [row("Singapore", "SG", 80)]}, "resolved", "SG"),
        ("Lisbon", None, {"Lisbon": 500}, "unavailable", None),
    ],
)
def test_places_are_resolved_asked_about_or_refused(
    monkeypatch: pytest.MonkeyPatch, query: str, required: str | None, rows: dict[str, Any], status: str, country: str | None
) -> None:
    result = asyncio.run(service(monkeypatch, rows).resolve(query, country=required))
    assert (result.status, result.place and result.place.country) == (status, country)


def test_only_likely_places_are_offered_and_a_mentioned_country_decides(monkeypatch: pytest.MonkeyPatch) -> None:
    places = service(monkeypatch, {"San José": SAN_JOSE})
    assert [place.country for place in asyncio.run(places.resolve("San José")).options] == ["CR", "US"]
    assert asyncio.run(places.resolve("San José", hint="US")).place.country == "US"  # type: ignore[union-attr]


def test_a_city_that_uses_the_name_itself_comes_before_a_translation(monkeypatch: pytest.MonkeyPatch) -> None:
    places = service(
        monkeypatch,
        {
            "Bergen": [row("Bergen", "NO", 8, at=(60, 5)), row("Mons", "BE", 13, at=(50, 4), de="Bergen")],
            "Krabi": [row("Krabi", "TH", 7, at=(8, 99)), row("Krabi", "EE", 2, at=(57, 27))],
            "Granada": [row("Granada", "ES", 17, at=(37, -4))],
        },
    )
    assert [asyncio.run(places.resolve(name)).place.country for name in ("Bergen", "Krabi", "Granada")] == ["NO", "TH", "ES"]  # type: ignore[union-attr]


def test_a_hindi_spelling_may_differ_by_one_letter_for_a_well_known_city(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [row("Tokyo", "JP", 52, at=(35, 139), mr="तोक्यो")]
    places = service(monkeypatch, {"टोक्यो": rows, "बाली": rows})
    assert asyncio.run(places.resolve("टोक्यो")).place.country == "JP"  # type: ignore[union-attr]
    assert asyncio.run(places.resolve("बाली")).status == "not_found"


def test_a_stated_country_beats_a_country_of_the_same_name(monkeypatch: pytest.MonkeyPatch) -> None:
    places = service(monkeypatch, {"Grenade,ES": [row("Granada", "ES", 17, at=(37, -4), fr="Grenade")]})
    assert asyncio.run(places.resolve("Grenade", country="ES")).place.name == "Granada"  # type: ignore[union-attr]
    assert asyncio.run(places.resolve("Grenade")).status == "country"
    assert stated_country("Fait-il beau à Grenade en Espagne ?", "Grenade") == ("ES", None)
    assert stated_country("Il fait beau en Allemagne ?", "Allemagne") == (None, None)


def test_two_cities_that_both_use_the_name_lead_to_a_question(monkeypatch: pytest.MonkeyPatch) -> None:
    places = service(monkeypatch, {"Córdoba": [row("Cordoba", "AR", 30, at=(-31, -64)), row("Cordova", "ES", 23, at=(38, -5), en="Cordova", es="Córdoba")]})
    assert asyncio.run(places.resolve("Córdoba")).status == "ambiguous"


@pytest.mark.parametrize(("message", "code"), [("wich plugg for germny", "DE"), ("my German charger", None), ("will it work there", None)])
def test_a_misspelt_country_is_known_but_an_adjective_is_not_a_country(message: str, code: str | None) -> None:
    assert near_country(message) == code


def test_a_translated_name_is_checked_under_its_own_name(monkeypatch: pytest.MonkeyPatch) -> None:
    capital, village = row("Berlin", "DE", 99, at=(52, 13), pt="Berlim", en="Berlin"), row("Berlin", "RU", 60, at=(54, 61), pt="Berlim", en="Berlin")
    places = service(monkeypatch, {"Berlim": [capital, village], "Berlin": [capital, row("Berlin", "US", 1, "Ohio", (40, -84))]})
    assert asyncio.run(places.resolve("Berlim")).place.country == "DE"  # type: ignore[union-attr]


def test_services_get_no_place_when_it_is_not_certain(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "location_service", service(monkeypatch, {"San José": SAN_JOSE}))
    assert asyncio.run(find_place("San José")) is None
    given = Place(name="X", country="CR", latitude=1, longitude=1)
    assert asyncio.run(find_place(given)) is given


@pytest.mark.parametrize(
    ("message", "city", "expected"),
    [
        ("Weather in Santiago, Chile?", "Santiago", ("CL", None)),
        ("Wetter in Santiago in Chile", "Santiago", ("CL", None)),
        ("Clima em Santiago do Chile", "Santiago", ("CL", None)),
        ("चिली के सैंटियागो में मौसम", "Santiago", ("CL", None)),
        ("อากาศที่ซันติอาโก ประเทศชิลี", "Santiago", ("CL", None)),
        ("I'm from Germany, how is Rome?", "Rome", (None, "DE")),
        ("Tell us about Rome", "Rome", (None, None)),
        ("Birmingham, UK", "Birmingham", ("GB", None)),
        ("Weather in Japan", "Japan", (None, None)),
    ],
)
def test_the_country_is_read_from_the_message(message: str, city: str, expected: tuple[str | None, str | None]) -> None:
    assert stated_country(message, city) == expected


@pytest.mark.parametrize(
    ("message", "codes"),
    [
        ("¿Qué moneda se usa en Bangkok?", []),
        ("Travel to the USA", ["US"]),
        ("in the usa", ["US"]),
        ("फ्रांस में", ["FR"]),
        ("प्राचीन मंदिर", []),
        ("चीन में", ["CN"]),
    ],
)
def test_ordinary_words_are_not_countries(message: str, codes: list[str]) -> None:
    assert [code for code, _, _ in mentioned_countries(message)] == codes


@pytest.mark.parametrize(
    ("message", "words"),
    [
        ("How much should we tip in Chicago tomorrow?", ["Chicago"]),
        ("¿Qué hora es en Las Palmas de Gran Canaria?", ["Las Palmas de Gran Canaria"]),
        ("I fly from Rome to New York", ["New York", "Rome"]),
        ("En Miami, ¿cuánta propina se deja?", ["Miami"]),
        ("टोक्यो में टिप", ["टोक्यो"]),
        ("ที่ลอนดอนใช้ปลั๊กแบบไหน", ["ลอนดอน"]),
        ("How are you?", []),
        ("wat currency in tokio", ["Tokio"]),
        ("I'm going to Nagoya.", ["Nagoya"]),
        ("Che fuso orario ha Bangkok?", ["Bangkok"]),
    ],
)
def test_words_in_a_place_position_are_found(message: str, words: list[str]) -> None:
    assert place_words(message) == words


def test_country_names_are_known_in_every_language() -> None:
    for name in ("Germany", "Deutschland", "Allemagne", "Germania", "Alemanha", "जर्मनी", "Alemania", "เยอรมนี"):
        assert country_code(name) == "DE", name
    assert [code for code, _, _ in mentioned_countries("From the UAE to Côte d’Ivoire and the Vereinigte Staaten")] == ["AE", "CI", "US"]
    assert stated_region("Is Portland, Maine cold?", "Portland") == "Maine" and stated_region("Rome, Italy", "Rome") is None


@pytest.mark.parametrize("message", ["Which plugs in England?", "Pubs in Northern Ireland", "Une prise en Irlande du Nord"])
def test_parts_of_the_united_kingdom_are_not_another_country(message: str) -> None:
    assert [code for code, _, _ in mentioned_countries(message)] == ["GB"]


def test_a_translated_name_is_checked_against_the_written_one(monkeypatch: pytest.MonkeyPatch) -> None:
    places = service(monkeypatch, {"Chiyoda": [row("Chiyoda", "JP", th="เขตชิโยดะ")], "Ghent": [row("Ghent", "BE", hi="खेंट")], "Porto": [row("Porto", "PT")], "Down": 500})
    said = [("Chiyoda", "ชัยปุระ", "th"), ("Ghent", "गेंट", "hi"), ("Porto", "पोर्टो", "hi"), ("Down", "x", "th")]
    assert [asyncio.run(places.is_called(*names)) for names in said] == [False, True, None, None]


def test_a_translated_city_must_sound_like_the_written_name(monkeypatch: pytest.MonkeyPatch) -> None:
    known = {code: "x" for code in ("fr", "it", "es", "pt", "ru", "ja")}
    places = service(
        monkeypatch,
        {name: [row(name, country, **known)] for name, country in (("Shigaraki", "JP"), ("Jaipur", "IN"), ("Acre", "IL"), ("Bangkok", "TH"))}
        | {
            "Genoa": [row("Genoa", "IT", **known, th="เจนัว")],
            "กรุงเทพ": [row("Bangkok", "TH", **known, th="กรุงเทพมหานคร")],
            "ปอร์โต": [row("Port-au-Prince", "HT", **known, th="ปอร์โตแปรงซ์"), row("Porto-Novo", "BJ", **known, th="ปอร์โต-โนโว")],
            "สิงคโปร์": [row("Singapore", "SG", **known, th="ประเทศสิงคโปร์")],
        },
    )

    def found(written: str, *said: str) -> tuple[str, list[str]]:
        answer = asyncio.run(places.resolve_script(written, "th", list(said)))
        return answer.status, [place.name for place in ([answer.place] if answer.place else answer.options)]

    assert found("ชัยปุระ", "Shigaraki") == ("not_found", [])
    assert found("ชัยปุระ", "Shigaraki", "Jaipur") == ("resolved", ["Jaipur"])
    assert found("อัครา", "Acre", "Acre") == ("ambiguous", ["Acre"]), "Agra sounds the same in Thai, so this is a question and not an answer"
    assert found("เกนต์", "Genoa") == ("not_found", []), "Genoa sounds alike but has another Thai name"
    assert found("กรุงเทพ", "Bangkok") == ("resolved", ["Bangkok"]), "found under the written name although it sounds different"
    assert found("ปอร์โต") == ("not_found", []), "the start of another city's name"
    assert found("สิงคโปร์") == ("resolved", ["Singapore"]), "listed as 'country Singapore'"
