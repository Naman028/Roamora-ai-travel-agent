"""Read side: only approved, unexpired facts ever leave this module."""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from pydantic import TypeAdapter

from .contracts import Fact

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine


class FactStore(Protocol):
    def find(self, country: str, topic: str) -> list[Fact] | None:
        """Published facts; ``[]`` when there are none and ``None`` when the store cannot be read."""

    def regions(self) -> dict[str, list[str]]:
        """Names of all regions with a published fact, by country."""


def _today() -> date:
    return datetime.now(UTC).date()


def _by_country(rows: Iterable[tuple[str, dict[str, str]]]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for country, names in rows:
        found.setdefault(country, []).extend(names.values())
    return found


class DatabaseFacts:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def find(self, country: str, topic: str) -> list[Fact] | None:
        from sqlalchemy import text
        from sqlalchemy.exc import SQLAlchemyError

        try:
            with self.engine.connect() as connection:
                rows = (
                    connection.execute(
                        text("SELECT * FROM published_facts WHERE country = :country AND topic = :topic ORDER BY region NULLS FIRST"), {"country": country, "topic": topic}
                    )
                    .mappings()
                    .all()
                )
        except SQLAlchemyError:
            return None
        return [Fact.model_validate(dict(row)) for row in rows]

    def regions(self) -> dict[str, list[str]]:
        from sqlalchemy import text
        from sqlalchemy.exc import SQLAlchemyError

        try:
            with self.engine.connect() as connection:
                rows = connection.execute(text("SELECT DISTINCT country, region_names FROM published_facts WHERE region IS NOT NULL")).all()
        except SQLAlchemyError:
            return {}
        return _by_country((row.country, row.region_names) for row in rows)


class SnapshotFacts:
    """The same facts from an exported file, for processes without a database driver such as the local model run."""

    def __init__(self, path: Path) -> None:
        self.facts = TypeAdapter(list[Fact]).validate_python(json.loads(path.read_text(encoding="utf-8")))

    def find(self, country: str, topic: str) -> list[Fact] | None:
        # A file does not age by itself, so expiry is checked again here.
        return [fact for fact in self.facts if (fact.country, fact.topic) == (country, topic) and fact.verified_on <= _today() < fact.expires_on]

    def regions(self) -> dict[str, list[str]]:
        return _by_country((fact.country, fact.region_names or {}) for fact in self.facts if fact.region)
