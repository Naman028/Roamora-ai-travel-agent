"""What a travel fact may look like. Values are language-free codes and numbers; wording is added when answering."""
from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Annotated, Any, Literal, Optional
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from backend.app.services.location_service import names

Topic = Literal["currency", "electricity", "tipping", "languages", "emergency", "timezone"]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Area = tuple[float, float, float, float]  # south, west, north, east
Number = Annotated[str, StringConstraints(pattern=r"^\d{2,5}$")]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Currency(Strict):
    code: str

    @field_validator("code")
    @classmethod
    def known(cls, code: str) -> str:
        if code not in names()["currencies"]:
            raise ValueError(f"unknown currency {code}")
        return code


class Electricity(Strict):
    voltage: int = Field(ge=100, le=240)
    frequency: list[Literal[50, 60]] = Field(min_length=1, max_length=2)
    plugs: list[Annotated[str, StringConstraints(pattern=r"^[A-O]$")]] = Field(min_length=1)


class Tipping(Strict):
    custom: Literal["not_customary", "optional", "expected"]
    percent: Optional[tuple[int, int]] = None
    service_charge: Optional[Literal["included", "sometimes"]] = None

    @model_validator(mode="after")
    def sensible(self) -> Tipping:
        if self.percent and not 0 < self.percent[0] <= self.percent[1] <= 30 or self.percent and self.custom == "not_customary":
            raise ValueError("tip percentage does not fit")
        return self


class Languages(Strict):
    official: list[str] = []
    widely_spoken: list[str] = []
    regional: bool = False  # further official languages exist in some regions

    @model_validator(mode="after")
    def known(self) -> Languages:
        codes = [*self.official, *self.widely_spoken]
        if not codes or any(code not in names()["spoken"] for code in codes):
            raise ValueError("unknown or missing language")
        return self


class Emergency(Strict):
    any: list[Number] = []
    police: list[Number] = []
    ambulance: list[Number] = []
    fire: list[Number] = []
    tourist_police: list[Number] = []

    @model_validator(mode="after")
    def reachable(self) -> Emergency:
        if not self.any and not (self.police and self.ambulance):
            raise ValueError("a number for police and ambulance is needed")
        return self


class Timezone(Strict):
    zones: list[str] = Field(min_length=1)

    @field_validator("zones")
    @classmethod
    def known(cls, zones: list[str]) -> list[str]:
        for zone in zones:
            ZoneInfo(zone)
        return zones


VALUES: dict[str, type[Strict]] = {"currency": Currency, "electricity": Electricity, "tipping": Tipping, "languages": Languages,
                                   "emergency": Emergency, "timezone": Timezone}
TOPICS: tuple[Topic, ...] = ("currency", "electricity", "tipping", "languages", "emergency", "timezone")


def _checked(topic: str, value: dict[str, Any]) -> dict[str, Any]:
    VALUES[topic].model_validate(value)
    return value


class Source(Strict):
    title: Text
    url: Annotated[str, StringConstraints(pattern=r"^https://")]
    authority: Text


class Fact(Strict):
    """One published fact, as the application sees it."""

    country: str = Field(pattern=r"^[A-Z]{2}$")
    region: Optional[str] = None
    region_names: Optional[dict[str, str]] = None
    region_area: Optional[Area] = None
    topic: Topic
    version: int = Field(ge=1)
    value: dict[str, Any]
    verified_on: date
    expires_on: date
    sources: list[Source] = Field(min_length=1)

    @model_validator(mode="after")
    def valid(self) -> Fact:
        _checked(self.topic, self.value)
        return self


# --- Data files, one per country ---

class SourceRecord(Source):
    kind: Literal["central_bank", "government", "emergency_authority", "standards_body", "tourism", "tz_database"]
    licence: Text
    licence_url: Optional[str] = None
    reuse: Literal["open", "facts_only", "unclear"]
    licence_note: str = ""


class Evidence(Strict):
    source: Text
    quote: Annotated[str, StringConstraints(min_length=1, max_length=300)]
    retrieved_on: date
    agrees: bool = True


class Entry(Strict):
    topic: Topic
    region: Optional[str] = None
    value: dict[str, Any]
    verified_on: date
    note: str = ""
    evidence: list[Evidence] = Field(min_length=1)

    @model_validator(mode="after")
    def valid(self) -> Entry:
        _checked(self.topic, self.value)
        if not any(item.agrees for item in self.evidence):
            raise ValueError("no source supports the value")
        return self

    @property
    def disputed(self) -> bool:
        return not all(item.agrees for item in self.evidence)

    def digest(self, country: str) -> str:
        """Changes with anything a reviewer looked at, so an old approval cannot cover new content."""
        return hashlib.sha256(json.dumps([country, self.model_dump(mode="json")], sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class Region(Strict):
    names: dict[str, str]
    area: Optional[Area] = None  # for regions the place search does not name


class CountryFile(Strict):
    country: str = Field(pattern=r"^[A-Z]{2}$")
    regions: dict[str, Region] = {}
    entries: list[Entry]
    missing: dict[Topic, Text] = {}  # topics without an acceptable source, and why

    @model_validator(mode="after")
    def complete(self) -> CountryFile:
        keys = [(entry.topic, entry.region) for entry in self.entries]
        if len(keys) != len(set(keys)):
            raise ValueError("the same fact is listed twice")
        if any(entry.region and entry.region not in self.regions for entry in self.entries):
            raise ValueError("unknown region")
        if gaps := set(TOPICS) - {entry.topic for entry in self.entries} - set(self.missing):
            raise ValueError(f"neither a fact nor a reason for: {sorted(gaps)}")
        return self
