"""What was said in a chat or beside a plan. Only in memory, for half an hour, and gone with the chat, the plan or the account."""

from __future__ import annotations

from threading import Lock
from time import monotonic
from typing import Any
from uuid import UUID

KEEP_SECONDS, KEEP_ITEMS = 1800, 500
# shortcut: kept in this process and lost on restart, move to the database once there is more than one worker.
_talks: dict[tuple[UUID | str, UUID | str], tuple[float, Any]] = {}
_lock = Lock()


def keep(owner: UUID | str, plan_id: UUID | str, state: Any) -> None:
    with _lock:
        _talks.pop((owner, plan_id), None)
        _talks[owner, plan_id] = (monotonic(), state)
        _tidy()


def recall(owner: UUID | str, plan_id: UUID | str) -> Any:
    with _lock:
        _tidy()
        return _talks.get((owner, plan_id), (0, None))[1]


def forget(owner: UUID | str, plan_id: UUID | str | None = None) -> None:
    with _lock:
        for key in [key for key in _talks if key[0] == owner and plan_id in (None, key[1])]:
            del _talks[key]


def _tidy() -> None:
    """Entries are in the order they were last used."""
    now, extra = monotonic(), len(_talks) - KEEP_ITEMS
    for number, (key, (seen, _)) in enumerate(list(_talks.items())):
        if number < extra or now - seen > KEEP_SECONDS:
            del _talks[key]
