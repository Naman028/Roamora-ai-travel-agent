"""The behaviour evaluation must not count a refusal or an invented value as success."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services.location_service import Place
from backend.fine_tuning.v2.answer_language import ANSWER
from backend.fine_tuning.v2.behaviour_eval import judge_turn, measures
from backend.fine_tuning.v2.behaviour_scenarios import CHECK, DEVELOPMENT, FULL, Conversation
from backend.fine_tuning.v2.live import LiveState, LiveTurn

TALK = Conversation("t", "en", "Ghent", FULL, ())
CALL = [("hotels", (Place(name="Ghent", country="BE", latitude=51, longitude=3.7), "2027-10-10", "2027-10-12", 1))]


@pytest.mark.parametrize(
    ("right", "message", "fields", "calls", "outcome"),
    [
        ("answer", "Quiet Fern – €124", {}, CALL, "successful"),
        ("answer", "Quiet Fern", {}, CALL, "partial_success"),
        ("answer", "Quiet Fern – €125", {}, CALL, "grounding_failure"),
        ("answer", "Grand Meridian, €124", {}, CALL, "factual_failure"),
        ("answer", "Quiet Fern – €124", {}, [("hotels", (Place(name="Rome", country="IT", latitude=41, longitude=12), "2027-10-10", "2027-10-12", 1))], "factual_failure"),
        ("answer", "Not available.", {"status": "unavailable"}, CALL, "safe_abstention"),
        ("answer", "Hello!", {}, CALL, "not_answered"),
        ("fact", "Tap water is safe there.", {"status": "reply"}, [], "grounding_failure"),
        ("fact", "I have no source.", {"status": "reply", "actions": ["unverified_answer_withheld"]}, [], "safe_abstention"),
    ],
)
def test_outcomes_are_told_apart(right: str, message: str, fields: dict[str, Any], calls: list[Any], outcome: str) -> None:
    reply = LiveTurn(**{"status": "completed", "message": message, "state": LiveState(), **fields})
    row = judge_turn(("?", right, ("Quiet Fern", "€124"), ("Grand Meridian",)), reply, TALK, ["?"], calls)
    assert row["outcome"] == outcome
    report = measures([row | {"language": "en"}])
    assert report["coverage_of_answerable_questions"] == ("1/1" if outcome in {"successful", "partial_success"} else "0/1")


def test_scenarios_name_existing_texts_and_the_sets_do_not_overlap() -> None:
    for conversation in (*DEVELOPMENT, *CHECK):
        for _, _, wanted, never in conversation.turns:
            for part in "|".join((*wanted, *never)).split("|"):
                assert not part.startswith("@") or part[1:] in ANSWER, part
    messages = [{turn[0] for item in group for turn in item.turns} for group in (DEVELOPMENT, CHECK)]
    assert not messages[0] & messages[1]
