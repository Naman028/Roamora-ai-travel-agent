"""Reviewer's tool: data files -> pending facts -> a person decides -> published.

    python -m backend.app.features.facts.manage check                       validate the data files, no database
    python -m backend.app.features.facts.manage import                      new or changed facts become pending or disputed
    python -m backend.app.features.facts.manage sheet --output review.csv   everything waiting for a decision
    python -m backend.app.features.facts.manage decide --sheet review.csv --reviewer "Name"
    python -m backend.app.features.facts.manage dispute --country FR --topic tipping --reviewer "Name" --reason "..."
    python -m backend.app.features.facts.manage due --days 30               facts that expire soon
    python -m backend.app.features.facts.manage export --output facts.json  published facts only
    python -m backend.app.features.facts.manage zones JP                    time zones of a country from the IANA database

The database comes from FACTS_ADMIN_DATABASE_URL. It is never read from backend/.env, so that no command
reaches the live database by accident.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from importlib.resources import files
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import TypeAdapter
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, Engine

from backend.app.services.location_service import country_name, names

from .contracts import TOPICS, CountryFile, Fact, SourceRecord

DATA = Path(__file__).parent / "data"
SHEET = ("decision", "reason", "country", "region", "topic", "value", "status", "conflict", "note", "evidence", "licence", "verified_on", "expires_on", "digest")
DECISIONS = {"approve": "approved", "reject": "rejected", "dispute": "disputed"}


def load(folder: Path = DATA) -> tuple[dict[str, SourceRecord], list[CountryFile]]:
    """All data files, checked. Nothing in the code lists the countries."""
    sources = TypeAdapter(dict[str, SourceRecord]).validate_python(json.loads((folder / "sources.json").read_text(encoding="utf-8")))
    countries = []
    for path in sorted((folder / "countries").glob("*.json")):
        country = CountryFile.model_validate_json(path.read_text(encoding="utf-8"))
        if path.stem != country.country or country.country not in names()["countries"]:
            raise ValueError(f"{path.name}: file name and country do not match")
        if unknown := {item.source for entry in country.entries for item in entry.evidence} - set(sources):
            raise ValueError(f"{path.name}: unknown sources {sorted(unknown)}")
        countries.append(country)
    return sources, countries


def engine() -> Engine:
    url = os.getenv("FACTS_ADMIN_DATABASE_URL", "")
    if not url.startswith("postgresql+psycopg://"):
        raise SystemExit("Set FACTS_ADMIN_DATABASE_URL to a PostgreSQL address (postgresql+psycopg://...).")
    return create_engine(url, hide_parameters=True)


def import_facts(connection: Connection, folder: Path = DATA) -> dict[str, int]:
    """Adds what is new. Never approves, and never touches the version users see now."""
    sources, countries = load(folder)
    count = {"new": 0, "disputed": 0, "unchanged": 0}
    for key, source in sources.items():
        connection.execute(
            text("""INSERT INTO fact_sources (id, title, url, authority, kind, licence, licence_url, reuse, licence_note)
            VALUES (:id, :title, :url, :authority, :kind, :licence, :licence_url, :reuse, :licence_note)
            ON CONFLICT (id) DO UPDATE SET title = excluded.title, url = excluded.url, authority = excluded.authority, kind = excluded.kind,
            licence = excluded.licence, licence_url = excluded.licence_url, reuse = excluded.reuse, licence_note = excluded.licence_note"""),
            {"id": key, **source.model_dump()},
        )
    for country in countries:
        for code, region in country.regions.items():
            connection.execute(
                text("""INSERT INTO fact_regions (code, country, names, area) VALUES (:code, :country, CAST(:names AS JSONB), :area)
                ON CONFLICT (code) DO UPDATE SET names = excluded.names, area = excluded.area"""),
                {"code": code, "country": country.country, "names": json.dumps(region.names, ensure_ascii=False), "area": region.area and list(region.area)},
            )
        for entry in country.entries:
            place = {"country": country.country, "region": entry.region, "topic": entry.topic}
            connection.execute(text("INSERT INTO facts (country, region, topic) VALUES (:country, :region, :topic) ON CONFLICT DO NOTHING"), place)
            fact = connection.execute(
                text("""SELECT f.id, t.valid_days FROM facts f JOIN fact_topics t USING (topic)
                WHERE country = :country AND region IS NOT DISTINCT FROM CAST(:region AS VARCHAR) AND topic = :topic FOR UPDATE OF f"""),
                place,
            ).one()
            digest = entry.digest(country.country)
            if connection.scalar(text("SELECT 1 FROM fact_versions WHERE fact_id = :id AND digest = :digest"), {"id": fact.id, "digest": digest}):
                count["unchanged"] += 1
                continue
            status = "disputed" if entry.disputed else "pending"
            version = connection.scalar(text("SELECT coalesce(max(version), 0) + 1 FROM fact_versions WHERE fact_id = :id"), {"id": fact.id})
            connection.execute(
                text("""INSERT INTO fact_versions (fact_id, version, value, digest, status, note, verified_on, expires_on)
                VALUES (:id, :version, CAST(:value AS JSONB), :digest, :status, :note, :verified, :expires)"""),
                {
                    "id": fact.id,
                    "version": version,
                    "value": json.dumps(entry.value),
                    "digest": digest,
                    "status": status,
                    "note": entry.note,
                    "verified": entry.verified_on,
                    "expires": entry.verified_on + timedelta(days=fact.valid_days),
                },
            )
            for item in entry.evidence:
                connection.execute(
                    text("""INSERT INTO fact_evidence (fact_id, version, source_id, quote, retrieved_on, agrees)
                    VALUES (:id, :version, :source, :quote, :retrieved_on, :agrees)"""),
                    {"id": fact.id, "version": version, **item.model_dump()},
                )
            count["disputed" if entry.disputed else "new"] += 1
    return count


def waiting(connection: Connection) -> list[dict[str, Any]]:
    """The newest undecided version of every fact, with its evidence."""
    rows = connection.execute(
        text("""SELECT f.country, f.region, f.topic, v.value, v.status, v.note, v.verified_on, v.expires_on, v.digest,
        (SELECT string_agg(CASE WHEN e.agrees THEN '' ELSE 'DISAGREES: ' END || s.authority || ' - "' || e.quote || '" - ' || s.url, E'\\n' ORDER BY e.agrees DESC, s.id)
         FROM fact_evidence e JOIN fact_sources s ON s.id = e.source_id WHERE e.fact_id = v.fact_id AND e.version = v.version) AS evidence,
        (SELECT coalesce(min(CASE s.reuse WHEN 'open' THEN '1 open' WHEN 'facts_only' THEN '2 facts only' ELSE '3 terms not read' END), '4 no accepted source')
         FROM fact_evidence e JOIN fact_sources s ON s.id = e.source_id JOIN fact_topics t ON t.topic = f.topic
         WHERE e.fact_id = v.fact_id AND e.version = v.version AND e.agrees AND s.kind = ANY (t.accepted_kinds)) AS licence
        FROM fact_versions v JOIN facts f ON f.id = v.fact_id
        WHERE v.status IN ('pending', 'disputed') AND v.version = (SELECT max(version) FROM fact_versions WHERE fact_id = v.fact_id)
        ORDER BY f.country, f.topic, f.region NULLS FIRST""")
    ).mappings()
    return [{**row, "value": json.dumps(row["value"], ensure_ascii=False), "conflict": "yes" if row["status"] == "disputed" else "", "decision": "", "reason": ""} for row in rows]


def _move(connection: Connection, fact_id: Any, version: int, status: str, reviewer: str, reason: str) -> None:
    connection.execute(text("SELECT set_config('facts.reviewer', :reviewer, true), set_config('facts.reason', :reason, true)"), {"reviewer": reviewer, "reason": reason})
    connection.execute(text("UPDATE fact_versions SET status = :status WHERE fact_id = :id AND version = :version"), {"id": fact_id, "version": version, "status": status})


def decide(connection: Connection, rows: list[dict[str, str]], reviewer: str) -> dict[str, int]:
    """Applies the decisions a person wrote into the sheet; all of them or none. An empty decision stays open."""
    count = dict.fromkeys(DECISIONS, 0) | {"open": 0}
    for row in rows:
        decision = row["decision"].strip().casefold()
        if not decision:
            count["open"] += 1
            continue
        where = f"{row['country']} {row['region'] or ''} {row['topic']}"
        if decision not in DECISIONS:
            raise ValueError(f"{where}: unknown decision")
        found = connection.execute(
            text("""SELECT v.fact_id, v.version, v.status, v.value, f.country, f.region, f.topic FROM fact_versions v JOIN facts f ON f.id = v.fact_id
            WHERE v.digest = :digest AND v.version = (SELECT max(version) FROM fact_versions WHERE fact_id = v.fact_id) FOR UPDATE OF v"""),
            {"digest": row["digest"]},
        ).one_or_none()
        if found is None or (found.country, found.region or "", found.topic) != (row["country"], row["region"], row["topic"]) or found.value != json.loads(row["value"]):
            raise ValueError(f"{where}: the row was edited or is not the newest version; make a new sheet")
        if found.status != row["status"]:
            raise ValueError(f"{where}: already decided")
        if decision == "approve":
            shown = connection.scalar(text("SELECT version FROM fact_versions WHERE fact_id = :id AND status = 'approved'"), {"id": found.fact_id})
            if shown:
                _move(connection, found.fact_id, shown, "superseded", reviewer, "replaced by a newer version")
        if (decision, found.status) != ("dispute", "disputed"):
            _move(connection, found.fact_id, found.version, DECISIONS[decision], reviewer, row["reason"].strip())
        count[decision] += 1
    return count


def dispute(connection: Connection, country: str, topic: str, region: str | None, reviewer: str, reason: str) -> bool:
    """Takes a published fact off air at once."""
    shown = connection.execute(
        text("""SELECT v.fact_id, v.version FROM fact_versions v JOIN facts f ON f.id = v.fact_id WHERE f.country = :country
        AND f.topic = :topic AND f.region IS NOT DISTINCT FROM CAST(:region AS VARCHAR) AND v.status = 'approved' FOR UPDATE OF v"""),
        {"country": country, "topic": topic, "region": region},
    ).one_or_none()
    if shown:
        _move(connection, shown.fact_id, shown.version, "disputed", reviewer, reason)
    return shown is not None


def published(connection: Connection) -> list[Fact]:
    rows = connection.execute(text("SELECT * FROM published_facts ORDER BY country, topic, region NULLS FIRST")).mappings()
    return [Fact.model_validate(dict(row)) for row in rows]


def zones(country: str) -> list[str]:
    """One zone for each different clock in a country, the most populous first as IANA lists them."""
    clocks: dict[tuple[Any, ...], str] = {}
    year = datetime.now().year + 1
    for row in files("tzdata.zoneinfo").joinpath("zone.tab").read_text(encoding="utf-8").splitlines():
        if row.startswith(country + "\t"):
            zone = row.split("\t")[2]
            clocks.setdefault(tuple(datetime(year, month, 1, 12, tzinfo=ZoneInfo(zone)).utcoffset() for month in (1, 7)), zone)
    return list(clocks.values())


@contextmanager
def _connection() -> Iterator[Connection]:
    with engine().begin() as connection:
        yield connection


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "import"):
        commands.add_parser(name)
    for name in ("sheet", "export"):
        commands.add_parser(name).add_argument("--output", type=Path, required=True)
    deciding, disputing, due = commands.add_parser("decide"), commands.add_parser("dispute"), commands.add_parser("due")
    deciding.add_argument("--sheet", type=Path, required=True)
    for item in (deciding, disputing):
        item.add_argument("--reviewer", required=True)
    disputing.add_argument("--country", required=True)
    disputing.add_argument("--topic", required=True, choices=TOPICS)
    disputing.add_argument("--region")
    disputing.add_argument("--reason", required=True)
    due.add_argument("--days", type=int, default=30)
    commands.add_parser("zones").add_argument("country")
    options = parser.parse_args()

    if options.command == "check":
        sources, countries = load()
        for country in countries:
            gaps = f"; no source for {', '.join(country.missing)}" if country.missing else ""
            print(f"{country.country} {country_name(country.country)}: {len(country.entries)} facts, {sum(entry.disputed for entry in country.entries)} with a conflict{gaps}")
        print(f"{len(sources)} sources")
    elif options.command == "zones":
        print(json.dumps(zones(options.country)))
    elif options.command == "import":
        with _connection() as connection:
            print(import_facts(connection))
    elif options.command == "sheet":
        with _connection() as connection:
            write_sheet(options.output, waiting(connection))
    elif options.command == "decide":
        with options.sheet.open(encoding="utf-8-sig", newline="") as file, _connection() as connection:
            print(decide(connection, list(csv.DictReader(file)), options.reviewer))
    elif options.command == "dispute":
        with _connection() as connection:
            print("withdrawn" if dispute(connection, options.country, options.topic, options.region, options.reviewer, options.reason) else "nothing published")
    elif options.command == "due":
        with _connection() as connection:
            for row in connection.execute(
                text("""SELECT f.country, f.region, f.topic, v.expires_on FROM fact_versions v JOIN facts f ON f.id = v.fact_id
                    WHERE v.status = 'approved' AND v.expires_on <= current_date + CAST(:days AS INTEGER) ORDER BY v.expires_on"""),
                {"days": options.days},
            ):
                print(*(item or "-" for item in row))
    else:
        with _connection() as connection:
            facts = published(connection)
        options.output.write_text(TypeAdapter(list[Fact]).dump_json(facts, indent=1).decode(), encoding="utf-8")
        print(f"{len(facts)} published facts")


def write_sheet(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("x", encoding="utf-8-sig", newline="") as file:  # never overwrites a sheet somebody may have filled in
        writer = csv.DictWriter(file, SHEET)
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows)} facts waiting for a decision")


if __name__ == "__main__":
    main()
