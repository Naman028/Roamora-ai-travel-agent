"""The published facts behind an answer, read again from the store so that a card never holds anything else."""

from __future__ import annotations

import re
from typing import Any

from backend.app.features.facts.answers import fact_line
from backend.app.features.planner.contracts import FactCard

FACT_KEY = re.compile(r"fact-(.+)-([a-z]+)-v(\d+)")  # as written in backend/fine_tuning/v2/live.py


def fact_cards(turn: Any, services: Any, language: str) -> list[FactCard]:
    cards = []
    for area, topic, version in (match.groups() for key in turn.facts if (match := FACT_KEY.fullmatch(key))):
        country = area if re.fullmatch(r"[A-Z]{2}", area) else turn.state.fact_country
        for fact in (services.fact_store.find(country, topic) if country else None) or []:
            if (fact.region or fact.country, fact.version) == (area, int(version)):
                source = fact.sources[0]
                cards.append(FactCard(topic=fact.topic, text=fact_line(fact, language), source=source.authority, url=source.url, checked_on=fact.verified_on))
    return cards
