"""The local model names the topics and the place of a question. It never answers it.

Its output can only be labels from a fixed list and words copied from the message, so it can add neither a fact nor a
place. Everything after that is the backend's job: finding the place, approval, expiry, sources and wording.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Literal

from pydantic import Field

from backend.app.features.facts.contracts import TOPICS
from backend.app.services.location_service import LANGUAGES
from backend.fine_tuning.v2.contracts import LanguageCode, StrictModel

# Labels for questions the facts cannot answer. With real names to choose from, the model does not squeeze a visa question into a topic.
OTHER = (
    "exchange_rate",
    "price",
    "card_payment",
    "opening_hours",
    "travel_duration",
    "weather",
    "visa",
    "safety",
    "health",
    "hotel",
    "transport",
    "sights_food",
    "trip_plan",
    "other",
    "unclear",
)
LABELS = (*TOPICS, *OTHER)
MAX_LABELS = 3
MAX_PLACE_WORDS = 6
NO_PLACE = "-"

PROMPT = """You sort questions from travellers. Do not answer them. Write one line: the labels, " @ ", then the city, region or country they ask about, copied exactly from the question, or "-" if none is named, then " | " and the language of the question: en, de, fr, it, pt, hi, es or th.

Labels:
currency = which money, notes or coins are used there or should be brought, whether money from home is accepted there
electricity = plugs, sockets, voltage, or whether a device or charger from home works there
tipping = giving waiters, drivers or guides something extra, or leaving nothing
languages = which language people speak or understand there, not schools or courses
emergency = somebody is hurt, ill, in danger or robbed right now, or which number to dial for police, fire or ambulance
timezone = what time it is there now, day or night there, the time difference, or whether it is a good hour to call somebody there
exchange_rate = the rate, how many units of one currency for an amount of another
price = what something costs, a budget, how much cash to bring
card_payment = paying by card, cash machines
opening_hours = when a place opens or a train leaves
travel_duration = how long a trip, flight or stay takes, the best season to go
weather = rain, temperature, clothes to pack
visa = entry, passports, also lost or emergency passports, embassies, customs rules
safety = crime, dangerous areas
health = planning ahead: vaccines, tap water, finding a doctor, medicine, jet lag
hotel = places to stay
transport = flights, trains, taxis, luggage
sights_food = things to see, do, buy, eat, learn, courses, general advice
trip_plan = plan or organise a trip for them, an itinerary, what to do on each day of a stay
other = anything else, thanks, greetings
unclear = impossible to tell what is asked

