"""Keep model output inside the private v2_1 contracts while it is generated.

The grammar comes from the Pydantic contracts plus what the server already knows
(usable resource IDs, supplied facts, trip calendar, untouched days). It never
sees an expected answer. Greedy output that was already valid is unchanged.
"""
from __future__ import annotations

import codecs
import json
import re
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

from pydantic import ValidationError

from backend.fine_tuning.v2.candidate_contracts import (
    DecisionState, GroundingKind, PreparedConstraints, PreparedGroundedContext,
    PreparedGroundedDecision, PreparedRequestContext, PreparedRequestPlan, RequestIntent, TripEdit,
    contains_authoritative_prose, validate_request_plan_policy,
)
from backend.fine_tuning.v2.candidate_evidence import (
    RESOURCE_PROVIDER, ProviderEvidence, validate_prepared_decision,
)
from backend.fine_tuning.v2.contracts import ProviderName, ProviderState

Path = tuple[str | int, ...]
_USABLE = {ProviderState.SUCCESS, ProviderState.NOT_REQUESTED}
_DIRECT = {RequestIntent.CLARIFY_REQUEST, RequestIntent.GENERAL_TRAVEL_QUESTION,
           RequestIntent.OUT_OF_SCOPE, RequestIntent.CONVERSATION}
_DATE_PREFIX = re.compile(
    r"\d{0,4}|\d{4}-(?:0[1-9]?|1[0-2]?)?|\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]?|[12]\d?|3[01]?)?")
_REFERENCE = re.compile(r"\{[^{}]*\}")
_RESOURCE_START = re.compile(r'"requested_resources":\[(?:"[a-z]+",)*"?$')


class _Partial(Exception):
    """Valid so far; more text is needed."""


class _Invalid(Exception):
    """No continuation of this text can satisfy the contract."""


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


class Grammar:
    """Prefix checker for compact JSON. Subclasses narrow it with server state."""

    model: type[PreparedRequestPlan] | type[PreparedGroundedDecision]

    def __init__(self) -> None:
        self.schema = self.model.model_json_schema()
        self.root: dict[str, Any] = {}
        self.taken: list[Any] = []

    def keys(self, path: Path, value: dict[str, Any], keys: list[str]) -> list[str]:
        return keys

    def options(self, path: Path, schema: dict[str, Any]) -> list[Any] | None:
        if "const" in schema:
            return [schema["const"]]
        return schema.get("enum")

    def message_ok(self, prefix: str) -> bool:
        return True

    def close(self, path: Path, value: Any) -> None:
        """Raise ValueError when a finished object or list is not acceptable."""

    def check(self, text: str) -> str:
        self.root = {}
        try:
            _, end = self._read(self.schema, text, 0, ())
        except _Partial:
            return "partial"
        except _Invalid:
            return "invalid"
        return "complete" if end == len(text) else "invalid"

    def _literal(self, text: str, start: int, options: list[str]) -> str:
        for option in options:
            if text.startswith(option, start):
                return option
        if any(option.startswith(text[start:]) for option in options):
            raise _Partial
        raise _Invalid

    def _read(self, schema: dict[str, Any], text: str, start: int, path: Path) -> tuple[Any, int]:
        if "anyOf" in schema:  # optional field: the format omits nulls
            schema = next(item for item in schema["anyOf"] if item.get("type") != "null")
        if "$ref" in schema:
            schema = self.schema["$defs"][schema["$ref"].rsplit("/", 1)[-1]]
        options = self.options(path, schema)
        if options is not None:
            if path and isinstance(path[-1], int):
                options = [option for option in options if option not in self.taken]
            literal = self._literal(text, start, [_dump(option) for option in options])
            return json.loads(literal), start + len(literal)
        kind = schema["type"]
        if kind == "object":
            return self._object(schema, text, start, path)
        if kind == "array":
            return self._array(schema, text, start, path)
        if kind == "integer":
            return self._integer(schema, text, start)
        if kind == "string":
            return self._string(schema, text, start, path)
        raise NotImplementedError(f"unsupported_schema_type:{kind}")

    def _finish(self, path: Path, value: Any) -> None:
        try:
            self.close(path, value)
        except (ValueError, ValidationError) as exc:
            raise _Invalid from exc

    def _object(self, schema: dict[str, Any], text: str, start: int, path: Path) -> tuple[Any, int]:
        value: dict[str, Any] = {} if path else self.root
        at = start + len(self._literal(text, start, ["{"]))
        while True:
            keys = self.keys(path, value, [key for key in schema["properties"] if key not in value])
            openings = [("," if value else "") + _dump(key) + ":" for key in keys]
            token = self._literal(text, at, ["}", *openings])
            at += len(token)
            if token == "}":
                if set(schema.get("required", ())) - set(value):
                    raise _Invalid
                self._finish(path, value)
                return value, at
            key = keys[openings.index(token)]
            value[key], at = self._read(schema["properties"][key], text, at, (*path, key))

    def _array(self, schema: dict[str, Any], text: str, start: int, path: Path) -> tuple[Any, int]:
        # The format omits empty lists, so at least one item is required.
        value: list[Any] = []
        at = start + len(self._literal(text, start, ["["]))
        while True:
            # Expose earlier items so later ones can be checked against them.
            if len(path) == 1:
                self.root[str(path[0])] = value
            self.taken = value
            item, at = self._read(schema["items"], text, at, (*path, len(value)))
            value.append(item)
            separator = self._literal(text, at, ["]", ","])
            at += 1
            if separator == "]":
                self._finish(path, value)
                return value, at
            if len(value) >= schema["maxItems"]:
                raise _Invalid

    def _integer(self, schema: dict[str, Any], text: str, start: int) -> tuple[int, int]:
        digits = re.match(r"\d*", text[start:])[0]  # type: ignore[index]
        end = start + len(digits)
        if not digits:
            raise _Partial if end == len(text) else _Invalid
        if (len(digits) > 1 and digits[0] == "0") or int(digits) > schema["maximum"]:
            raise _Invalid
        if end == len(text):
            raise _Partial
        if int(digits) < schema["minimum"]:
            raise _Invalid
        return int(digits), end

    def _string(self, schema: dict[str, Any], text: str, start: int, path: Path) -> tuple[str, int]:
        at = start + len(self._literal(text, start, ['"']))
        closing = re.match(r'(?:[^"\\\x00-\x1f]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))*', text[at:])[0]  # type: ignore[index]
        end = at + len(closing)
        value = json.loads(f'"{closing}"')
        finished = text.startswith('"', end)
        if not finished and not re.fullmatch(r"(?:\\(?:u[0-9a-fA-F]{0,3})?)?", text[end:]):
            raise _Invalid
        if len(value) > schema.get("maxLength", 600):
            raise _Invalid
        if schema.get("format") == "date":
            if not _DATE_PREFIX.fullmatch(value):
                raise _Invalid
            if finished:
                try:
                    date.fromisoformat(value)
                except ValueError as exc:
                    raise _Invalid from exc
        elif "pattern" in schema:
            if schema["pattern"] != "^[A-Z]{3}$":
                raise NotImplementedError("unsupported_schema_pattern")
            if not re.fullmatch(r"[A-Z]{3}" if finished else r"[A-Z]{0,3}", value):
                raise _Invalid
        if path == ("assistant_message",) and not self.message_ok(value):
            raise _Invalid
        if not finished:
            raise _Partial
        if not value.strip() or "{" in _REFERENCE.sub("", value):
            raise _Invalid
        return value, end + 1


