"""The local model turns "make day 2 calmer" into one command for the day planner. It never changes a plan itself.

It can only pick from commands that are possible for this plan: existing days and stops, and amounts the user wrote.
The user then sees a preview and decides.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from uuid import UUID

from pydantic import TypeAdapter

from backend.app.features.planner.contracts import Itinerary, Operation, PlanEdit, Undo

MAX_LISTED = 40  # stops shown to the model
NOTHING = "question"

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
    ("day 1: s1 Castle\nday 2: s2 Beach", "What does the castle cost?", "question"),
    ("day 1: s1 Castle\nday 2: s2 Beach", "Can you change something?", "question"),
    ("day 1: s1 Castle\nday 2: s2 Beach", "Everything is too much, slow the whole trip down", "pace relaxed"),
)

Command = PlanEdit | Undo
ReadCommand = Callable[[str, str, list[str]], str]  # (listing, message, options) -> one of the options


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
    titles = {stop.id: " ".join(stop.title.split())[:50] for day in itinerary.days for stop in day.stops}
    named: dict[int, list[str]] = {day: [] for day in range(len(itinerary.days))}
    for name, (stop_id, day) in _stops(itinerary).items():
        named[day].append(f"{name} {titles[stop_id]}")
    return "\n".join(f"day {day + 1}: {', '.join(items) or 'empty'}" for day, items in named.items())


def options(itinerary: Itinerary, message: str) -> list[str]:
    days, stops = range(1, len(itinerary.days) + 1), _stops(itinerary)
    return [
        NOTHING, "undo", *(f"pace {pace}" for pace in ("relaxed", "normal", "full")), *(f"budget {amount}" for amount in amounts(message)),
        *(f"{word} {day}" for word in ("rest", "lighter", "norest", "replan") for day in days),
        *(f"{word} {stop}" for word in ("remove", "replace", "lock", "unlock") for stop in stops),
        *(f"move {stop} {day}" for stop, (_, now) in stops.items() for day in days if day != now + 1)]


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


def to_operation(command: str, itinerary: Itinerary, best_place: Callable[[UUID], str | None]) -> Command | None:
    """``None`` if the command is no change, or a replacement has no fitting place."""
    word, *rest = command.split()
    stops = _stops(itinerary)
    if word == NOTHING:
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


_ANY = TypeAdapter(Operation)


def _edit(**fields: object) -> Command:
    return _ANY.validate_python(fields)


