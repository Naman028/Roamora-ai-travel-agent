"""Shared contracts of the day planner. Only the lead changes this file.

Money is whole euro cents, because no exchange-rate provider exists. Times are minutes after local midnight.
``None`` always means "not known" and is shown as such; it is never replaced by a guess.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Annotated, Literal, Protocol
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_DAYS = 14
MAX_STOPS_PER_DAY = 12
DAY_MINUTES = 24 * 60

Origin = Literal["live", "simulated", "user"]
Category = Literal["sight", "museum", "food", "nature", "view", "shopping", "event", "relax", "other"]
BudgetArea = Literal["stay", "food", "transport", "activities", "other"]
Pace = Literal["relaxed", "normal", "full"]
Rest = Literal["none", "half", "full"]
StopKind = Literal["activity", "meal", "reservation", "free"]
Mode = Literal["walk", "transit"]
Minute = Annotated[int, Field(ge=0, le=DAY_MINUTES)]
Cents = Annotated[int, Field(ge=0, le=100_000_000)]
Name = Annotated[str, Field(min_length=1, max_length=160)]
Link = Annotated[str, Field(pattern=r"^https://", max_length=500)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class Point(Contract):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class Destination(Point):
    name: Name
    country: str = Field(pattern=r"^[A-Z]{2}$")
    timezone: str | None = None


class SourceRef(Contract):
    name: Name
    origin: Origin
    url: Link | None = None
    licence: str | None = Field(default=None, max_length=160)
    retrieved_at: datetime | None = None


class Picture(Contract):
    """Only pictures with a known licence and author may be shown."""

    url: Link
    alt: Name
    credit: Name
    licence: Name
    source_url: Link


class Opening(Contract):
    weekday: int = Field(ge=0, le=6, description="0 is Monday")
    opens: Minute
    closes: Minute

    @model_validator(mode="after")
    def ordered(self) -> Opening:
        if self.closes <= self.opens:
            raise ValueError("closing time must be after opening time")
        return self


class Place(Contract):
    """Something a plan can contain, as a provider returned it."""

    id: str = Field(min_length=1, max_length=120)
    name: Name
    category: Category
    position: Point
    area: str | None = Field(default=None, max_length=80)
    indoor: bool | None = None
    duration_minutes: int = Field(ge=15, le=600, description="Usual length of a visit; an estimate")
    cost_cents: Cents | None = Field(default=None, description="Per person")
    openings: list[Opening] | None = Field(default=None, max_length=28, description="None: hours not known. []: always closed")
    link: Link | None = None
    picture: Picture | None = None
    source: SourceRef
    known: int = Field(default=0, ge=0, le=200, exclude=True, description="In how many languages the map names it; only for ranking")
    likely: list[Opening] | None = Field(
        default=None, max_length=28, exclude=True, description="Hours without the rules for holidays and seasons; only to plan with, never shown as known"
    )


class DayWeather(Contract):
    date: date
    low: int
    high: int
    rain_chance: int | None = Field(default=None, ge=0, le=100)
    summary: str = Field(max_length=120)
    source: SourceRef


NoticeCode = Literal[
    "hours_unknown",
    "closed",
    "outside_day",
    "overlap",
    "too_little_travel_time",
    "over_budget",
    "cost_unknown",
    "too_many_stops",
    "rain_outdoors",
    "weather_unknown",
    "no_candidates",
    "simulated_data",
    "provider_unavailable",
    "travel_time_estimated",
    "locked_conflict",
    "quota_used_up",
]
Severity = Literal["info", "warning", "error"]


class Notice(Contract):
    """A fact about the plan the user should see. The interface turns the code into a sentence."""

    code: NoticeCode
    severity: Severity
    day: int | None = Field(default=None, ge=0)
    stop_id: UUID | None = None
    detail: str | None = Field(default=None, max_length=160)


class Stop(Contract):
    id: UUID = Field(default_factory=uuid4, description="Stays the same through every change")
    kind: StopKind
    title: Name
    start: Minute
    duration_minutes: int = Field(ge=15, le=DAY_MINUTES)
    place: Place | None = None
    locked: bool = False
    cost_cents: Cents | None = Field(default=None, description="For all travellers together")
    budget_area: BudgetArea = "activities"
    travel_before_minutes: int | None = Field(default=None, ge=0, le=DAY_MINUTES, description="From the stop before; None if unknown or first")
    note: str | None = Field(default=None, max_length=500)

    @property
    def end(self) -> int:
        return self.start + self.duration_minutes

    @model_validator(mode="after")
    def reservations_stay(self) -> Stop:
        if self.end > DAY_MINUTES:
            raise ValueError("a stop must end on its own day")
        return self


class Day(Contract):
    date: date
    rest: Rest = "none"
    stops: list[Stop] = Field(default_factory=list, max_length=MAX_STOPS_PER_DAY)
    weather: DayWeather | None = None


class Budget(Contract):
    """``areas`` is what the user wants to spend per area. Areas left out share what remains."""

    total_cents: Cents | None = None
    areas: dict[BudgetArea, Cents] = Field(default_factory=dict)

    @model_validator(mode="after")
    def areas_fit(self) -> Budget:
        if self.total_cents is not None and sum(self.areas.values()) > self.total_cents:
            raise ValueError("the areas add up to more than the total")
        return self


class Preferences(Contract):
    travellers: int = Field(default=1, ge=1, le=20)
    pace: Pace = "normal"
    interests: list[Category] = Field(default_factory=list, max_length=9)
    avoid: list[Category] = Field(default_factory=list, max_length=9)  # never proposed
    day_start: Minute = 9 * 60
    day_end: Minute = 21 * 60
    mode: Mode = "transit"

    @model_validator(mode="after")
    def long_enough(self) -> Preferences:
        if self.day_end - self.day_start < 240:
            raise ValueError("a day needs at least four hours")
        return self


class Hotel(Contract):
    """Where the user stays, chosen from the place search. Every day starts and ends here."""

    name: Name
    address: str | None = Field(default=None, max_length=200)
    position: Point
    link: str | None = Field(default=None, pattern=r"^https://www\.openstreetmap\.org/(node|way|relation)/\d{1,20}$")


class Itinerary(Contract):
    schema_version: Literal["1"] = "1"
    destination: Destination
    days: list[Day] = Field(min_length=1, max_length=MAX_DAYS)
    budget: Budget = Field(default_factory=Budget)
    preferences: Preferences = Field(default_factory=Preferences)
    hotel: Hotel | None = None

    @model_validator(mode="after")
    def consistent(self) -> Itinerary:
        if any(after.date != before.date + timedelta(days=1) for before, after in zip(self.days, self.days[1:])):
            raise ValueError("days must follow each other")
        ids = [stop.id for day in self.days for stop in day.stops]
        if len(ids) != len(set(ids)):
            raise ValueError("a stop may appear only once")
        return self


# --- What the user can do. One discriminated union for buttons, chat and suggestions ---


class Add(Contract):
    op: Literal["add"] = "add"
    day: int = Field(ge=0, lt=MAX_DAYS)
    place_id: str | None = Field(default=None, max_length=120, description="A candidate; or leave out and give a title")
    title: Name | None = None
    kind: StopKind = "activity"
    start: Minute | None = None
    duration_minutes: int | None = Field(default=None, ge=15, le=DAY_MINUTES)
    cost_cents: Cents | None = None
    budget_area: BudgetArea = "activities"
    locked: bool = False

    @model_validator(mode="after")
    def one_subject(self) -> Add:
        if (self.place_id is None) == (self.title is None):
            raise ValueError("give either a place or a title")
        if self.kind == "reservation" and self.start is None:
            raise ValueError("a reservation needs a time")
        return self


class Remove(Contract):
    op: Literal["remove"] = "remove"
    stop_id: UUID


class Replace(Contract):
    op: Literal["replace"] = "replace"
    stop_id: UUID
    place_id: str = Field(min_length=1, max_length=120)


class Move(Contract):
    op: Literal["move"] = "move"
    stop_id: UUID
    day: int = Field(ge=0, lt=MAX_DAYS)
    start: Minute | None = Field(default=None, description="None: the planner finds a time")


class Reorder(Contract):
    op: Literal["reorder"] = "reorder"
    day: int = Field(ge=0, lt=MAX_DAYS)
    stop_ids: list[UUID] = Field(min_length=1, max_length=MAX_STOPS_PER_DAY, description="Every stop of the day in the new order")


class Edit(Contract):
    op: Literal["edit"] = "edit"
    stop_id: UUID
    title: Name | None = None
    start: Minute | None = None
    duration_minutes: int | None = Field(default=None, ge=15, le=DAY_MINUTES)
    cost_cents: Cents | None = None
    note: str | None = Field(default=None, max_length=500)


class SetLock(Contract):
    op: Literal["set_lock"] = "set_lock"
    stop_id: UUID
    locked: bool


class SetRest(Contract):
    """Unlocked stops that no longer fit are spread over the other days; what fits nowhere is listed as removed."""

    op: Literal["set_rest"] = "set_rest"
    day: int = Field(ge=0, lt=MAX_DAYS)
    rest: Rest


class SetBudget(Contract):
    op: Literal["set_budget"] = "set_budget"
    budget: Budget


class SetPreferences(Contract):
    """Changes only the settings. ``replan`` applies them."""

    op: Literal["set_preferences"] = "set_preferences"
    preferences: Preferences


class Replan(Contract):
    """Plans the open stops of these days again. Locked stops, reservations and all other days stay as they are."""

    op: Literal["replan"] = "replan"
    days: list[int] = Field(min_length=1, max_length=MAX_DAYS)


class SetHotel(Contract):
    """Every stop stays on its day. The order within a day changes only if that shortens the way from and to the hotel."""

    op: Literal["set_hotel"] = "set_hotel"
    hotel: Hotel | None


class Undo(Contract):
    op: Literal["undo"] = "undo"


class Restore(Contract):
    op: Literal["restore"] = "restore"
    version: int = Field(ge=1, le=500)


PlanEdit = Add | Remove | Replace | Move | Reorder | Edit | SetLock | SetRest | SetBudget | SetPreferences | Replan | SetHotel
Operation = Annotated[PlanEdit | Undo | Restore, Field(discriminator="op")]


class StopChange(Contract):
    change: Literal["added", "removed", "moved", "changed"]
    stop_id: UUID
    title: Name
    from_day: int | None = None
    to_day: int | None = None
    from_start: Minute | None = None
    to_start: Minute | None = None


class BudgetLine(Contract):
    area: BudgetArea
    planned_cents: Cents = Field(description="Known costs in the plan")
    allowed_cents: Cents | None
    unknown_costs: int = Field(ge=0, description="Stops of this area without a known cost")


class BudgetSummary(Contract):
    total_cents: Cents | None
    planned_cents: Cents
    remaining_cents: int | None
    lines: list[BudgetLine]


Reason = Literal["matches_interest", "close_by", "cheaper", "indoor", "open", "hours_unknown", "less_travel", "lighter_day", "saves_money"]


class Suggestion(Contract):
    """An option the user can take with one click. At most one of a list is recommended."""

    code: Literal["alternative_place", "add_rest_day", "swap_for_rain", "cheaper_place", "drop_stop", "fill_free_time"]
    operation: PlanEdit = Field(discriminator="op")
    recommended: bool = False
    place: Place | None = None
    cost_change_cents: int | None = Field(default=None, description="None if a cost is not known")
    travel_change_minutes: int | None = None
    reasons: list[Reason] = Field(default_factory=list)


# --- HTTP ---


class PlanInput(Contract):
    operation_id: UUID | None = Field(default=None, description="The same ID sent twice creates one plan")
    title: str = Field(min_length=1, max_length=120)
    destination: str = Field(min_length=1, max_length=120)
    country: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    start_date: date
    days: int = Field(ge=1, le=MAX_DAYS)
    budget: Budget = Field(default_factory=Budget)
    preferences: Preferences = Field(default_factory=Preferences)


class OperationInput(Contract):
    operation_id: UUID = Field(description="The same ID sent twice changes the plan once")
    expected_version: int = Field(ge=1, le=500)
    operation: Operation


class PlanView(Contract):
    id: UUID
    title: str
    destination: str
    start_date: date
    days: int
    version: int
    created_at: datetime
    updated_at: datetime


class PlanList(Contract):
    items: list[PlanView]


class VersionInfo(Contract):
    version: int
    operation: str = Field(max_length=32)
    created_at: datetime


class TravelOption(Contract):
    mode: Literal["walk", "bike", "transit", "car"]
    minutes: int = Field(ge=0, le=DAY_MINUTES)


class Travel(Contract):
    """The way between two places. Distance and times are estimates from the straight line."""

    distance_meters: int = Field(ge=0)
    mode: Mode = Field(description="What the planner reckons with")
    options: list[TravelOption]


class Leg(Travel):
    day: int = Field(ge=0)
    from_stop: UUID | None = Field(description="None is the hotel")
    to_stop: UUID | None = Field(description="None is the hotel")


class PlanDetail(PlanView):
    itinerary: Itinerary
    legs: list[Leg]
    budget_summary: BudgetSummary
    notices: list[Notice]
    changes: list[StopChange] = Field(description="Compared with the version before")
    can_undo: bool
    versions: list[VersionInfo]


class PlaceList(Contract):
    items: list[Place]
    notices: list[Notice] = Field(default_factory=list)


class SuggestionList(Contract):
    items: list[Suggestion]
    notices: list[Notice] = Field(default_factory=list)


class AssistantInput(Contract):
    message: str = Field(min_length=1, max_length=1000)


class FactCard(Contract):
    """One published fact for display. ``text`` is also a line of the message, so the message is complete without the card."""

    topic: Literal["currency", "electricity", "tipping", "languages", "emergency", "timezone"]
    text: str = Field(min_length=1, max_length=600)
    source: str = Field(min_length=1, max_length=200)
    url: str = Field(pattern=r"^https://", max_length=500)
    checked_on: date


class AssistantReply(Contract):
    """``proposal`` changes nothing yet: the user sees a preview of ``operation`` and decides."""

    kind: Literal["emergency", "proposal", "answer", "clarify", "unavailable"]
    message: str = Field(min_length=1, max_length=12_000)
    operation: Annotated[PlanEdit | Undo, Field(discriminator="op")] | None = None
    language: Literal["en", "de", "fr", "it", "pt", "hi", "es", "th"] = "en"
    facts: list[FactCard] = []


# --- Between the parts of the backend ---

# (from, to, mode) -> minutes, or None if not known.
TravelTime = Callable[[Point, Point, Mode], int | None]


@dataclass(frozen=True)
class PlanningContext:
    """Everything the planner may use. It is collected before planning, so planning itself needs no network and always gives the same result."""

    places: tuple[Place, ...]
    travel: TravelTime
    weather: dict[date, DayWeather] = field(default_factory=dict)
    notices: tuple[Notice, ...] = ()


class PlanningData(Protocol):
    async def destination(self, name: str, country: str | None) -> Destination: ...
    async def context(self, destination: Destination, start: date, days: int, preferences: Preferences) -> PlanningContext: ...


class PlanError(ValueError):
    """A change that cannot be made. ``code`` is safe to show."""

    def __init__(
        self,
        code: Literal[
            "unknown_stop",
            "unknown_place",
            "unknown_day",
            "stop_locked",
            "no_time_left",
            "day_full",
            "invalid_order",
            "invalid_time",
            "nothing_to_undo",
            "unknown_version",
            "place_not_found",
            "place_ambiguous",
            "place_unavailable",
            "place_already_planned",
        ],
        detail: str = "",
    ) -> None:
        super().__init__(code)
        self.code, self.detail = code, detail
