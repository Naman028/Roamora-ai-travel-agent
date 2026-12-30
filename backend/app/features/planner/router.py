from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Coroutine
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from backend.app.core.request_controls import GenerationRequestController
from backend.app.core.security import require_api_key
from backend.app.features.accounts.auth import failure, require_identity
from backend.app.features.accounts.request_boundary import AccountRoute
from backend.app.features.planner import service
from backend.app.features.planner.contracts import OperationInput, PlaceList, PlanDetail, PlanError, PlanInput, PlanList, PlanningData, SuggestionList

MESSAGES = {
    "unknown_stop": "This stop is not in the plan.",
    "unknown_place": "This place is not among the candidates.",
    "place_already_planned": "This place is already in the plan.",
    "unknown_day": "The plan has no such day.",
    "stop_locked": "This stop is locked. Unlock it first.",
    "no_time_left": "There is no free time for this on that day.",
    "day_full": "That day already has as many stops as it can hold.",
    "invalid_order": "The new order must name every stop of the day once.",
    "invalid_time": "The stop does not fit into its day at this time.",
    "nothing_to_undo": "There is nothing to undo.",
    "unknown_version": "The plan has no such version.",
    "place_not_found": "The destination was not found.",
    "place_ambiguous": "Several places have this name. Add the country or the region.",
    "place_unavailable": "Place search is temporarily unavailable. Please try again shortly.",
}


class PlannerRoute(AccountRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[object, object, Response]]:
        handler = super().get_route_handler()

        async def planner_handler(request: Request) -> Response:
            try:
                return await handler(request)
            except PlanError as exc:
                status = 503 if exc.code == "place_unavailable" else 404 if exc.code == "place_not_found" or exc.code.startswith("unknown_") else 409
                message = f"{MESSAGES[exc.code]} Found: {exc.detail}" if exc.code == "place_ambiguous" and exc.detail else MESSAGES[exc.code]
                raise failure(status, exc.code.upper(), message) from exc

        return planner_handler


limits = GenerationRequestController(rate=60, concurrent=4, prefix="PLANNER")


async def planning_limit(owner: UUID = Depends(require_identity)) -> AsyncIterator[None]:
    """Every one of these requests may ask providers whose quota all users share."""
    limits.acquire(str(owner))
    try:
        yield
    finally:
        limits.release(str(owner))


def provider_data() -> PlanningData:
    from backend.app.features.planner.data import planning_data

    return planning_data()


def limited_data(_: None = Depends(planning_limit), data: PlanningData = Depends(provider_data)) -> PlanningData:
    return data


router = APIRouter(route_class=PlannerRoute, prefix="/account/plans", tags=["plans"], dependencies=[Depends(require_api_key)])


@router.get("", response_model=PlanList)
def plans(owner: UUID = Depends(require_identity), offset: int = Query(default=0, ge=0, le=10000)) -> PlanList:
    return service.list_plans(owner, offset)


@router.post("", response_model=PlanDetail, status_code=201)
async def create_plan(command: PlanInput, owner: UUID = Depends(require_identity), data: PlanningData = Depends(limited_data)) -> PlanDetail:
    return await service.create_plan(owner, command, data)


@router.get("/{plan_id}", response_model=PlanDetail)
async def plan(plan_id: UUID, owner: UUID = Depends(require_identity), data: PlanningData = Depends(limited_data)) -> PlanDetail:
    return await service.plan_detail(owner, plan_id, data)


@router.delete("/{plan_id}", status_code=204)
def remove_plan(plan_id: UUID, owner: UUID = Depends(require_identity)) -> Response:
    service.delete_plan(owner, plan_id)
    return Response(status_code=204)


@router.post("/{plan_id}/operations", response_model=PlanDetail)
async def change_plan(plan_id: UUID, command: OperationInput, owner: UUID = Depends(require_identity), data: PlanningData = Depends(limited_data)) -> PlanDetail:
    return await service.change_plan(owner, plan_id, command, data)


@router.post("/{plan_id}/preview", response_model=PlanDetail)
async def preview_plan(plan_id: UUID, command: OperationInput, owner: UUID = Depends(require_identity), data: PlanningData = Depends(limited_data)) -> PlanDetail:
    return await service.preview_plan(owner, plan_id, command, data)


@router.get("/{plan_id}/places", response_model=PlaceList)
async def places(plan_id: UUID, owner: UUID = Depends(require_identity), data: PlanningData = Depends(limited_data)) -> PlaceList:
    return await service.places(owner, plan_id, data)


@router.get("/{plan_id}/suggestions", response_model=SuggestionList)
async def suggestions(plan_id: UUID, owner: UUID = Depends(require_identity), data: PlanningData = Depends(limited_data)) -> SuggestionList:
    return await service.suggestions(owner, plan_id, data)


@router.get("/{plan_id}/stops/{stop_id}/alternatives", response_model=SuggestionList)
async def alternatives(plan_id: UUID, stop_id: UUID, owner: UUID = Depends(require_identity), data: PlanningData = Depends(limited_data)) -> SuggestionList:
    return await service.suggestions(owner, plan_id, data, stop_id)
