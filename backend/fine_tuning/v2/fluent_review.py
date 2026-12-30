"""Fluent-speaker review: build one offline sheet per language, then read the returned files.

    fluent_review build --dataset DIR --evaluation DIR --earlier-turns DIR --live RUN.json --output NEW_DIR
    fluent_review collect --sheets DIR --reviews DIR --output NEW.md

The verdicts come only from people. Nothing here fills one in.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

from backend.fine_tuning.v2.candidate_contracts import PreparedRequestPlan, render_fact_answer
from backend.fine_tuning.v2.candidate_evaluation import EVALUATED_AT, load_prepared_scenarios, with_neutral_ids
from backend.fine_tuning.v2.safeguard_language import TEXT
from backend.fine_tuning.v2.safeguards import ConversationState, safe_decision, safe_request

SCHEMA = "roamora_v2_fluent_review_v1"
LANGUAGES = {"en": "English", "de": "German", "fr": "French", "it": "Italian",
             "pt": "Portuguese", "hi": "Hindi", "es": "Spanish", "th": "Thai"}
WORDING, ANSWERS, LEVELS = {"good", "odd", "wrong"}, {"yes", "partly", "no"}, {"native", "fluent", "other"}
_SAMPLE = {"OLD": "Louvre", "NEW": "Musée d'Orsay", "{BEST.name}": "Hotel Aurora",
           "{BEST.rating}": "9.1", "{BEST.price_per_night}": "€80"}


def _filled(text: str) -> str:
    for slot, value in _SAMPLE.items():
        text = text.replace(slot, value)
    return text


def fixed_items(language: str) -> list[dict[str, Any]]:
    return [{"id": f"fixed-{key}", "kind": "fixed", "text": _filled(row[language]), "meaning": _filled(row["en"])}  # type: ignore[index]
            for key, row in TEXT.items()]


def _data(facts: dict[str, dict[str, str]]) -> list[str]:
    return [", ".join(f"{key.replace('_', ' ')}: {value}" for key, value in values.items()) for values in facts.values()]


def tested_items(dataset: Path, evaluation: Path, earlier_turns: Path) -> dict[str, list[dict[str, Any]]]:
    """What a user would have read for each development question, after the backend checks."""
    scenarios = {row.scenario_id: with_neutral_ids(row) for row in load_prepared_scenarios(dataset)}
    items: dict[str, list[dict[str, Any]]] = {language: [] for language in LANGUAGES}
    for case_id, scenario in scenarios.items():
        def raw(name: str, folder: Path = evaluation, case_id: str = case_id) -> str:
            return (folder / "raw" / f"{case_id}-{name}-isolated.txt").read_text(encoding="utf-8").strip()

        context, state = scenario.request_context, ConversationState()
        for index in range(len(context.prior_user_messages)):
            turn = safe_request(raw(f"turn-{index}-request_plan", earlier_turns),
                                context.model_copy(update={"application_state": None}), state, language=scenario.language)
            state = state.model_copy(update={"travel": turn.travel})
        asked = safe_request(raw("request_plan"), context, state, language=scenario.language)
        message, facts = asked.message, {}
        if asked.status == "dispatch" and scenario.grounded_context is not None:
            plan = PreparedRequestPlan.model_validate_json(raw("request_plan"))
            facts = scenario.grounded_context.facts
            done = safe_decision(raw("grounded_decision"), scenario.grounded_context, scenario.evidence,
                                 evaluated_at=EVALUATED_AT, edit=plan.edit, search=plan.place_search)
            message = render_fact_answer(done.decision.assistant_message, facts)
        if message:
            items[scenario.language].append({
                "id": case_id, "kind": "answer", "earlier": context.prior_user_messages,
                "question": context.user_message, "text": message, "data": _data(facts)})
    return items


def live_items(run: Path) -> dict[str, list[dict[str, Any]]]:
    items: dict[str, list[dict[str, Any]]] = {language: [] for language in LANGUAGES}
    earlier: dict[str, list[str]] = {}
    for row in json.loads(run.read_text(encoding="utf-8")):
        before = earlier.setdefault(row["id"], [])
        items[row["id"][:2]].append({
            "id": f"live-{row['id']}-{len(before)}", "kind": "answer", "earlier": list(before),
            "question": row["asked"], "text": row["message"], "data": _data(row.get("facts", {}))})
        before.append(row["asked"])
    return items


def make_sheet(language: str, items: list[dict[str, Any]]) -> dict[str, Any]:
    # Nobody should have to judge the same question and answer twice.
    shown = {json.dumps([item.get("earlier"), item.get("question"), item["text"]]): item for item in reversed(items)}
    items = list(reversed(shown.values()))
    if len({item["id"] for item in items}) != len(items):
        raise ValueError("review_item_ids_must_be_unique")
    content = json.dumps(items, ensure_ascii=False, sort_keys=True)
    return {"schema_version": SCHEMA, "language": language, "language_name": LANGUAGES[language],
            "sheet_id": hashlib.sha256(content.encode()).hexdigest()[:16], "items": items}


def render_html(sheet: dict[str, Any]) -> str:
    # "<" is escaped so that no text can close the script element.
    data = json.dumps(sheet, ensure_ascii=False).replace("<", "\\u003c")
    template = Path(__file__).with_name("fluent_review.html").read_text(encoding="utf-8")
    return template.replace("__LANGUAGE__", sheet["language_name"]).replace("__SHEET__", data)


def read_review(review: Any, sheets: dict[str, dict[str, Any]]) -> tuple[dict[str, Any], str | None]:
    """Return the review and why it cannot be counted, if it cannot."""
    if not isinstance(review, dict) or review.get("schema_version") != SCHEMA:
        return {}, "not_a_review_file"
    sheet = sheets.get(str(review.get("language")))
    if sheet is None or review.get("sheet_id") != sheet["sheet_id"]:
        return review, "made_for_another_sheet"
    verdicts, kinds = review.get("verdicts"), {item["id"]: item["kind"] for item in sheet["items"]}
    if (not isinstance(verdicts, dict) or set(verdicts) - set(kinds) or review.get("level") not in LEVELS
            or not str(review.get("reviewer") or "").strip()):
        return review, "invalid_content"
    for item_id, kind in kinds.items():
        verdict = verdicts.get(item_id)
        if not isinstance(verdict, dict) or verdict.get("wording") not in WORDING or (
                kind == "answer" and verdict.get("answers") not in ANSWERS):
            return review, "incomplete"
    return review, None if review["level"] != "other" else "not_a_fluent_speaker"


def _line(value: Any) -> str:
    return " ".join(str(value or "").split()).replace("|", "/")[:500]


def summarize(sheets: dict[str, dict[str, Any]], reviews: list[tuple[str, Any]]) -> str:
    counted: dict[str, list[dict[str, Any]]] = {language: [] for language in sheets}
    refused, seen = [], set()
    for name, content in reviews:
        review, problem = read_review(content, sheets)
        who = (review.get("language"), _line(review.get("reviewer")).casefold())
        if problem is None and who in seen:
            problem = "second_file_from_same_reviewer"
        if problem:
            refused.append(f"- {_line(name)}: {problem}")
        else:
            seen.add(who)
            counted[review["language"]].append(review)
    lines = ["# Fluent-speaker review", "", "Counts are verdicts given, added up over reviewers.", "",
             "| Language | Reviewers | Fixed replies good / odd / wrong | Answers good / odd / wrong | Answers the question yes / partly / no |",
             "| --- | ---: | ---: | ---: | ---: |"]
    details: list[str] = []
    for language, sheet in sheets.items():
        tally: Counter[tuple[str, str]] = Counter()
        for item in sheet["items"]:
            for review in counted[language]:
                verdict = review["verdicts"][item["id"]]
                tally[item["kind"], verdict["wording"]] += 1
                if item["kind"] == "answer":
                    tally["asked", verdict["answers"]] += 1
                if verdict["wording"] != "good" or verdict.get("answers") in {"partly", "no"} or _line(verdict.get("better")):
                    details.append(f"- {language} `{item['id']}` ({verdict['wording']}, answers: {verdict.get('answers') or '-'}): "
                                   f"{_line(item['text'])} → {_line(verdict.get('better')) or 'no suggestion'}")
        cells = [" / ".join(str(tally[kind, value]) for value in values) if counted[language] else "not reviewed"
                 for kind, values in (("fixed", ("good", "odd", "wrong")), ("answer", ("good", "odd", "wrong")),
                                      ("asked", ("yes", "partly", "no")))]
        lines.append(f"| {sheet['language_name']} | {len(counted[language])} | {' | '.join(cells)} |")
    for title, rows in (("Texts with a remark", details), ("Files not counted", refused)):
        lines += ["", f"## {title}", "", *(rows or ["None."])]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build")
    for name in ("--dataset", "--evaluation", "--earlier-turns", "--live", "--output"):
        build.add_argument(name, required=True, type=Path)
    collect = commands.add_parser("collect")
    for name in ("--sheets", "--reviews", "--output"):
        collect.add_argument(name, required=True, type=Path)
    args = parser.parse_args()
    if args.command == "build":
        tested, live = tested_items(args.dataset, args.evaluation, args.earlier_turns), live_items(args.live)
        args.output.mkdir(parents=True)
        (args.output / "sheets").mkdir()
        for language, name in LANGUAGES.items():
            sheet = make_sheet(language, [*fixed_items(language), *tested[language], *live[language]])
            (args.output / "sheets" / f"{language}.json").write_text(
                json.dumps(sheet, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
            (args.output / f"roamora-review-{name.lower()}.html").write_text(
                render_html(sheet), encoding="utf-8", newline="\n")
            print(name, dict(Counter(item["kind"] for item in sheet["items"])))
        return
    sheets = {language: json.loads((args.sheets / f"{language}.json").read_text(encoding="utf-8")) for language in LANGUAGES}
    reviews: list[tuple[str, Any]] = []
    for path in sorted(args.reviews.glob("*.json")):
        try:
            reviews.append((path.name, json.loads(path.read_text(encoding="utf-8"))))
        except ValueError:
            reviews.append((path.name, None))
    with args.output.open("x", encoding="utf-8", newline="\n") as file:
        file.write(summarize(sheets, reviews))


if __name__ == "__main__":
    main()
