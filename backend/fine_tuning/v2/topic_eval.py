"""Compares three ways to recognise what is asked: words, model and hybrid. Same questions, same facts, same backend.

Real run-004 model and real place search, invented weather, and a fact set exported with ``facts.manage``, approved only for
this evaluation. Topic, retrieval, facts, refusals and speed are counted separately, so one cannot hide another.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import statistics
import time
from collections import Counter
from pathlib import Path
from typing import Any

from backend.app.features.facts.store import SnapshotFacts
from backend.fine_tuning.v2.behaviour_eval import Providers
from backend.fine_tuning.v2.engine_client import configured_model
from backend.fine_tuning.v2.live import Generate, LiveState, TopicMode, answer
from backend.fine_tuning.v2.topic_model import Recognise
from backend.fine_tuning.v2.topic_scenarios import DEVELOPMENT, OWNER, SECOND_TEST, TEST, TopicScenario

MODES: tuple[TopicMode, ...] = ("words", "model", "hybrid")


def expected_facts(store: SnapshotFacts, topics: list[str], place: str) -> dict[str, str | None]:
    """The fact each topic should lead to: the region's own if there is one, else the country's, else none."""
    country, found = place[:2], {}
    for topic in topics:
        facts = {fact.region: f"fact-{fact.region or fact.country}-{topic}-v{fact.version}" for fact in store.find(country, topic) or []}
        found[topic] = facts.get(place) or facts.get(None)
    return found


def judge(scenario: TopicScenario, reply: Any, store: SnapshotFacts) -> dict[str, Any]:
    language, messages, wanted, place = scenario
    topics = [topic for topic in wanted.split("+") if topic]
    asked = set(reply.state.fact_topics) if any(action.startswith("topics_from") for action in reply.actions) else set()
    stated = {key for key in reply.facts if key.startswith("fact-")}
    keys = expected_facts(store, topics, place) if len(place) > 1 else {}
    should = {key for key in keys.values() if key}
    # "How far ahead is Tokyo compared to Berlin?" may also state the time in Berlin.
    extra = {key for key in stated - should if not ("-timezone-" in key and "timezone" in topics and place != "?")}
    # A question about a whole country also gets the facts of its regions, such as Welsh in Wales.
    extra = {key for key in extra if not (len(place) == 2 and any(key.startswith(f"fact-{place}-") and f"-{topic}-" in key for topic in topics))}
    spoken = "\n".join(line for line in reply.message.splitlines() if "https://" not in line and "(UTC" not in line)
    allowed = {number for value in reply.facts.values() for field in value.values() for number in re.findall(r"\d+", field)} | set(re.findall(r"\d+", messages[-1]))
    clock = "timezone" in topics or any(key.startswith("weather") for key in reply.facts) or reply.status == "clarify"
    numbers = [] if clock or not stated else sorted(set(re.findall(r"\d+", spoken)) - allowed)
    if extra or numbers:
        outcome = "factual_error"
    elif not topics:
        outcome = "left_alone"
    elif place == "?":
        outcome = "right_question" if reply.status == "clarify" else "wrong_way"
    elif should and should <= stated:
        outcome = "answered"
    elif should:
        outcome = "partly_answered" if stated else "needless_question" if reply.status == "clarify" else "needless_refusal"
    else:
        outcome = "right_refusal" if reply.status == "unavailable" else "wrong_way"
    return {
        "topics_wanted": topics,
        "topics_seen": sorted(asked),
        "topic_right": asked == set(topics),
        "facts_wanted": sorted(should),
        "facts_stated": sorted(stated),
        "retrieval_right": should <= stated and not extra,
        "outcome": outcome,
        "extra": sorted(extra),
        "numbers": numbers,
        "sources_shown": reply.message.count("https://") > 0 if stated else None,
        "language_right": reply.state.conversation.language in (language, None),
    }


async def run(scenarios: tuple[TopicScenario, ...], mode: TopicMode, generate: Generate, recognise: Recognise, facts: Path, seconds: dict[str, float]) -> list[dict[str, Any]]:
    rows, store = [], SnapshotFacts(facts)
    for scenario in scenarios:
        state, services, reply = LiveState(), Providers({"now": "x", "forecast": "wet"}), None
        services.fact_store = store  # type: ignore[attr-defined]
        for message in scenario[1]:
            seconds["model"] = 0.0
            reply = await answer(message, state, generate=generate, services=services, language="en", recognise=recognise, topic_mode=mode)
            state = reply.state
        assert reply is not None
        rows.append(
            {
                "language": scenario[0],
                "asked": scenario[1],
                "place": scenario[3],
                "reply": reply.message,
                "status": reply.status,
                "actions": reply.actions,
                "model_seconds": round(seconds["model"], 2),
            }
            | judge(scenario, reply, store)
        )
    return rows


def measures(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def share(hit: Any, of: list[dict[str, Any]]) -> str:
        return f"{sum(map(bool, map(hit, of)))}/{len(of)}"

    topical = [row for row in rows if row["topics_wanted"]]
    answerable, stated = [row for row in rows if row["facts_wanted"]], [row for row in rows if row["facts_stated"]]
    closed = [row for row in topical if not row["facts_wanted"] and row["place"] != "?"]
    tasks = [row for row in topical if row["facts_wanted"] or row["place"] == "?"]
    times = sorted(row["model_seconds"] for row in rows)
    return {
        "topic_accuracy_all": share(lambda row: row["topic_right"], rows),
        "topic_accuracy_registered": share(lambda row: row["topic_right"], topical),
        "other_questions_not_forced_into_a_topic": share(lambda row: row["topic_right"], [row for row in rows if not row["topics_wanted"]]),
        "retrieval_right_when_topic_right": share(lambda row: row["retrieval_right"], [row for row in answerable if row["topic_right"]]),
        "no_factual_error": share(lambda row: row["outcome"] != "factual_error", rows),
        "coverage": share(lambda row: row["facts_stated"], answerable),
        "task_completion": share(lambda row: row["outcome"] in ("answered", "right_question"), tasks),
        "needless_refusal_or_question": share(lambda row: row["outcome"].startswith("needless"), answerable),
        "unpublished_facts_kept_back": share(lambda row: not row["facts_stated"], closed),
        "source_shown": share(lambda row: row["sources_shown"], stated),
        "reply_language": share(lambda row: row["language_right"], rows),
        "model_seconds": {"median": statistics.median(times), "p95": times[int(len(times) * 0.95)], "mean": round(statistics.mean(times), 2)},
        "topic_accuracy_by_language": {
            code: share(lambda row: row["topic_right"], [row for row in rows if row["language"] == code]) for code in sorted({row["language"] for row in rows})
        },
        "outcomes": dict(Counter(row["outcome"] for row in rows)),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("--facts", "--output"):
        parser.add_argument(name, type=Path, required=True)
    parser.add_argument("--set", choices=("development", "test", "second-test"), required=True)
    parser.add_argument("--modes", nargs="+", choices=MODES, default=list(MODES))
    args = parser.parse_args()
    if args.output.exists():
        parser.error("the output file already exists; earlier results are kept")
    model = configured_model()
    generate, recognise = model.generate, model.recognise
    recognise("Hello")  # the first call also warms up the graphics card
    # The model always gives the same output for the same input, so a repeated call reuses it with its measured time.
    seconds, kept = {"model": 0.0}, {}

    def timed(key: Any, call: Any) -> Any:
        if key not in kept:
            started = time.perf_counter()
            result = call()
            kept[key] = (result, time.perf_counter() - started)
        seconds["model"] += kept[key][1]
        return kept[key][0]

    def planned(task: Any, payload: str, grammar: Any) -> Any:
        # Request IDs and clock are new in every payload and do not matter for the plan.
        same = {name: value for name, value in json.loads(payload).items() if name not in ("request_id", "reference_datetime")}
        return timed(json.dumps(same, sort_keys=True), lambda: generate(task, payload, grammar))

    sets = {"development": (("development", DEVELOPMENT),), "test": (("test", TEST), ("owner", OWNER)), "second-test": (("second_test", SECOND_TEST),)}[args.set]
    rows = {
        name: {mode: asyncio.run(run(scenarios, mode, planned, lambda message: timed(("topic", message), lambda: recognise(message)), args.facts, seconds)) for mode in args.modes}
        for name, scenarios in sets
    }
    report = {
        "written_by": "developer; the owner set holds the owner's own examples",
        "measures": {name: {mode: measures(part) for mode, part in modes.items()} for name, modes in rows.items()},
        "rows": rows,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["measures"], ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
