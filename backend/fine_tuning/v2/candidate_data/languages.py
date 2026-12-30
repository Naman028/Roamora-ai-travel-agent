"""Languages, city names, date forms and the line formats of the training texts."""
from __future__ import annotations

from dataclasses import dataclass

from backend.fine_tuning.v2.contracts import LanguageCode

LANGUAGE_ORDER: tuple[LanguageCode, ...] = ("en", "de", "fr", "it", "pt", "hi", "es", "th")


def by_language(*values: str) -> dict[LanguageCode, str]:
    return dict(zip(LANGUAGE_ORDER, values, strict=True))


CITIES: dict[str, dict[LanguageCode, str]] = {
    "Rome": by_language("Rome", "Rom", "Rome", "Roma", "Roma", "रोम", "Roma", "โรม"),
    "Lisbon": by_language("Lisbon", "Lissabon", "Lisbonne", "Lisbona", "Lisboa", "लिस्बन", "Lisboa", "ลิสบอน"),
    "Vienna": by_language("Vienna", "Wien", "Vienne", "Vienna", "Viena", "वियना", "Viena", "เวียนนา"),
    "Tokyo": by_language("Tokyo", "Tokio", "Tokyo", "Tokyo", "Tóquio", "टोक्यो", "Tokio", "โตเกียว"),
    "Prague": by_language("Prague", "Prag", "Prague", "Praga", "Praga", "प्राग", "Praga", "ปราก"),
    "Dublin": by_language("Dublin", "Dublin", "Dublin", "Dublino", "Dublin", "डबलिन", "Dublín", "ดับลิน"),
    "Oslo": by_language("Oslo", "Oslo", "Oslo", "Oslo", "Oslo", "ओस्लो", "Oslo", "ออสโล"),
    "Munich": by_language("Munich", "München", "Munich", "Monaco di Baviera", "Munique", "म्यूनिख", "Múnich", "มิวนิก"),
}
TOMORROW = by_language("tomorrow", "morgen", "demain", "domani", "amanhã", "कल", "mañana", "พรุ่งนี้")
RAIN = by_language("light rain", "leichter Regen", "pluie légère", "pioggia leggera", "chuva fraca", "हल्की बारिश", "lluvia ligera", "ฝนตกเล็กน้อย")
CLEAR = by_language("clear sky", "klarer Himmel", "ciel dégagé", "cielo sereno", "céu limpo", "साफ़ आसमान", "cielo despejado", "ท้องฟ้าแจ่มใส")
MORE_CITIES: dict[str, dict[LanguageCode, str]] = {
    "Paris": by_language("Paris", "Paris", "Paris", "Parigi", "Paris", "पेरिस", "París", "ปารีส"),
    "Athens": by_language("Athens", "Athen", "Athènes", "Atene", "Atenas", "एथेंस", "Atenas", "เอเธนส์"),
    "Seoul": by_language("Seoul", "Seoul", "Séoul", "Seul", "Seul", "सियोल", "Seúl", "โซล"),
    "Copenhagen": by_language("Copenhagen", "Kopenhagen", "Copenhague", "Copenaghen", "Copenhague", "कोपेनहेगन", "Copenhague", "โคเปนเฮเกน"),
}
MONTHS: dict[int, dict[LanguageCode, str]] = {
    11: by_language("November", "November", "novembre", "novembre", "novembro", "नवंबर", "noviembre", "พฤศจิกายน"),
    12: by_language("December", "Dezember", "décembre", "dicembre", "dezembro", "दिसंबर", "diciembre", "ธันวาคม"),
}
DAY_FORMAT = by_language("{} {}", "{}. {}", "{} {}", "{} {}", "{} de {}", "{} {}", "{} de {}", "{} {}")


@dataclass(frozen=True)
class ReviewLanguage:
    conversation: tuple[str, str]
    weather: tuple[str, str]
    places: tuple[str, str]
    clarification: tuple[str, str]
    budget: tuple[str, str]
    grounding: tuple[str, str]
    planning: tuple[str, str]
    failure: tuple[str, str]
    question: tuple[str, str]
    help: str


def parse_questions(block: str) -> dict[str, tuple[str, str]]:
    rows = [[part.strip() for part in line.split("|")] for line in block.strip().splitlines()]
    parsed = {family: (question, answer) for family, question, answer in rows}
    if len(parsed) != len(rows):
        raise ValueError("duplicate_question_family")
    return parsed


def parse_travel(block: str) -> tuple[list[tuple[str, str, tuple[str, ...]]], dict[str, str]]:
    """(cell, question, extra columns) in order, and the shared answers."""
    questions: list[tuple[str, str, tuple[str, ...]]] = []
    answers: dict[str, str] = {}
    for line in filter(None, block.splitlines()):
        parts = [part.strip() for part in line.split("|")]
        if parts[0].startswith("= "):
            answers[parts[0][2:]] = parts[1]
        else:
            questions.append((parts[0], parts[1], tuple(parts[2:])))
    return questions, answers
