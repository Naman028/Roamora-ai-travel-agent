"""Saved plans. Providers are always asked before the transaction that writes, never while a row is locked."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4, uuid5

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from backend.app.core.observability import log_operation_failure
from backend.app.features.accounts.auth import failure
from backend.app.features.accounts.database import transaction
from backend.app.features.accounts.models import now
from backend.app.features.accounts.service import ensure_profile
from backend.app.features.planner import engine, optimiser, talks
from backend.app.features.planner.contracts import (
    Contract,
    Day,
    Itinerary,
    Notice,
    OperationInput,
    PlaceList,
    PlanDetail,
    PlanError,
    PlanInput,
    PlanList,
    PlanningContext,
    PlanningData,
    PlanView,
    Replan,
    Restore,
    SuggestionList,
    Undo,
    VersionInfo,
)
from backend.app.features.planner.models import Plan, PlanVersion

MAX_VERSIONS = 500
MAX_PLANS = 50
MAX_SNAPSHOT_BYTES = 262_144  # the database checks the same number
PROVIDER_SECONDS = 25
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Saved:
    """One version of a plan as it is in the database."""

    plan: PlanView
    itinerary: Itinerary
    parent_version: int | None
    before: Itinerary | None
    versions: list[VersionInfo]


def list_plans(owner: UUID, offset: int) -> PlanList:
    with transaction(owner) as session:
        rows = session.scalars(select(Plan).where(Plan.owner_id == owner).order_by(Plan.updated_at.desc(), Plan.id).offset(offset).limit(50))
        return PlanList(items=[PlanView.model_validate(item) for item in rows])


def delete_plan(owner: UUID, plan_id: UUID) -> None:
    with transaction(owner) as session:
        session.delete(_owned(session, owner, plan_id, lock=True))
    talks.forget(owner, plan_id)


def country(owner: UUID, plan_id: UUID) -> str:
    """From the saved plan alone, for calls that must not wait for a provider."""
    return _load(owner, plan_id).itinerary.destination.country


async def create_plan(owner: UUID, command: PlanInput, data: PlanningData) -> PlanDetail:
    try:
        days = [Day(date=command.start_date + timedelta(days=index)) for index in range(command.days)]
    except OverflowError as exc:
        raise failure(422, "INVALID_DATE", "The start date is not valid.") from exc
    if repeated := await run_in_threadpool(_created, owner, command):
        return _detail(repeated, await _context(repeated.itinerary, data))
    try:
        async with asyncio.timeout(PROVIDER_SECONDS):
            destination = await data.destination(command.destination, command.country)
    except PlanError:
        raise
    except Exception as exc:
        log_operation_failure(logger, operation="plan_destination", error=exc)
        raise PlanError("place_unavailable") from exc
    itinerary = Itinerary(destination=destination, days=days, budget=command.budget, preferences=command.preferences)
    context = await _context(itinerary, data)
    try:
        itinerary = await run_in_threadpool(engine.apply, itinerary, Replan(days=list(range(command.days))), context)
    except PlanError as exc:
        if exc.code != "place_unavailable":
            raise
        # The empty plan is still useful: the notice says why, and the user can plan again later.
    saved = await run_in_threadpool(_create, owner, command, itinerary)
    return _detail(saved, context)


async def plan_detail(owner: UUID, plan_id: UUID, data: PlanningData) -> PlanDetail:
    saved = await run_in_threadpool(_load, owner, plan_id)
    return _detail(saved, await _context(saved.itinerary, data))


async def change_plan(owner: UUID, plan_id: UUID, command: OperationInput, data: PlanningData) -> PlanDetail:
    replay, saved = await run_in_threadpool(_prepare, owner, plan_id, command)
    context = await _context(saved.itinerary, data)
    if not replay:
        itinerary, parent = await _result(owner, saved, command, context)
        saved = await run_in_threadpool(_save, owner, plan_id, command, itinerary, parent)
    return _detail(saved, context)


async def preview_plan(owner: UUID, plan_id: UUID, command: OperationInput, data: PlanningData) -> PlanDetail:
    saved = await run_in_threadpool(_load, owner, plan_id)
    _check_version(saved.plan.version, command)
    context = await _context(saved.itinerary, data)
    itinerary, _ = await _result(owner, saved, command, context)
    # Still the saved version, so the same request can be sent as an operation next.
    return _detail(Saved(saved.plan, itinerary, saved.parent_version, saved.itinerary, saved.versions), context)


async def places(owner: UUID, plan_id: UUID, data: PlanningData) -> PlaceList:
    itinerary = (await run_in_threadpool(_load, owner, plan_id)).itinerary
    context = await _context(itinerary, data)
    used = {stop.place.id for day in itinerary.days for stop in day.stops if stop.place}
    return PlaceList(items=[place for place in context.places if place.id not in used], notices=list(context.notices))


async def suggestions(owner: UUID, plan_id: UUID, data: PlanningData, stop_id: UUID | None = None) -> SuggestionList:
    """For the whole plan, or the alternatives for one stop."""
    itinerary = (await run_in_threadpool(_load, owner, plan_id)).itinerary
    if stop_id is not None and all(stop.id != stop_id for day in itinerary.days for stop in day.stops):
        raise PlanError("unknown_stop")
    context = await _context(itinerary, data)
    if stop_id is None:
        items = await run_in_threadpool(optimiser.suggestions, itinerary, context)
    else:
        items = await run_in_threadpool(optimiser.alternatives, itinerary, stop_id, context)
    return SuggestionList(items=items, notices=list(context.notices))


async def _context(itinerary: Itinerary, data: PlanningData) -> PlanningContext:
    try:
        async with asyncio.timeout(PROVIDER_SECONDS):
            return await data.context(itinerary.destination, itinerary.days[0].date, len(itinerary.days), itinerary.preferences)
    except Exception as exc:
        # A saved plan must open and stay editable whatever happens to a provider.
        log_operation_failure(logger, operation="plan_context", error=exc)
        return PlanningContext(places=(), travel=lambda start, end, mode: None, notices=(Notice(code="provider_unavailable", severity="warning"),))


def _detail(saved: Saved, context: PlanningContext) -> PlanDetail:
    return PlanDetail(
        **saved.plan.model_dump(),
        itinerary=saved.itinerary,
        legs=optimiser.legs(saved.itinerary),
        budget_summary=optimiser.budget_summary(saved.itinerary),
        notices=optimiser.check(saved.itinerary, context),  # includes the notices of the context
        changes=engine.changes(saved.before, saved.itinerary) if saved.before else [],
        can_undo=saved.parent_version is not None,
        versions=saved.versions,
    )


async def _result(owner: UUID, saved: Saved, command: OperationInput, context: PlanningContext) -> tuple[Itinerary, int | None]:
    """The new content, and the version that undo goes back to from there."""
    operation = command.operation
    if isinstance(operation, Undo):
        if saved.parent_version is None:
            raise PlanError("nothing_to_undo")
        target = await run_in_threadpool(_load, owner, saved.plan.id, saved.parent_version)
        return target.itinerary, target.parent_version
    if isinstance(operation, Restore):
        target = await run_in_threadpool(_load, owner, saved.plan.id, operation.version)
        return target.itinerary, saved.plan.version
    return await run_in_threadpool(engine.apply, saved.itinerary, operation, context), saved.plan.version


def _owned(session: Session, owner: UUID, plan_id: UUID, *, lock: bool = False) -> Plan:
    query = select(Plan).where(Plan.id == plan_id, Plan.owner_id == owner)
    plan = session.scalar(query.with_for_update() if lock else query)
    if plan is None:
        raise failure(404, "NOT_FOUND", "The plan was not found.")
    return plan


def _read(session: Session, plan: Plan, version: int) -> Saved:
    rows = {row.version: row for row in session.scalars(select(PlanVersion).where(PlanVersion.plan_id == plan.id, PlanVersion.version.in_([version, version - 1])))}
    if version not in rows:
        raise PlanError("unknown_version")
    infos = session.execute(select(PlanVersion.version, PlanVersion.operation, PlanVersion.created_at).where(PlanVersion.plan_id == plan.id).order_by(PlanVersion.version))
    before = rows.get(version - 1)
    return Saved(
        plan=PlanView.model_validate(plan).model_copy(update={"version": version}),
        itinerary=Itinerary.model_validate(rows[version].snapshot),
        parent_version=rows[version].parent_version,
        before=Itinerary.model_validate(before.snapshot) if before else None,
        versions=[VersionInfo.model_validate(item) for item in infos],
    )


def _load(owner: UUID, plan_id: UUID, version: int | None = None) -> Saved:
    with transaction(owner) as session:
        plan = _owned(session, owner, plan_id)
        return _read(session, plan, version or plan.version)


def _digest(command: Contract) -> str:
    # An explicit null means something else than a field left out, so both count.
    return hashlib.sha256(command.model_dump_json(exclude_unset=True).encode()).hexdigest()


def _repeated(session: Session, plan: Plan, command: OperationInput) -> Saved | None:
    row = session.execute(select(PlanVersion.version, PlanVersion.digest).where(PlanVersion.plan_id == plan.id, PlanVersion.operation_id == command.operation_id)).one_or_none()
    if row is None:
        return None
    if row.digest != _digest(command.operation):
        raise failure(409, "OPERATION_CONFLICT", "This request identifier was already used for different content.")
    return _read(session, plan, row.version)


def _check_version(version: int, command: OperationInput) -> None:
    if version != command.expected_version:
        raise failure(409, "VERSION_CONFLICT", "The plan changed. Reload it before changing it again.")
    if version >= MAX_VERSIONS:
        raise failure(409, "VERSION_LIMIT", "This plan has reached its limit of changes.")


def _prepare(owner: UUID, plan_id: UUID, command: OperationInput) -> tuple[bool, Saved]:
    with transaction(owner) as session:
        plan = _owned(session, owner, plan_id)
        repeated = _repeated(session, plan, command)
        if repeated:
            return True, repeated
        _check_version(plan.version, command)
        return False, _read(session, plan, plan.version)


def _snapshot(itinerary: Itinerary) -> dict[str, object]:
    # The optimiser and the engine build copies without validation, so nothing is stored that could not be read again.
    snapshot = Itinerary.model_validate(itinerary.model_dump()).model_dump(mode="json")
    if len(json.dumps(snapshot)) > MAX_SNAPSHOT_BYTES:
        raise failure(409, "PLAN_TOO_LARGE", "This plan is too large to save.")
    return snapshot


def _new_id(owner: UUID, command: PlanInput) -> UUID:
    # Follows from the request, so the primary key stops a second plan even when two retries arrive together.
    return uuid5(owner, f"plan:{command.operation_id}") if command.operation_id else uuid4()


def _created(owner: UUID, command: PlanInput) -> Saved | None:
    """The plan an earlier, identical request made. Also refuses a new plan beyond the limit, before any provider is asked."""
    with transaction(owner) as session:
        plan = session.scalar(select(Plan).where(Plan.id == _new_id(owner, command), Plan.owner_id == owner)) if command.operation_id else None
        if plan is None:
            if (session.scalar(select(func.count()).select_from(Plan).where(Plan.owner_id == owner)) or 0) >= MAX_PLANS:
                raise failure(409, "PLAN_LIMIT", "You have reached the number of saved plans. Delete one first.")
            return None
        digest = session.scalar(select(PlanVersion.digest).where(PlanVersion.plan_id == plan.id, PlanVersion.version == 1))
        if digest != _digest(command):
            raise failure(409, "OPERATION_CONFLICT", "This request identifier was already used for different content.")
        return _read(session, plan, plan.version)


def _create(owner: UUID, command: PlanInput, itinerary: Itinerary) -> Saved:
    snapshot = _snapshot(itinerary)
    with transaction(owner) as session:
        ensure_profile(session, owner)
        plan = Plan(id=_new_id(owner, command), owner_id=owner, title=command.title, destination=itinerary.destination.name, start_date=command.start_date, days=command.days)
        session.add(plan)
        session.flush()
        session.add(PlanVersion(owner_id=owner, plan_id=plan.id, version=1, operation="create", operation_id=uuid4(), digest=_digest(command), snapshot=snapshot))
        session.flush()
        return _read(session, plan, 1)


def _save(owner: UUID, plan_id: UUID, command: OperationInput, itinerary: Itinerary, parent: int | None) -> Saved:
    snapshot = _snapshot(itinerary)
    with transaction(owner) as session:
        plan = _owned(session, owner, plan_id, lock=True)
        repeated = _repeated(session, plan, command)
        if repeated:
            return repeated
        _check_version(plan.version, command)
        plan.version += 1
        plan.updated_at = now()
        session.add(
            PlanVersion(
                owner_id=owner,
                plan_id=plan_id,
                version=plan.version,
                parent_version=parent,
                operation=command.operation.op,
                operation_id=command.operation_id,
                digest=_digest(command.operation),
                snapshot=snapshot,
            )
        )
        session.flush()
        return _read(session, plan, plan.version)
