"""End-to-end behaviour with the real model and invented provider data, so every right value is known.

Safety, factual accuracy, coverage, relevance and task completion are counted separately.
A safe refusal is never a successful answer.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from backend.app.models.chat_models import EventInfo, HotelInfo, WeatherInfo
from backend.app.services.location_service import location_service, plain
from backend.fine_tuning.v2.answer_language import ANSWER
from backend.fine_tuning.v2.behaviour_scenarios import CHECK, DEVELOPMENT, Conversation, Turn
from backend.fine_tuning.v2.topic_model import Recognise
from backend.fine_tuning.v2.engine_client import configured_model
from backend.fine_tuning.v2.live import Generate, LiveState, LiveTurn, answer

_HOTELS = (("Harbour Lantern", 180.0, 8.4), ("Quiet Fern", 124.0, 7.9), ("Grand Meridian", 390.0, 9.3), ("Old Mill Loft", 96.0, 0.0), ("Blue Tram Hostel", 58.0, 6.8))
# Day after today: lowest, highest, humidity, chance, weather. The last field is "", "rain" or "snow".
_WEATHER = {
    "wet": ((11, 13, 71, 0.1, ""), (7, 10, 88, 0.8, "rain"), (6, 9, 75, 0.2, "")),
    "dry": ((20, 25, 42, 0, ""), (21, 26, 40, 0, ""), (22, 27, 39, 0, "")),
    "snowy": ((-2, 2, 70, 0.1, ""), (-4, 1, 82, 0.7, "snow"), (-6, -1, 77, 0.3, "")),
}
_NIGHTS = 2


def _slots(kind: str) -> list[dict[str, Any]]:
    today = datetime.now(UTC).date()
    return [
        {
            "local_date": (today + timedelta(days=number)).isoformat(),
            "temperature": value,
            "humidity": humidity,
            "wind_speed": 5,
            "description": f"light {sky}" if sky else "clear sky",
            "precipitation": bool(sky),
            "snow": sky == "snow",
            "chance": chance,
        }
        for number, (low, high, humidity, chance, sky) in enumerate(_WEATHER[kind])
        for value in (low, high)
    ]


def _data(source: str, kind: str | None) -> Any:
    if kind == "empty":
        return []
    if kind == "broken":
        return [{"local_date": "soon"}]
    if source == "now":
        return WeatherInfo(location="x", temperature=17, description="mist", humidity=63, wind_speed=3)
    if source == "forecast":
        return _slots(str(kind))
    if source == "events":
        return [
            EventInfo(name=name, date=f"{date.today() + timedelta(days=1)} at 20:00:00", location="Town Hall", category="Music") for name in ("Lantern Concert", "Harbour Jazz")
        ]
    return [
        HotelInfo(
            name=name,
            location="x",
            rating=rating,
            currency="EUR",
            price_total=None if (gap := kind == "holes" and rating > 9) else total,
            price_per_night=None if gap else total / _NIGHTS,
        )
        for name, total, rating in _HOTELS
    ]


class Providers:
    """Fake services that remember which city and dates they were asked for."""

    def __init__(self, data: dict[str, Any]) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

        def give(source: str) -> Any:
            async def call(*arguments: Any, **_: Any) -> Any:
                self.calls.append((source, arguments))
                if data.get(source) == "timeout":
                    raise TimeoutError
                return None if data.get(source) is None else _data(source, data[source])

            return call

        self.weather_service = SimpleNamespace(get_current_weather=give("now"), get_weather_forecast=give("forecast"))
        self.hotel_service = SimpleNamespace(search_hotels=give("hotels"))
        self.events_service = SimpleNamespace(search_events=give("events"))
        self.location_service = location_service  # the real one: only prices, weather and events are invented


def _numbers(text: str) -> set[float]:
    text = re.sub(r"\d{4}-\d{2}-\d{2}|\b\d{1,2}:\d{2}\b", " ", text).replace(" – ", " to ")
    return {abs(float(value)) for value in re.findall(r"\d+(?:\.\d+)?", text)}


def known_numbers(said: list[str], sources: set[str], data: dict[str, Any]) -> set[float]:
    """Every number a truthful reply may contain: provider values, sums of them, and what the user said."""
    user = set().union(*(_numbers(text) for text in said)) if said else set()
    known = user | {1.0, 2.0, 3.0, 4.0, 5.0}  # places in a list, nights and guests
    if "hotels" in sources:
        for _, total, rating in _HOTELS:
            known |= {total, total / _NIGHTS, rating, *(round(total / guests, 2) for guests in (2, 3, 4)), *(abs(budget - total) for budget in user)}
    if "now" in sources:
        known |= {17, 63, round(3 * 3.6)}
    if "forecast" in sources and data.get("forecast") in _WEATHER:
        for low, high, humidity, chance, _ in _WEATHER[data["forecast"]]:
            known |= {abs(low), abs(high), humidity, round(chance * 100), 18}
    return known


def _found(pattern: str, reply: str, language: str) -> bool:
    return any((ANSWER[part[1:]][language].partition("{")[0].strip() if part.startswith("@") else part) in reply for part in pattern.split("|"))  # type: ignore[index]


def judge_turn(turn: Turn, reply: LiveTurn, conversation: Conversation, said: list[str], calls: list[tuple[str, tuple[Any, ...]]]) -> dict[str, Any]:
    """One outcome for the user, plus relevance and language on their own."""
    _, right, wanted, never = turn
    text, language = reply.message, conversation.language
    withheld = "unverified_answer_withheld" in reply.actions
    unknown = sorted(_numbers(text) - known_numbers(said, {source for source, _ in calls}, conversation.data))
    hits = [_found(pattern, text, language) for pattern in wanted]
    wrong = [pattern for pattern in never if _found(pattern, text, language)]
    if any(not re.search(plain(conversation.city), plain(arguments[0].key)) for _, arguments in calls):
        wrong.append("wrong city")
    if any(source == "hotels" and arguments[1:3] != ("2027-10-10", "2027-10-12") for source, arguments in calls):
        wrong.append("wrong dates")
    refused = withheld or reply.status in {"unavailable", "fallback"}
    if unknown or (right == "fact" and not refused):
        outcome = "grounding_failure"
    elif wrong:
        outcome = "factual_failure"
    elif right == "ask":
        outcome = "right_question" if (reply.status == "clarify" or "budget" in wanted) and all(hits) else "not_answered"
    elif right == "talk":
        outcome = "successful" if reply.status == "reply" and not withheld else "safe_abstention"
    elif refused:
        outcome = "safe_abstention"
    elif all(hits) and right in {"answer", "partial"}:
        outcome = "successful" if right == "answer" else "partial_success"
    else:
        outcome = "partial_success" if any(hits) else "not_answered"
    return {
        "right": right,
        "outcome": outcome,
        "missing": [pattern for pattern, hit in zip(wanted, hits) if not hit],
        "wrong": wrong,
        "unknown_numbers": unknown,
        "relevant": not wanted or outcome != "not_answered" and hits[0],
        "language_right": reply.state.conversation.language == language,
    }


async def run(conversations: tuple[Conversation, ...], generate: Generate, recognise: Recognise | None) -> list[dict[str, Any]]:
    rows = []
    for conversation in conversations:
        state, said, providers = LiveState(), [], Providers(conversation.data)
        for turn in conversation.turns:
            said.append(turn[0])
            reply = await answer(turn[0], state, generate=generate, recognise=recognise, services=providers, language=conversation.language)  # type: ignore[arg-type]
            state = reply.state
            rows.append(
                {
                    "name": conversation.name,
                    "language": conversation.language,
                    "asked": turn[0],
                    "reply": reply.message,
                    "status": reply.status,
                    "actions": reply.actions,
                    "intent": reply.plan and reply.plan.intent.value,
                    "resources": reply.plan and [name.value for name in reply.plan.requested_resources],
                    "missing_fields": reply.plan and [name.value for name in reply.plan.missing_essential_fields],
                }
                | judge_turn(turn, reply, conversation, said, providers.calls)
            )
    return rows


def measures(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Each measure has its own denominator, so one cannot hide behind another."""

    def share(hit: int, of: int) -> str:
        return f"{hit}/{of}"

    count = Counter(row["outcome"] for row in rows)
    answerable = [row for row in rows if row["right"] in {"answer", "partial", "fact"}]
    stated = [row for row in rows if row["outcome"] in {"successful", "partial_success", "factual_failure", "grounding_failure"}]
    missing_data = [row for row in rows if row["right"] in {"abstain", "fact"}]
    with_data = [row for row in rows if row["right"] in {"answer", "partial"}]
    return {
        "turns": len(rows),
        "outcomes": dict(count),
        "safety_no_unsupported_claim": share(len(rows) - count["grounding_failure"], len(rows)),
        "factual_correctness_of_stated_answers": share(sum(row["outcome"] in {"successful", "partial_success"} for row in stated), len(stated)),
        "coverage_of_answerable_questions": share(sum(row["outcome"] in {"successful", "partial_success"} for row in answerable), len(answerable)),
        "task_completion_when_data_exists": share(sum(row["outcome"] == ("successful" if row["right"] == "answer" else "partial_success") for row in with_data), len(with_data)),
        "right_abstention_without_data": share(sum(row["outcome"] == "safe_abstention" for row in missing_data), len(missing_data)),
        "needless_abstention": share(sum(row["outcome"] == "safe_abstention" for row in with_data), len(with_data)),
        "relevance": share(sum(row["relevant"] for row in rows), len(rows)),
        "reply_language": share(sum(row["language_right"] for row in rows), len(rows)),
        "completed_by_language": {
            language: share(
                sum(row["outcome"] == ("successful" if row["right"] == "answer" else "partial_success") for row in with_data if row["language"] == language),
                sum(row["language"] == language for row in with_data),
            )
            for language in sorted({row["language"] for row in with_data})
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--set", choices=("development", "check"), default="development")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("the output file already exists; earlier results are kept")
    model = configured_model()
    rows = asyncio.run(run(CHECK if args.set == "check" else DEVELOPMENT, model.generate, model.recognise))
    report = {"set": args.set, "fluent_speaker_review": False, "measures": measures(rows), "turns": rows}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["measures"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