class RequestGrammar(Grammar):
    model = PreparedRequestPlan

    def __init__(self, context: PreparedRequestContext) -> None:
        super().__init__()
        self.context = context

    def keys(self, path: Path, value: dict[str, Any], keys: list[str]) -> list[str]:
        if path or "intent" not in value:
            return keys
        blocked = {"assistant_message", "missing_essential_fields"}
        if value["intent"] in _DIRECT:
            blocked = {"requested_resources", "place_search", "weather_scope", "edit"}
            if value["intent"] != RequestIntent.CLARIFY_REQUEST:
                blocked.add("missing_essential_fields")
        if value["intent"] != RequestIntent.MODIFY_ITINERARY:
            blocked.add("edit")
        resources = value.get("requested_resources")
        if resources is not None:
            blocked |= {key for key, name in (("place_search", "places"), ("weather_scope", "weather"))
                        if name not in resources}
        return [key for key in keys if key not in blocked]

    def options(self, path: Path, schema: dict[str, Any]) -> list[Any] | None:
        options = super().options(path, schema)
        if path != ("intent",) or options is None:
            return options
        if "edit" in self.root:
            return [RequestIntent.MODIFY_ITINERARY.value]
        if "missing_essential_fields" in self.root:
            return [RequestIntent.CLARIFY_REQUEST.value]
        if "assistant_message" in self.root:
            return [option for option in options if option in _DIRECT]
        if {"requested_resources", "place_search", "weather_scope"} & set(self.root):
            return [option for option in options if option not in _DIRECT]
        return options

    def close(self, path: Path, value: Any) -> None:
        if path == ("edit",):
            TripEdit.model_validate(value)
        elif path == ("extracted_constraints",):
            PreparedConstraints.model_validate(value)
        elif path == ("requested_resources",):
            if any(key in self.root and name not in value
                   for key, name in (("place_search", "places"), ("weather_scope", "weather"))):
                raise ValueError("scope_requires_its_resource")
        elif not path:
            validate_request_plan_policy(PreparedRequestPlan.model_validate(value), self.context)


