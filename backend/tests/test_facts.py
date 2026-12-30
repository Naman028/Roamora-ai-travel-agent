"""Verified facts without a database: data files, questions and answers. Values here are made up unless loaded from the files."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from backend.app.features.facts.answers import asked_topics, fact_answer, fact_sentence, region_country, topic_language
from backend.app.features.facts.contracts import TOPICS, CountryFile, Fact
from backend.app.features.facts.manage import DATA, load, zones
from backend.app.features.facts.store import SnapshotFacts
from backend.app.services.location_service import LANGUAGES, Place

TODAY = datetime.now(UTC).date()
NOW = datetime(2027, 1, 15, 12, tzinfo=UTC)


def fact(topic: str, value: dict[str, Any], country: str = "ES", region: str | None = None, **fields: Any) -> dict[str, Any]:
    return {
        "country": country,
        "region": region,
        "region_names": {"en": "Canary Islands", "de": "Kanarische Inseln"} if region else None,
        "region_area": [27, -19, 30, -13] if region else None,
        "topic": topic,
        "version": 1,
        "value": value,
        "verified_on": str(TODAY),
        "expires_on": str(TODAY + timedelta(days=9)),
        "sources": [{"title": "Test", "url": "https://example.org/a", "authority": "Test authority"}],
        **fields,
    }


def store(tmp_path: Path, *facts: dict[str, Any]) -> SnapshotFacts:
    path = tmp_path / "facts.json"
    path.write_text(json.dumps(facts), encoding="utf-8")
    return SnapshotFacts(path)


@pytest.mark.skipif(not (DATA / "sources.json").is_file(), reason="facts are not public before their approval")
def test_the_data_files_are_valid_and_every_gap_is_explained() -> None:
    sources, countries = load()
    assert sorted(country.country for country in countries) == ["AE", "DE", "ES", "FR", "GB", "IN", "IT", "JP", "TH", "US"]
    for country in countries:
        for entry in country.entries:
            if entry.topic == "emergency":
                assert {sources[item.source].kind for item in entry.evidence if item.agrees} & {"emergency_authority", "government"}, country.country
        assert [zone for entry in country.entries if entry.topic == "timezone" for zone in entry.value["zones"]] == zones(country.country)


def test_a_country_file_cannot_hide_a_gap_or_hold_a_malformed_value() -> None:
    entry = {"topic": "emergency", "value": {"any": ["112"]}, "verified_on": "2026-01-01", "evidence": [{"source": "x", "quote": "112", "retrieved_on": "2026-01-01"}]}
    with pytest.raises(ValueError, match="neither a fact nor a reason"):
        CountryFile.model_validate({"country": "FR", "entries": [entry]})
    for value in ({"any": ["call us"]}, {"police": ["17"]}, {}):
        with pytest.raises(ValueError):
            CountryFile.model_validate({"country": "FR", "entries": [{**entry, "value": value}], "missing": dict.fromkeys(set(TOPICS) - {"emergency"}, "none")})


QUESTIONS = {
    "tipping": (
        "Do I tip in Japan?",
        "Wie viel Trinkgeld gibt man?",
        "Faut-il laisser un pourboire ?",
        "Si lascia la mancia?",
        "Preciso dar gorjeta?",
        "क्या टिप देनी चाहिए?",
        "¿Se deja propina?",
        "ต้องให้ทิปไหม",
    ),
    "electricity": (
        "Which plug adapter do I need?",
        "Welche Steckdosen gibt es dort?",
        "Quelles prises électriques ?",
        "Che tipo di spina serve?",
        "Qual é a tomada?",
        "वहाँ कौन सा प्लग लगता है?",
        "¿Qué enchufe usan?",
        "ใช้ปลั๊กแบบไหน",
    ),
    "currency": (
        "What currency is used?",
        "Welche Währung gibt es?",
        "Quelle est la monnaie ?",
        "Che valuta si usa?",
        "Qual é a moeda?",
        "वहाँ की मुद्रा क्या है?",
        "¿Cuál es la moneda?",
        "ใช้สกุลเงินอะไร",
    ),
    "languages": (
        "What language do they speak?",
        "Welche Sprache spricht man dort?",
        "Quelle langue parle-t-on ?",
        "Che lingua si parla?",
        "Que língua se fala lá?",
        "वहाँ कौन सी भाषा बोली जाती है?",
        "¿Qué idioma hablan?",
        "เขาพูดภาษาอะไร",
    ),
    "emergency": (
        "What number do I call for an ambulance?",
        "Wie lautet der Notruf?",
        "Quel est le numéro d'urgence ?",
        "Qual è il numero di emergenza?",
        "Qual é o número de emergência?",
        "आपातकालीन नंबर क्या है?",
        "¿Cuál es el número de emergencias?",
        "เบอร์ฉุกเฉินคืออะไร",
    ),
    "timezone": (
        "What time zone is it in?",
        "Welche Zeitzone gilt dort?",
        "Quel est le fuseau horaire ?",
        "Che fuso orario c'è?",
        "Qual é o fuso horário?",
        "वहाँ कौन सा समय क्षेत्र है?",
        "¿Qué huso horario tiene?",
        "เขตเวลาอะไร",
    ),
}
VALUES: dict[str, dict[str, Any]] = {
    "tipping": {"custom": "optional", "percent": [7, 9], "service_charge": "sometimes"},
    "electricity": {"voltage": 211, "frequency": [50, 60], "plugs": ["K", "N"]},
    "currency": {"code": "NZD"},
    "languages": {"official": ["mt"], "widely_spoken": ["fi"], "regional": True},
    "emergency": {"any": ["701"], "police": ["702"], "ambulance": ["703"], "fire": ["704"], "tourist_police": ["705"]},
    "timezone": {"zones": ["Asia/Kathmandu"]},
}
SHOWN = {
    "tipping": {"7", "9"},
    "electricity": {"211", "50", "60"},
    "currency": set(),
    "languages": set(),
    "emergency": {"701", "702", "703", "704", "705"},
    "timezone": {"17", "45", "05"},
}


@pytest.mark.parametrize("topic", TOPICS)
def test_every_topic_is_understood_and_said_in_every_language(topic: str) -> None:
    for language, question in zip(LANGUAGES, QUESTIONS[topic]):
        assert asked_topics(question) == [topic], (language, question)
        assert language in ("hi", "th") or topic_language(question) == language, question
        said = fact_sentence(Fact.model_validate(fact(topic, VALUES[topic])), language, NOW)
        assert set(re.findall(r"\d+", said)) == SHOWN[topic], (language, said)  # the same numbers everywhere, and no others
        assert "{" not in said and (topic not in ("electricity",) or "K, N" in said)


@pytest.mark.parametrize(
    "question",
    [
        "What is the exchange rate for yen?",
        "Do I need a visa?",
        "Any tips for a long flight?",
        "Give me tips for Rome",
        "Show me the emergency exit",
        "Is it safe in Paris?",
        "What time is the concert?",
        "Wie ist das Wetter?",
        "How do I get over jet lag?",
        "Is there a power plant tour?",
        "I speak no French",
        "Quelle heure pour le concert ?",
        "Prise de tête",
        "My budget is 100 dollars",
    ],
)
def test_other_questions_are_not_taken_for_facts(question: str) -> None:
    assert asked_topics(question) == []


def test_missing_expired_and_future_facts_are_never_shown(tmp_path: Path) -> None:
    tip = {"custom": "optional"}
    facts = store(
        tmp_path,
        fact("tipping", tip, "FR", expires_on=str(TODAY), verified_on=str(TODAY - timedelta(days=9))),
        fact("tipping", tip, "IT", verified_on=str(TODAY + timedelta(days=1))),
    )
    for country in ("FR", "IT", "CL"):
        said, used = fact_answer(facts, "tipping", country, "en")
        assert used == [] and "don't have a verified answer" in said
    assert fact_answer(None, "tipping", "FR", "en")[1] == []


def test_a_region_replaces_the_national_fact_and_is_not_stretched(tmp_path: Path) -> None:
    facts = store(
        tmp_path,
        fact("timezone", {"zones": ["Europe/Madrid"]}),
        fact("timezone", {"zones": ["Atlantic/Canary"]}, region="ES-CN"),
        fact("tipping", {"custom": "expected"}, region="ES-CN"),
    )
    whole, _ = fact_answer(facts, "timezone", "ES", "en", now=NOW)
    assert whole.splitlines()[:2] == ["Spain: Local time now: 13:00 (UTC+01).", "Canary Islands: Local time now: 12:00 (UTC+00)."]
    assert whole.count("https://example.org/a") == 1
    madrid, palmas = (Place(name=name, country="ES", latitude=north, longitude=east) for name, north, east in (("Madrid", 40.4, -3.7), ("Las Palmas", 28.1, -15.4)))
    for asked in ({"place": palmas}, {"message": "Wie spät ist es auf den Kanarische Inseln?"}):
        assert [used.region for used in fact_answer(facts, "timezone", "ES", "en", **asked)[1]] == ["ES-CN"]
    assert [used.region for used in fact_answer(facts, "timezone", "ES", "en", place=madrid)[1]] == [None]
    assert fact_answer(facts, "tipping", "ES", "en", place=madrid)[1] == [], "a regional custom is not the national one"
    assert fact_answer(facts, "tipping", "ES", "en")[0].startswith("Canary Islands: ")


def test_the_region_of_the_place_wins_and_two_named_regions_are_both_answered(tmp_path: Path) -> None:
    cities = {"AE-AZ": "Abu Dhabi", "AE-DU": "Dubai"}
    facts = store(tmp_path, *(fact("tipping", {"custom": "optional"}, "AE", code, region_names={"en": name}, region_area=None) for code, name in cities.items()))
    dubai = Place(name="Dubai", country="AE", latitude=25.2, longitude=55.3)
    assert [used.region for used in fact_answer(facts, "tipping", "AE", "en", message="I'm in Abu Dhabi, do I tip in Dubai?", place=dubai)[1]] == ["AE-DU"]
    assert {used.region for used in fact_answer(facts, "tipping", "AE", "en", message="Do I tip in Dubai and Abu Dhabi?")[1]} == set(cities)


def test_a_region_name_leads_to_its_country_unless_another_region_is_stated(tmp_path: Path) -> None:
    facts = store(tmp_path, fact("timezone", {"zones": ["Atlantic/Canary"]}, region="ES-CN"))
    assert region_country(facts, "What time is it in the Canary Islands?") == "ES"
    assert region_country(facts, "What time is it in Canary Islands, Ontario?") is None


def test_the_application_has_no_facts_without_a_database(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.features.accounts import database
    from backend.app.services.api_context_service import ApiContextService

    database.engine.cache_clear()
    monkeypatch.setenv("DATABASE_URL", "")
    assert ApiContextService().fact_store is None
    text, facts = fact_answer(None, "currency", "JP", "en")
    assert facts == [] and "won't guess" in text
    database.engine.cache_clear()
