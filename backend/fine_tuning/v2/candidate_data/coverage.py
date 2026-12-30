"""Which behaviours a dataset teaches, counted per language from its scenarios."""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable

from backend.fine_tuning.v2.candidate_contracts import MissingEssentialField, RequestIntent, prepared_required_fields
from backend.fine_tuning.v2.candidate_data.contracts import InputStyle, PreparedScenario
from backend.fine_tuning.v2.candidate_data.languages import LANGUAGE_ORDER
from backend.fine_tuning.v2.contracts import ProviderName, ProviderState


def _context_source(row: PreparedScenario) -> Iterable[str]:
    if row.request_context.prior_user_messages:
        yield "earlier message"
    if row.request_context.application_state is not None:
        yield "saved trip"
    if not row.request_context.prior_user_messages and row.request_context.application_state is None:
        yield "message alone"


def _failures(row: PreparedScenario) -> Iterable[str]:
    if row.grounded_context is not None:
        for provider, state in row.grounded_context.provider_states.items():
            if state not in (ProviderState.SUCCESS, ProviderState.NOT_REQUESTED):
                yield state.value


FAILURE_STATES = [state.value for state in ProviderState
                  if state not in (ProviderState.SUCCESS, ProviderState.NOT_REQUESTED)]
# (heading, values that must all be present, how to read them off a scenario)
AXES: tuple[tuple[str, list[str], Callable[[PreparedScenario], Iterable[str]]], ...] = (
    ("Intent", [item.value for item in RequestIntent], lambda row: [row.request_target.intent.value]),
    ("Tool", [item.value for item in ProviderName],
     lambda row: [item.value for item in row.request_target.requested_resources]),
    ("Provider problem", FAILURE_STATES, lambda row: set(_failures(row))),
    ("Trip edit", ["add", "remove", "replace", "move"],
     lambda row: [row.request_target.edit.operation] if row.request_target.edit else []),
    ("Missing detail", [item.value for item in MissingEssentialField],
     lambda row: {item.value for item in [*row.request_target.missing_essential_fields,
                                          *prepared_required_fields(row.request_target, row.request_context)]}),
    ("Context needed", ["message alone", "earlier message", "saved trip"], _context_source),
    ("Typing style", [item.value for item in InputStyle], lambda row: [row.input_style.value]),
)


def coverage_table(scenarios: list[PreparedScenario]) -> dict[str, dict[str, dict[str, int]]]:
    table = {}
    for heading, values, read in AXES:
        counts = Counter((value, row.language) for row in scenarios for value in read(row))
        table[heading] = {value: {language: counts[value, language] for language in LANGUAGE_ORDER} for value in values}
    return table


def coverage_gaps(scenarios: list[PreparedScenario]) -> list[str]:
    return [f"{heading}:{value}:{language}" for heading, rows in coverage_table(scenarios).items()
            for value, cells in rows.items() for language, count in cells.items() if not count]


def coverage_markdown(sets: dict[str, list[PreparedScenario]]) -> str:
    lines = ["# Coverage matrix", "", "Number of questions per language. 0 means not covered.", ""]
    for name, scenarios in sets.items():
        lines += [f"## {name}", ""]
        for heading, rows in coverage_table(scenarios).items():
            lines += [f"| {heading} | " + " | ".join(LANGUAGE_ORDER) + " |", "| --- |" + " ---: |" * len(LANGUAGE_ORDER)]
            lines += [f"| {value} | " + " | ".join(str(count) for count in cells.values()) + " |"
                      for value, cells in rows.items()] + [""]
    return "\n".join(lines)
