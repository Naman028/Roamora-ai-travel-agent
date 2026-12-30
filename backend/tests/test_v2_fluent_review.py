import json
import re

import pytest

from backend.fine_tuning.v2.fluent_review import LANGUAGES, fixed_items, make_sheet, read_review, render_html, summarize

ANSWER = {"id": "live-1", "kind": "answer", "earlier": [], "question": "?", "text": "</script><b>x", "data": []}
SHEETS = {language: make_sheet(language, [*fixed_items(language), ANSWER]) for language in LANGUAGES}


def filled(**changes):
    sheet = SHEETS["de"]
    return {
        "schema_version": sheet["schema_version"],
        "language": "de",
        "sheet_id": sheet["sheet_id"],
        "reviewer": "AB",
        "level": "native",
        "verdicts": {item["id"]: {"wording": "good", "answers": "yes"} for item in sheet["items"]},
        **changes,
    }


def test_every_sheet_is_complete_and_safe_to_open() -> None:
    for sheet in SHEETS.values():
        assert not re.search(r"OLD|NEW|[{}]", " ".join(item["text"] for item in sheet["items"]))
        html = render_html(sheet)
        assert "</script><b>x" not in html and "__" not in html.split("<script")[0]
        embedded = html.split('type="application/json">')[1].split("</script>")[0]
        assert json.loads(embedded) == sheet


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({}, None),
        ({"level": "other"}, "not_a_fluent_speaker"),
        ({"sheet_id": "old"}, "made_for_another_sheet"),
        ({"reviewer": " "}, "invalid_content"),
        ({"schema_version": "x"}, "not_a_review_file"),
        ({"verdicts": {**filled()["verdicts"], "live-1": {"wording": "good"}}}, "incomplete"),
    ],
)
def test_only_complete_reviews_by_fluent_speakers_count(changes, problem) -> None:
    assert read_review(filled(**changes), SHEETS)[1] == problem


def test_summary_counts_people_and_keeps_their_wording() -> None:
    verdicts = {**filled()["verdicts"], "live-1": {"wording": "wrong", "answers": "no", "better": "Besser\n| so"}}
    text = summarize(SHEETS, [("a", filled(verdicts=verdicts)), ("again", filled()), ("broken", None)])
    count = len(SHEETS["de"]["items"]) - 1
    assert f"| German | 1 | {count} / 0 / 0 | 0 / 0 / 1 | 0 / 0 / 1 |" in text
    assert "| French | 0 | not reviewed | not reviewed | not reviewed |" in text
    assert "→ Besser / so" in text and "again: second_file_from_same_reviewer" in text and "broken: not_a_review_file" in text


def test_the_same_question_and_answer_is_shown_once() -> None:
    other = {**ANSWER, "id": "live-3", "question": "other?"}
    assert [item["id"] for item in make_sheet("de", [ANSWER, {**ANSWER, "id": "live-2"}, other])["items"]] == ["live-1", "live-3"]