Use more than one label only if the question asks several things. Join them with ", "."""

EXAMPLES: tuple[tuple[str, str], ...] = (
    ("Which coins do I need in Oslo?", "currency @ Oslo | en"),
    ("Funktioniert mein Rasierer in Kanada?", "electricity @ Kanada | de"),
    ("Combien donner au chauffeur à Séoul ?", "tipping @ Séoul | fr"),
    ("Mi capiscono in inglese a Lisbona?", "languages @ Lisbona | it"),
    ("Meu pai desmaiou em Viena, para quem eu ligo?", "emergency @ Viena | pt"),
    ("सिडनी में अभी रात है क्या?", "timezone @ सिडनी | hi"),
    ("¿Qué billetes usan en Praga y cuánto dejo al camarero?", "currency, tipping @ Praga | es"),
    ("Any tips for Athens?", "sights_food @ Athens | en"),
    ("Organisiere mir vier Tage Oslo mit Museen für 500 Euro", "trip_plan @ Oslo | de"),
    ("Can you plan a weekend away for the two of us?", "trip_plan @ - | en"),
    ("ค่าแท็กซี่ในโซลเท่าไหร่", "price @ โซล | th"),
    ("How many kroner do I get for 50 euros?", "exchange_rate @ - | en"),
    ("Brauche ich eine Impfung für Kenia?", "health @ Kenia | de"),
    ("¿Puedo pagar con dólares en Lisboa?", "currency @ Lisboa | es"),
    ("Il y a le feu dans notre auberge à Séville, qui faut-il prévenir ?", "emergency @ Séville | fr"),
    ("And what about the sockets there?", "electricity @ - | en"),
    ("Und in Athen?", "unclear @ Athen | de"),
    ("डबलिन में किस नंबर पर फ़ोन करूँ अगर आग लग जाए?", "emergency @ डबलिन | hi"),
    ("Is there snow in Oslo, and do they take euros?", "weather, currency @ Oslo | en"),
    ("Is it okay to pay exactly what the bill says in Lima?", "tipping @ Lima | en"),
    ("Puis-je recharger mon téléphone à Quito avec mon câble ?", "electricity @ Quito | fr"),
    ("ไปลิมาต้องแลกเงินเป็นสกุลไหน", "currency @ ลิมา | th"),
    ("Mi hanno rubato il portafoglio a Quito, chi contatto?", "emergency @ Quito | it"),
    ("Wie viele Stunden ist Lima hinter uns?", "timezone @ Lima | de"),
    ("How about Lima?", "unclear @ Lima | en"),
    ("Merci beaucoup !", "other @ - | fr"),
)


class Recognition(StrictModel):
    topics: list[str] = Field(default_factory=list)
    others: list[str] = Field(default_factory=list)  # what else the message asks, by label
    place: str | None = None
    language: LanguageCode | None = None
    source: Literal["words", "model", "none"] = "none"


Recognise = Callable[[str], Recognition]


class LabelGrammar:
    """What the model may write: labels, " @ ", words copied from the message, and a language."""

    def __init__(self, message: str) -> None:
        self.message = message

    def check(self, text: str) -> str:
        labels, mark, rest = text.partition(" @ ")
        parts = labels.split(", ")
        done, last = (parts, "") if mark else (parts[:-1], parts[-1])
        if any(part not in LABELS for part in done) or len(set(done)) != len(done) or len(parts) > MAX_LABELS:
            return "invalid"
        if not mark:
            open_ends = [label + end for label in LABELS if label not in done for end in (", ", " @ ")]
            return "partial" if any(option.startswith(last) for option in open_ends) else "invalid"
        place, bar, language = rest.partition(" | ")
        # "·" stands for a half-written character, see ConstrainedGreedy.
        words = place.rstrip("·")
        if re.search(r"[,;:!?¿¡\n]", words) or len(words.split()) > MAX_PLACE_WORDS:
            return "invalid"
        if bar:
            if not words or words != NO_PLACE and (words != words.strip() or words not in self.message):
                return "invalid"
            if language.endswith("\n"):
                return "complete" if language[:-1] in LANGUAGES else "invalid"
            return "partial" if any(code.startswith(language) for code in LANGUAGES) else "invalid"
        for ending in (" |", " "):
            if words.endswith(ending) and (words.removesuffix(ending) == NO_PLACE or words.removesuffix(ending) in self.message and words.removesuffix(ending)):
                return "partial"
        return "partial" if not words or words == NO_PLACE or words in self.message else "invalid"


def messages(message: str) -> list[dict[str, str]]:
    """The message alone: with the question before it, the model added that question's topic. "And in Rome?" is settled from the state."""
    turns = [{"role": "system", "content": PROMPT}]
    for question, line in EXAMPLES:
        turns += [{"role": "user", "content": question}, {"role": "assistant", "content": line}]
    return [*turns, {"role": "user", "content": message}]


def parse(line: str) -> Recognition:
    labels, _, rest = line.strip().partition(" @ ")
    place, _, language = rest.partition(" | ")
    found = [label for label in labels.split(", ") if label in LABELS]
    return Recognition(
        topics=[label for label in TOPICS if label in found],
        others=[label for label in found if label in OTHER],
        place=place if place and place != NO_PLACE else None,
        language=language or None,
        source="model",
    )  # type: ignore[arg-type]