class GroundedGrammar(Grammar):
    model = PreparedGroundedDecision

    def __init__(self, context: PreparedGroundedContext, evidence: list[ProviderEvidence],
                 validate: Callable[[PreparedGroundedDecision], None]) -> None:
        super().__init__()
        self.context, self.validate = context, validate
        self.evidence = {item.resource.resource_id: item for item in evidence}
        self.modifying = context.request_plan.intent == RequestIntent.MODIFY_ITINERARY
        self.existing = {day.day: json.loads(day.model_dump_json(exclude_defaults=True))
                         for day in context.existing_itinerary}
        self.references = [f"{resource_id}.{key}" for resource_id, facts in context.facts.items() for key in facts]
        requested = context.request_plan.requested_resources
        self.ids = {
            kind: [resource.resource_id for resource in context.available_resources
                   if resource.kind == kind and resource.usable
                   and context.provider_states[RESOURCE_PROVIDER[kind]] in _USABLE
                   and (self.modifying or RESOURCE_PROVIDER[kind] in requested
                        # Choosing uses options already on screen; nothing is requested.
                        or (context.request_plan.intent == RequestIntent.SELECT_OPTION and kind != GroundingKind.PLACE))]
            for kind in GroundingKind
        }

    def _day_ids(self, path: Path) -> list[str]:
        """Activities that are eligible on this day and not used on another."""
        number = int(path[1]) + 1
        kind = GroundingKind.PLACE if path[2] == "ordered_place_ids" else GroundingKind.EVENT
        days = [*self.root["itinerary"], *(day for key, day in self.existing.items()
                                           if self.modifying and key not in self.context.modified_days)]
        used = {value for day in days for key in ("ordered_place_ids", "event_ids") for value in day.get(key, [])}
        search = self.context.request_plan.place_search
        return [value for value in self.ids[kind]
                if value not in used and self._date(number) in self.evidence[value].eligible_dates
                and (kind == GroundingKind.EVENT or search is None
                     or self.evidence[value].place_category == search.category)]

    def _date(self, number: int) -> date | None:
        trip = self.context.trip
        return trip.start_date + timedelta(days=number - 1) if trip and number <= trip.days else None

    def keys(self, path: Path, value: dict[str, Any], keys: list[str]) -> list[str]:
        if not path:
            blocked = set()
            planning = {RequestIntent.PLAN_ITINERARY, RequestIntent.MODIFY_ITINERARY}
            if self.context.request_plan.intent not in planning or self.context.trip is None:
                blocked.add("itinerary")
            if not self.ids[GroundingKind.PLACE]:
                blocked.add("place_ids")
            if value.get("state") in {"needs_clarification", "unavailable", "out_of_scope"}:
                blocked |= {"itinerary", "place_ids"}
            return [key for key in keys if key not in blocked]
        if path == ("selections",):
            if self.root.get("state") in {"needs_clarification", "unavailable", "out_of_scope"}:
                return []
            return [key for key in keys if self.ids[GroundingKind(key.removesuffix("_ids"))]]
        if len(path) == 2:
            return [key for key in keys if key in ("day", "date") or self._day_ids((*path, key))]
        return keys

    def options(self, path: Path, schema: dict[str, Any]) -> list[Any] | None:
        plan = self.context.request_plan
        if path == ("intent",):
            return [plan.intent.value]
        if path == ("response_language",):
            return [plan.response_language]
        if path == ("state",):
            return self._states(schema["enum"])
        if path == ("selections",) and self.modifying:
            return [json.loads(self.context.existing_selections.model_dump_json(exclude_defaults=True))]
        if path[:1] == ("selections",) and len(path) == 3:
            return self.ids[GroundingKind(str(path[1]).removesuffix("_ids"))]
        if path[:1] == ("place_ids",) and len(path) == 2:
            search = plan.place_search
            return [value for value in self.ids[GroundingKind.PLACE]
                    if search is None or self.evidence[value].place_category == search.category]
        if path[:1] == ("itinerary",) and len(path) >= 2:
            number = int(path[1]) + 1
            day_date = self._date(number)
            if day_date is None:
                return []
            if len(path) == 2:  # days nobody asked to change are copied, not rewritten
                untouched = self.modifying and number not in self.context.modified_days
                return [self.existing[number]] if untouched else None
            if path[2] == "day":
                return [number]
            if path[2] == "date":
                return [day_date.isoformat()]
            if len(path) == 4:
                return self._day_ids(path)
        return super().options(path, schema)

    def _states(self, states: list[str]) -> list[str]:
        """Once everything else is written, offer only states the backend accepts."""
        if {"assistant_message", "intent", "response_language", "schema_version", "selections"} - set(self.root):
            return states
        accepted = []
        for state in states:
            try:
                self.validate(PreparedGroundedDecision.model_validate({**self.root, "state": state}))
            except ValueError:
                continue
            accepted.append(DecisionState(state).value)
        return accepted

    def message_ok(self, prefix: str) -> bool:
        prose = _REFERENCE.sub("", prefix)
        if any(match[1:-1] not in self.references for match in _REFERENCE.findall(prefix)) or "}" in prose:
            return False
        prose, opened, reference = prose.partition("{")
        if opened and not any(option.startswith(reference) for option in self.references):
            return False
        if self.context.facts and re.search(r"\d", prose):
            return False
        return not contains_authoritative_prose(prose)

    def close(self, path: Path, value: Any) -> None:
        if path[:1] == ("itinerary",) and len(path) == 2 and not (
                value.get("ordered_place_ids") or value.get("event_ids")):
            raise ValueError("itinerary_day_requires_activity")
        if path == ("itinerary",) and self.modifying and len(value) != len(self.existing):
            raise ValueError("modified_itinerary_must_stay_complete")
        if not path:
            self.validate(PreparedGroundedDecision.model_validate(value))


