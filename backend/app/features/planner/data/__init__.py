"""Collects everything the planner needs from providers. The planner itself never uses the network."""

from __future__ import annotations

from functools import lru_cache
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from backend.app.features.planner.contracts import PlanningData


@lru_cache(maxsize=1)
def planning_data() -> PlanningData:
    """One shared instance, so that caches and quotas are shared too."""
    # Imported here because the hotel service uses ``guard`` from this package.
    from .collect import CollectedData

    return CollectedData()
