"""The local model turns "make day 2 calmer" into one command for the day planner. It never changes a plan itself.

It can only pick from commands that are possible for this plan: existing days and stops, and amounts the user wrote.
The user then sees a preview and decides.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any
from uuid import UUID

from pydantic import TypeAdapter

from backend.app.features.planner.contracts import Itinerary, Operation, PlanEdit, Stop, Undo

MAX_LISTED = 40  # stops shown to the model
NOTHING = "question"
APP = "app"  # about the app's own buttons and screens, which the chat cannot operate
CITY = "city"  # the whole trip should go somewhere else
SHOW = "show"  # the plan as it is now

PROMPT = """You turn a traveller's request about a trip plan into one command. Do not answer. Write only the command.

Commands:
rest N = day N becomes a rest day, a free day, a day to relax or do nothing
lighter N = fewer things on day N, calmer, less tiring
norest N = day N is no rest day any more
remove sK = take stop sK out; replace sK = another place instead of stop sK
move sK N = put stop sK on day N
lock sK = keep stop sK fixed; unlock sK = stop sK may change again
replan N = plan day N again
budget A = the whole trip may cost A
pace relaxed, pace normal, pace full = how much to do each day
undo = take the last change back
city = the trip should go to another city instead
show = show the whole plan, the days or the budget again
app = about using this app or its screen: tabs, buttons, sliders, map view, menus, phone, testing, saving
question = everything else: questions, thanks, hotels, flights, deleting whole days, or a request that fits no command or names no clear day or stop"""

EXAMPLES: tuple[tuple[str, str, str], ...] = (
    ("day 1: s1 City walk, s2 Art museum\nday 2: s3 Harbour, s4 Dinner", "Make day 2 calmer", "lighter 2"),
    ("day 1: s1 City walk, s2 Art museum\nday 2: s3 Harbour, s4 Dinner", "Wir wollen das Museum nicht, etwas anderes bitte", "replace s2"),
    ("day 1: s1 Castle\nday 2: s2 Beach\nday 3: s3 Market", "On a plus que 450 euros en tout", "budget 450"),
    ("day 1: s1 Castle\nday 2: s2 Beach\nday 3: s3 Market", "Pon la playa el tercer día", "move s2 3"),
    ("day 1: s1 Castle\nday 2: s2 Beach\nday 3: s3 Market", "Il secondo giorno vogliamo solo riposare", "rest 2"),
    ("day 1: s1 Castle\nday 2: s2 Beach\nday 3: s3 Market", "Make day 1 a rest day", "rest 1"),
    ("day 1: s1 Castle\nday 2: s2 Beach\nday 3: s3 Market", "Find us another hotel", "question"),
    ("day 1: s1 Castle\nday 2: s2 Beach", "Will it rain tomorrow?", "question"),
    ("day 1: s1 Castle\nday 2: s2 Beach", "Uns bleiben nur 700 Euro", "budget 700"),
    ("day 1: s1 Castle\nday 2: s2 Beach", "O castelo já está reservado, não mude", "lock s1"),
    ("day 1: s1 Castle\nday 2: s2 Beach", "समुद्र तट हटा दो", "remove s2"),
    ("day 1: s1 Castle\nday 2: s2 Beach", "ย้อนกลับการเปลี่ยนแปลงล่าสุด", "undo"),
    ("day 1: s1 Castle\nday 2: s2 Beach", "Non, reviens à la version précédente", "undo"),
    ("day 1: s1 Castle\nday 2: s2 Beach", "Montre-moi le programme complet", "show"),
    ("day 1: s1 Castle\nday 2: s2 Beach", "What does the castle cost?", "question"),
    ("day 1: s1 Castle\nday 2: s2 Beach", "Can you change something?", "question"),
    ("day 1: s1 Castle\nday 2: s2 Beach", "Everything is too much, slow the whole trip down", "pace relaxed"),
    ("day 1: s1 Castle\nday 2: s2 Beach", "Wie wäre es stattdessen mit Oslo?", "city"),
    ("day 1: s1 Castle\nday 2: s2 Beach", "Click on the second tab and scroll down", "app"),
    ("day 1: s1 Castle\nday 2: s2 Beach", "Abre el menú y cambia de pestaña", "app"),
    ("day 1: s1 Castle\nday 2: s2 Beach", "Zum nächsten Tag blättern", "app"),
    ("day 1: s1 Castle\nday 2: s2 Beach", "Grazie, va benissimo così", "question"),
    ("day 1: s1 Castle\nday 2: s2 Beach", "I don't like beaches", "question"),
)

Command = PlanEdit | Undo
# Without this the model picks some day for "press the plan again button". Names of days in the eight languages.
NAMED_DAY = re.compile(
    r"\d|\b(?:one|two|three|four|five|six|seven|first|second|third|fourth|fifth|sixth|seventh|last|final|today|tomorrow|every|all)\b"
    r"|\b(?:eins|zwei|drei|vier|fünf|sechs|sieben|erste|zweite|dritte|vierte|fünfte|sechste|siebte|letzte|heute|morgen|jede|alle)"
    r"|\b(?:deux|trois|quatre|cinq|sept|premi[eè]r|second|deuxi|troisi|quatri|cinqui|sixi|septi|derni|demain|chaque|tous)"
    r"|\b(?:due|tre|quattro|cinque|sei|sette|prim|terz|quart|quint|sest|settim|ultim|domani|ogni|tutti)"
    r"|\b(?:dois|três|cinco|seis|sete|segund|terceir|sext|sétim|últim|amanhã|todos)"
    r"|\b(?:dos|tres|cuatro|siete|tercer|cuart|séptim|mañana|cada)"
    r"|पहल|दूसर|तीसर|चौथ|पाँच|पांच|छठ|सात|आखिर|आख़िर|अंतिम|कल|हर|दो|तीन|चार|แรก|หนึ่ง|สอง|สาม|สี่|ห้า|หก|เจ็ด|สุดท้าย|พรุ่งนี้|ทุก",
    re.IGNORECASE,
)


# A meal is no "activity": "the afternoon activity" means the sight after lunch.
_ACTIVITY = re.compile(
    r"\bactivit|\battraction|\bsights?\b|aktivität|sehenswürdigkeit|attivit|attrazion|actividad|atracci|atividade|atraç|गतिविधि|กิจกรรม|สถานที่ท่องเที่ยว", re.IGNORECASE
)


_PARTS = {  # Spanish and Portuguese have one word for afternoon and evening
    "morning": re.compile(r"\bmorning|vormittag|\bmorgens\b|\bmatin|\bmattin|\bmanhã|por la mañana|सुबह|เช้า", re.IGNORECASE),
    "afternoon": re.compile(r"\bafternoon|nachmittag|après-midi|pomerig|\btarde|दोपहर|บ่าย", re.IGNORECASE),
    "evening": re.compile(r"\bevening|\babend|\bsoir|\bsera\b|\bnoite|\bnoche|शाम|เย็น", re.IGNORECASE),
}


def _part(stop: Stop) -> str:
    return "" if stop.start is None else "morning" if stop.start < 12 * 60 else "afternoon" if stop.start < 18 * 60 else "evening"  # as the cards show it


def amounts(message: str) -> list[int]:
    """Whole euro amounts the user wrote: "1.200", "1,200 euros", "450"."""
    found = []
    for text in re.findall(r"\d{1,3}(?:[.,\s]\d{3})+(?!\d)|\d{2,6}", message):
        value = int(re.sub(r"\D", "", text))
        if 10 <= value <= 1_000_000 and value not in found:
            found.append(value)
    return found


def _stops(itinerary: Itinerary) -> dict[str, tuple[UUID, int]]:
    ids = [(stop.id, day) for day, item in enumerate(itinerary.days) for stop in item.stops]
    return {f"s{number}": pair for number, pair in enumerate(ids[:MAX_LISTED], 1)}


def listing(itinerary: Itinerary) -> str:
    """What the model sees of the plan. Titles are shortened and put on one line, so a title cannot add lines."""
    titles = {stop.id: " ".join(stop.title.split())[:50] + _when(stop) for day in itinerary.days for stop in day.stops}
    named: dict[int, list[str]] = {day: [] for day in range(len(itinerary.days))}
    for name, (stop_id, day) in _stops(itinerary).items():
        named[day].append(f"{name} {titles[stop_id]}")
    return "\n".join(f"day {day + 1}: {', '.join(items) or 'empty'}" for day, items in named.items())


def _when(stop: Stop) -> str:
    """ "The afternoon activity" is one stop only if the model sees the time and which stops are meals."""
    said = " ".join(filter(None, [_part(stop), "meal" if stop.place and stop.place.category == "food" else "activity"]))
    return f" ({said})"


def options(itinerary: Itinerary, message: str, any_day: bool = False) -> list[str]:
    """``any_day``: "more museums" is a wish for a day the user need not name."""
    days, stops = range(1, len(itinerary.days) + 1), _stops(itinerary)
    locked = {stop.id for day in itinerary.days for stop in day.stops if stop.locked}
    parts = [part for part, words in _PARTS.items() if words.search(message)]
    other = {
        stop.id
        for day in itinerary.days
        for stop in day.stops
        if _ACTIVITY.search(message) and stop.place and stop.place.category == "food" or len(parts) == 1 and stop.start is not None and _part(stop) != parts[0]
    }
    named = days if any_day or len(days) == 1 or NAMED_DAY.search(message) else ()
    return [
        NOTHING,
        APP,
        CITY,
        SHOW,
        "undo",
        *(f"pace {pace}" for pace in ("relaxed", "normal", "full")),
        *(f"budget {amount}" for amount in amounts(message)),
        # Ending a rest or a lock that is not there would do nothing, and the model mixes them up with their opposites.
        *(f"{word} {day}" for word in ("rest", "lighter", "norest", "replan") for day in named if word != "norest" or itinerary.days[day - 1].rest != "none"),
        *(
            f"{word} {stop}"
            for word in ("remove", "replace", "lock", "unlock")
            for stop, (stop_id, _) in stops.items()
            if stop_id not in other and (word != "unlock" or stop_id in locked)
        ),
        *(f"move {stop} {day}" for stop, (_, now) in stops.items() for day in days if day != now + 1),
    ]


class OptionGrammar:
    """Exactly one line out of a fixed list."""

    def __init__(self, allowed: list[str]) -> None:
        self.allowed = [f"{option}\n" for option in allowed]

    def check(self, text: str) -> str:
        return "complete" if text in self.allowed else "partial" if any(option.startswith(text) for option in self.allowed) else "invalid"


def messages(plan: str, message: str) -> list[dict[str, str]]:
    turns = [{"role": "system", "content": PROMPT}]
    for example, request, command in EXAMPLES:
        turns += [{"role": "user", "content": f"{example}\n\nRequest: {request}"}, {"role": "assistant", "content": command}]
    return [*turns, {"role": "user", "content": f"{plan}\n\nRequest: {message}"}]


CITIES: tuple[tuple[str, str], ...] = (
    ("Four days in Oslo and Bergen, please", "Oslo, Bergen"),
    ("Plan a week in Madrid with museums and tapas", "Madrid"),
    ("Von Hamburg nach Prag, drei Tage", "Prag"),
    ("Un viaggio di 6 giorni tra Napoli, Bari e Lecce", "Napoli, Bari, Lecce"),
    ("Trois jours à Lyon, j'aime le Vieux Lyon et le parc de la Tête d'Or", "Lyon"),
    ("Two weeks across Japan", "none"),
    ("Plan 3 days in New York and see the Statue of Liberty", "New York"),
    ("दिल्ली और आगरा की पाँच दिन की यात्रा", "दिल्ली, आगरा"),
    ("เที่ยวเชียงใหม่ 3 วัน ชอบวัดและตลาด", "เชียงใหม่"),
    ("Plan a trip for my parents", "none"),
)
WISHES: tuple[tuple[str, str], ...] = (
    ("museums: Plan 2 days in Oslo. I love museums.", "want"),
    ("museums: Plan 2 days in Oslo. I hate museums.", "avoid"),
    ("parks: Drei Tage Prag, bitte keine Parks", "avoid"),
    ("food: Trois jours à Lyon, surtout la cuisine", "want"),
    ("shopping: Due giorni a Bari senza shopping", "avoid"),
    ("history: Madrid, nos encanta la historia", "want"),
    ("museums: दिल्ली, संग्रहालय मुझे पसंद नहीं", "avoid"),
    ("museums: เชียงใหม่ 2 วัน อยากดูพิพิธภัณฑ์", "want"),
    ("parks: No museums, but lots of parks", "want"),
    ("museums: No museums, but lots of parks", "avoid"),
    ("food: Bergen, above all food", "want"),
    ("museums: Encore plus de musées", "want"),
    ("shopping: Bergen with beaches but no shopping", "avoid"),
)


DETAILS: tuple[tuple[str, str], ...] = (
    ("What can I see in Oslo?", "list"),
    ("Is the Prado free on Sundays?", "detail"),
    ("Wo kann man in Prag gut essen?", "list"),
    ("Muss man für den Eiffelturm Tickets reservieren?", "detail"),
    ("Que visiter à Lyon ?", "list"),
    ("La torre di Pisa è aperta oggi?", "detail"),
    ("जयपुर में क्या देखें?", "list"),
    ("ताजमहल कल खुला है?", "detail"),
    ("วัดโพธิ์เปิดกี่โมง", "detail"),
    ("Famous sights in Madrid", "list"),
)


class CopyGrammar:
    """ "none", or names copied from the message, separated by commas."""

    def __init__(self, message: str) -> None:
        self.message = " ".join(message.split()).casefold()

    def check(self, text: str) -> str:
        done, last = text.endswith("\n"), text.removesuffix("\n")
        if "\n" in last or "none".startswith(last.casefold()):
            return "complete" if done and last == "none" else "invalid" if done or "\n" in last else "partial"
        *names, now = last.split(",")
        if any(not self._copied(name) for name in names) or len(names) > 7:
            return "invalid"
        if not self._copied(now) if done else not self._starts(now):
            return "invalid"
        return "complete" if done else "partial"

    def _starts(self, text: str) -> bool:
        """Only at the start of a word: "Rav" is no part of a name because "travel" was written. Thai has no spaces."""
        text = text.strip().casefold()
        return not text or re.search(rf"(?<![^\W\u0e00-\u0e7f]){re.escape(text)}", self.message) is not None

    def _copied(self, text: str) -> bool:
        text = text.strip().casefold()
        return bool(text) and re.search(rf"(?<![^\W\u0e00-\u0e7f]){re.escape(text)}(?![^\W\u0e00-\u0e7f])", self.message) is not None


def city_messages(message: str) -> list[dict[str, str]]:
    return _shots(
        "Which cities should the trip visit? Copy their names from the message, separated by commas. "
        "Leave out where the trip starts, countries, and sights inside a city. Write none if no city is named.",
        CITIES,
        message,
    )


def wish_messages(topic: str, message: str) -> list[dict[str, str]]:
    return _shots("Does the traveller want this on the trip, or avoid it? Write want or avoid.", WISHES, f"{topic}: {message}")


def detail_messages(message: str) -> list[dict[str, str]]:
    return _shots(
        "Does the traveller want a list of places to see or eat at, or one detail about a certain place, such as whether it is open, free or "
        "crowded, its price or its tickets? Write list or detail.",
        DETAILS,
        message,
    )


def _shots(task: str, examples: tuple[tuple[str, str], ...], message: str) -> list[dict[str, str]]:
    turns = [{"role": "system", "content": task}]
    for request, reply in examples:
        turns += [{"role": "user", "content": request}, {"role": "assistant", "content": reply}]
    return [*turns, {"role": "user", "content": message}]


def to_operation(command: str, itinerary: Itinerary, best_place: Callable[[UUID], str | None]) -> Command | None:
    """``None`` if the command is no change, or a replacement has no fitting place."""
    word, *rest = command.split()
    stops = _stops(itinerary)
    if word in (NOTHING, APP, CITY, SHOW):
        return None
    if word == "undo":
        return Undo()
    if word in ("rest", "lighter", "norest"):
        return _edit(op="set_rest", day=int(rest[0]) - 1, rest={"rest": "full", "lighter": "half", "norest": "none"}[word])
    if word == "replan":
        return _edit(op="replan", days=[int(rest[0]) - 1])
    if word == "budget":
        total, before = int(rest[0]) * 100, itinerary.budget.areas
        planned = sum(before.values())
        # The shares per area shrink with the total, or they would no longer fit.
        areas = {area: cents * total // planned for area, cents in before.items()} if planned > total else before
        return _edit(op="set_budget", budget={"total_cents": total, "areas": areas})
    if word == "pace":
        return _edit(op="set_preferences", preferences=itinerary.preferences.model_copy(update={"pace": rest[0]}).model_dump())
    stop_id = stops[rest[0]][0]
    if word == "replace":
        place = best_place(stop_id)
        return _edit(op="replace", stop_id=stop_id, place_id=place) if place else None
    if word == "move":
        return _edit(op="move", stop_id=stop_id, day=int(rest[1]) - 1)
    if word == "remove":
        return _edit(op="remove", stop_id=stop_id)
    return _edit(op="set_lock", stop_id=stop_id, locked=word == "lock")


_ANY: TypeAdapter[Any] = TypeAdapter(Operation)


def _edit(**fields: object) -> Command:
    return _ANY.validate_python(fields)