def grammar_for(context: PreparedRequestContext | PreparedGroundedContext,
                evidence: list[ProviderEvidence] | None = None, *, evaluated_at: Any = None) -> Grammar:
    if isinstance(context, PreparedRequestContext):
        return RequestGrammar(context)
    items = evidence or []
    return GroundedGrammar(context, items, lambda decision: validate_prepared_decision(
        decision, context, items, evaluated_at=evaluated_at))


def token_bytes(tokenizer: Any) -> list[bytes | None]:
    """Bytes per token ID; ``None`` for special tokens (GPT-2 byte alphabet)."""
    printable = [*range(33, 127), *range(161, 173), *range(174, 256)]
    alphabet = {chr(value): value for value in printable}
    alphabet |= {chr(256 + index): value for index, value in enumerate(
        value for value in range(256) if value not in printable)}
    added = set(tokenizer.get_added_vocab().values())
    tokens = tokenizer.convert_ids_to_tokens(list(range(len(tokenizer))))
    return [None if index in added else bytes(alphabet[char] for char in token)
            for index, token in enumerate(tokens)]


class ConstrainedGreedy:
    """Logits processor: take the model's highest-ranked token the grammar allows."""

    def __init__(self, grammar: Grammar, table: list[bytes | None], prompt_length: int, eos_id: int) -> None:
        self.grammar, self.table = grammar, table
        self.prompt_length, self.eos_id = prompt_length, eos_id
        self.outcome = "incomplete"
        self.interventions = 0

    def _check(self, data: bytes) -> str:
        decoder = codecs.getincrementaldecoder("utf-8")()
        try:
            text = decoder.decode(data)
        except UnicodeDecodeError:
            return "invalid"
        # A half-written character is only possible inside free text.
        return self.grammar.check(text + "·") if decoder.getstate()[0] else self.grammar.check(text)

    def choose(self, written: bytes, ranked: Any, rest: Callable[[], Any] = list) -> int:
        if self._check(written) == "complete":
            self.outcome = "complete"
            return self.eos_id
        for rank, token in enumerate(ranked):
            piece = self.table[token] if token < len(self.table) else None
            if piece and self._check(written + piece) != "invalid":
                self.interventions += rank > 0
                return token
            if rank == 0 and piece and self._names_unknown_resource(written, piece):
                # Never swap an unknown tool for a registered one: decline instead.
                self.outcome = "unsupported_request"
                return self.eos_id
        # Rare: the model ranks every allowed token very low. Rule out first bytes, then search the rest.
        starts = {value for value in range(256) if self._check(written + bytes([value])) != "invalid"}
        for token in rest() if starts else ():
            piece = self.table[token] if token < len(self.table) else None
            if piece and piece[0] in starts and self._check(written + piece) != "invalid":
                self.interventions += 1
                return token
        self.outcome = "dead_end"
        return self.eos_id

    @staticmethod
    def _names_unknown_resource(written: bytes, piece: bytes) -> bool:
        word = re.match(r'"?([a-z_]+)', piece.decode("utf-8", "ignore"))
        return bool(word and _RESOURCE_START.search(written.decode("utf-8", "ignore")) and not any(
            name.value.startswith(word[1]) or word[1].startswith(name.value) for name in ProviderName))

    def __call__(self, input_ids: Any, scores: Any) -> Any:
        import torch

        written = b"".join(self.table[token] or b"" for token in input_ids[0][self.prompt_length:].tolist())
        token = self.choose(written, torch.topk(scores[0], 4096).indices.tolist(),
                            lambda: torch.argsort(scores[0], descending=True)[4096:].tolist())
        forced = torch.full_like(scores, float("-inf"))
        forced[0, token] = 0
        return forced
