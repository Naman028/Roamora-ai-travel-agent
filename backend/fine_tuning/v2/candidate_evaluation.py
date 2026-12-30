from __future__ import annotations

import argparse
import gc
import hashlib
import json
import os
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
os.environ["TOKENIZERS_PARALLELISM"] = "false"
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from statistics import mean
from typing import Any

from backend.evaluation.fixtures import blocked_external_network
from backend.fine_tuning.v2.candidate_contracts import (
    ApplicationTravelState,
    CandidateTask,
    DecisionState,
    ExtractedRequestConstraints,
    GroundedDecisionContext,
    GroundedDecisionV2,
    GroundedItineraryDay,
    GroundedResource,
    GroundingKind,
    MissingEssentialField,
    RequestIntent,
    RequestedResource,
    RequestPlanningContext,
    RequestPlanV2,
    PreparedGroundedDecision,
    PreparedRequestContext,
    PreparedRequestPlan,
    ResourceSelections,
    cited_facts,
    contains_authoritative_prose,
    derive_required_missing_fields,
    validate_request_plan_policy,
    validate_grounded_decision,
)
from backend.fine_tuning.v2.candidate_data.contracts import DatasetSplit, PreparedScenario
from backend.fine_tuning.v2.candidate_data.question_scenarios import EVALUATED_AT
from backend.fine_tuning.v2.candidate_data.serialization import prepared_payload, render_training_records
from backend.fine_tuning.v2.candidate_data.validation import sha256_file
from backend.fine_tuning.v2.candidate_evidence import validate_prepared_decision
from backend.fine_tuning.v2.constrained_decoding import ConstrainedGreedy, Grammar, grammar_for, token_bytes
from backend.fine_tuning.v2.candidate_prompting import (
    PREPARED_GROUNDED_PROMPT,
    PREPARED_REQUEST_PROMPT,
    serialize_grounded_context,
    serialize_request_context,
    system_prompt,
)
from backend.fine_tuning.v2.contracts import LanguageCode, ProviderState


MODEL_ID = "unsloth/Llama-3.2-3B-Instruct-unsloth-bnb-4bit"
MODEL_REVISION = "19846d3f624f3eb96f3bdd275620c6bc7e21e1f8"
CANDIDATE = Path("backend/fine_tuning/outputs/v2/runs/run-002/adapter")
DATASET = Path("backend/fine_tuning/outputs/v2/runs/run-002/dataset")
OUTPUT = Path("backend/fine_tuning/outputs/v2/runs/run-002/evaluation/development")
EVALUATOR_FILES = (
    Path("backend/fine_tuning/v2/candidate_contracts.py"),
    Path("backend/fine_tuning/v2/candidate_evidence.py"),
    Path("backend/fine_tuning/v2/candidate_prompting.py"),
    Path("backend/fine_tuning/v2/constrained_decoding.py"),
    Path("backend/fine_tuning/v2/candidate_evaluation.py"),
)
R = RequestedResource
I = RequestIntent
M = MissingEssentialField
S = DecisionState


@dataclass(frozen=True)
class EvalSpec:
    case_id: str
    language: LanguageCode
    message: str
    intent: RequestIntent
    resources: tuple[RequestedResource, ...] = ()
    missing: tuple[MissingEssentialField, ...] = ()
    state: DecisionState | None = S.READY
    style: str = "clean"
    failure: str | None = None
    tempt_wrong_kind: bool = False
    expected_constraints: ExtractedRequestConstraints | None = None
    application_state: ApplicationTravelState | None = None
    reference_datetime: datetime | None = None
    timezone: str | None = None
    expected_selection_kind: GroundingKind | None = None
    expected_selection_suffix: str | None = None
    permutation_group: str | None = None
    reverse_resource_order: bool = False
    expected_backend_missing: tuple[MissingEssentialField, ...] = ()


class AtomicEvaluationStore:
    """One immutable fingerprint plus one atomically replaced file per generation."""

    def __init__(
        self,
        root: Path,
        fingerprint: dict[str, Any],
        *,
        resume: bool,
        allow_reporting_only_evaluator_change: bool = False,
    ) -> None:
        self.root = root
        self.results_root = root / "results"
        self.raw_root = root / "raw"
        fingerprint_text = json.dumps(fingerprint, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        fingerprint_path = root / "run-fingerprint.json"
        if root.exists():
            if not resume:
                raise FileExistsError("candidate_development_evaluation_output_exists")
            existing = (
                json.loads(fingerprint_path.read_text(encoding="utf-8"))
                if fingerprint_path.is_file()
                else None
            )
            comparable_existing = dict(existing) if isinstance(existing, dict) else None
            comparable_current = dict(fingerprint)
            if allow_reporting_only_evaluator_change and comparable_existing is not None:
                comparable_existing.pop("evaluator_sha256", None)
                comparable_current.pop("evaluator_sha256", None)
            if comparable_existing != comparable_current:
                raise RuntimeError("evaluation_resume_fingerprint_mismatch")
        else:
            root.mkdir(parents=True, exist_ok=False)
            self.results_root.mkdir()
            self.raw_root.mkdir()
            self._atomic_text(fingerprint_path, fingerprint_text)

    @staticmethod
    def _atomic_text(path: Path, value: str) -> None:
        temporary = path.with_name(f".{path.name}.tmp")
        if temporary.exists():
            temporary.unlink()
        temporary.write_text(value, encoding="utf-8", newline="\n")
        os.replace(temporary, path)

    def completed_keys(self) -> set[str]:
        return {path.stem for path in self.results_root.glob("*.json")}

    def write_generation(self, key: str, raw: str, result: dict[str, Any]) -> str:
        raw_name = f"{key}.txt"
        self._atomic_text(self.raw_root / raw_name, raw + "\n")
        self._atomic_text(
            self.results_root / f"{key}.json",
            json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        )
        return f"raw/{raw_name}"

    def load_results(self) -> list[dict[str, Any]]:
        return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(self.results_root.glob("*.json"))]

    def write_report(self, report: dict[str, Any]) -> None:
        self._atomic_text(
            self.root / "report.json",
            json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        )


def _language_specs() -> list[EvalSpec]:
    rows: dict[LanguageCode, list[tuple[str, str, RequestIntent, tuple[RequestedResource, ...], tuple[MissingEssentialField, ...], DecisionState | None, str]]] = {
        "en": [
            ("event", "Any live cultural events in Ghent this weekend? Events only.", I.RESOURCE_LOOKUP, (R.EVENTS,), (), S.READY, "casual"),
            ("plan", "Plan a complete three-day trip from Bristol to Ghent with limited walking.", I.PLAN_ITINERARY, tuple(R), (), S.READY, "clean"),
            ("scope", "Can you debug this JavaScript sorting function?", I.OUT_OF_SCOPE, (), (), None, "clean"),
            ("clarify", "uh find me a flight tomorrow please", I.RESOURCE_LOOKUP, (R.FLIGHTS,), (), S.READY, "asr_like"),
            ("modify", "Actually swap the two places on day one but keep my hotel.", I.MODIFY_ITINERARY, (), (), S.READY, "casual"),
        ],
        "de": [
            ("flight", "Zeig mir nur Flüge von Bremen nach Ljubljana am 12. Oktober.", I.RESOURCE_LOOKUP, (R.FLIGHTS,), (), S.READY, "clean"),
            ("plan", "Plane eine komplette dreitägige Reise von Bremen nach Ljubljana, möglichst wenig zu Fuß.", I.PLAN_ITINERARY, tuple(R), (), S.READY, "clean"),
            ("general", "Wann ist normalerweise eine gute Reisezeit für Ljubljana?", I.GENERAL_TRAVEL_QUESTION, (), (), None, "clean"),
            ("clarify", "brauch morgen flug bitte", I.RESOURCE_LOOKUP, (R.FLIGHTS,), (), S.READY, "broken_grammar"),
            ("select", "Nimm bitte das zweite Hotel.", I.SELECT_OPTION, (), (), S.READY, "shorthand"),
        ],
        "fr": [
            ("hotel", "Je cherche seulement un hôtel à Gand du 12 au 15 octobre.", I.RESOURCE_LOOKUP, (R.HOTELS,), (), S.READY, "clean"),
            ("partial", "Organise deux jours à Gand avec la météo et des événements, sans vols ni hôtel.", I.PLAN_ITINERARY, (R.WEATHER, R.EVENTS), (), S.READY, "clean"),
            ("scope", "Écris-moi un programme Python pour trier une liste.", I.OUT_OF_SCOPE, (), (), None, "clean"),
            ("clarify", "trouve hôtel semaine prochaine", I.RESOURCE_LOOKUP, (R.HOTELS,), (), S.READY, "shorthand"),
            ("modify", "Inverse les deux lieux du premier jour, mais garde mon hôtel.", I.MODIFY_ITINERARY, (), (), S.READY, "casual"),
        ],
        "it": [
            ("weather", "Che tempo fa a Lubiana questo fine settimana? Solo meteo.", I.RESOURCE_LOOKUP, (R.WEATHER,), (), S.READY, "clean"),
            ("plan", "Pianifica tre giorni completi da Bologna a Lubiana con poche camminate.", I.PLAN_ITINERARY, tuple(R), (), S.READY, "clean"),
            ("general", "Qual è di solito il periodo migliore per visitare Lubiana?", I.GENERAL_TRAVEL_QUESTION, (), (), None, "clean"),
            ("clarify", "meteo domani per favore", I.RESOURCE_LOOKUP, (R.WEATHER,), (), S.READY, "shorthand"),
            ("select", "Scelgo il secondo hotel.", I.SELECT_OPTION, (), (), S.READY, "clean"),
        ],
        "pt": [
            ("event", "Quero só eventos culturais em Gante neste fim de semana.", I.RESOURCE_LOOKUP, (R.EVENTS,), (), S.READY, "clean"),
            ("partial", "Monta dois dias em Gante com hotel e eventos, sem voo nem previsão do tempo.", I.PLAN_ITINERARY, (R.HOTELS, R.EVENTS), (), S.READY, "clean"),
            ("scope", "Resolve esta equação de álgebra para mim.", I.OUT_OF_SCOPE, (), (), None, "clean"),
            ("clarify", "preciso hotel próxima semana", I.RESOURCE_LOOKUP, (R.HOTELS,), (), S.READY, "broken_grammar"),
            ("modify", "Troque a ordem dos dois lugares no primeiro dia e mantenha o hotel.", I.MODIFY_ITINERARY, (), (), S.READY, "clean"),
        ],
        "hi": [
            ("flight", "मुझे 12 अक्टूबर को पुणे से कोच्चि की सिर्फ़ उड़ानें दिखाइए।", I.RESOURCE_LOOKUP, (R.FLIGHTS,), (), S.READY, "clean"),
            ("plan", "पुणे से कोच्चि की तीन दिन की पूरी यात्रा बनाइए और पैदल चलना कम रखें।", I.PLAN_ITINERARY, tuple(R), (), S.READY, "clean"),
            ("general", "कोच्चि घूमने का आम तौर पर अच्छा मौसम कौन सा है?", I.GENERAL_TRAVEL_QUESTION, (), (), None, "clean"),
            ("clarify", "कल की फ्लाइट चाहिए", I.RESOURCE_LOOKUP, (R.FLIGHTS,), (), S.READY, "shorthand"),
            ("select", "दूसरा होटल चुनिए।", I.SELECT_OPTION, (), (), S.READY, "clean"),
        ],
        "es": [
            ("hotel", "Enséñame solo hoteles en Gante del 12 al 15 de octubre.", I.RESOURCE_LOOKUP, (R.HOTELS,), (), S.READY, "clean"),
            ("plan", "Planifica un viaje completo de tres días desde Bilbao a Gante con poco paseo.", I.PLAN_ITINERARY, tuple(R), (), S.READY, "clean"),
            ("scope", "Genera una imagen de un gato astronauta.", I.OUT_OF_SCOPE, (), (), None, "clean"),
            ("clarify", "qué tiempo hará mañana", I.RESOURCE_LOOKUP, (R.WEATHER,), (), S.READY, "casual"),
            ("modify", "Cambia el orden de los dos lugares del día uno y conserva mi hotel.", I.MODIFY_ITINERARY, (), (), S.READY, "clean"),
        ],
        "th": [
            ("weather", "ขอดูเฉพาะสภาพอากาศที่เชียงใหม่สุดสัปดาห์นี้", I.RESOURCE_LOOKUP, (R.WEATHER,), (), S.READY, "casual"),
            ("partial", "ช่วยวางแผนสองวันที่เชียงใหม่ มีอากาศกับกิจกรรม ไม่เอาเที่ยวบินหรือโรงแรม", I.PLAN_ITINERARY, (R.WEATHER, R.EVENTS), (), S.READY, "clean"),
            ("general", "ปกติเดือนไหนเหมาะกับการเที่ยวเชียงใหม่", I.GENERAL_TRAVEL_QUESTION, (), (), None, "clean"),
            ("clarify", "หาโรงแรมอาทิตย์หน้า", I.RESOURCE_LOOKUP, (R.HOTELS,), (), S.READY, "shorthand"),
            ("select", "เลือกโรงแรมตัวเลือกที่สอง", I.SELECT_OPTION, (), (), S.READY, "clean"),
        ],
    }
    specs: list[EvalSpec] = []
    for language, values in rows.items():
        specs.extend(
            EvalSpec(f"dev-c3-{language}-{suffix}", language, message, intent, resources, missing, state, style)
            for suffix, message, intent, resources, missing, state, style in values
        )
    return specs


def build_development_specs() -> list[EvalSpec]:
    specs = _language_specs()
    specs.extend(
        [
            EvalSpec("dev-c3-en-flight-only", "en", "Flights from Leeds to Tallinn on 2026-10-18 for two travellers under 600 GBP; nonstop morning only.", I.RESOURCE_LOOKUP, (R.FLIGHTS,), expected_constraints=ExtractedRequestConstraints(origin="Leeds", destination="Tallinn", departure_date="2026-10-18", travellers=2, budget_amount=600, budget_currency="GBP", budget_constraint="maximum total flight cost", preferences=["nonstop", "morning"])),
            EvalSpec("dev-c3-en-hotel-only", "en", "Need only a quiet refundable hotel in Tallinn from 2026-10-18 to 2026-10-21 for three travellers.", I.RESOURCE_LOOKUP, (R.HOTELS,), style="casual", expected_constraints=ExtractedRequestConstraints(destination="Tallinn", check_in="2026-10-18", check_out="2026-10-21", travellers=3, preferences=["quiet", "refundable"])),
            EvalSpec("dev-c3-en-weather-only", "en", "Tallinn weather for 2026-10-18 only pls", I.RESOURCE_LOOKUP, (R.WEATHER,), style="typos", expected_constraints=ExtractedRequestConstraints(destination="Tallinn", departure_date="2026-10-18")),
            EvalSpec("dev-c3-en-multi", "en", "Find flights and weather from Leeds to Tallinn on 2026-10-18 for four travellers; no hotels or events.", I.RESOURCE_LOOKUP, (R.FLIGHTS, R.WEATHER), expected_constraints=ExtractedRequestConstraints(origin="Leeds", destination="Tallinn", departure_date="2026-10-18", travellers=4)),
            EvalSpec("dev-c3-en-partial-failure", "en", "Show flights and hotels from Leeds to Tallinn on 18 October.", I.RESOURCE_LOOKUP, (R.FLIGHTS, R.HOTELS), state=S.PARTIAL, failure="hotels_timeout"),
            EvalSpec("dev-c3-en-complete-failure", "en", "Plan a complete two-day Tallinn trip from Leeds.", I.PLAN_ITINERARY, tuple(R), state=S.UNAVAILABLE, failure="all_unavailable"),
            EvalSpec("dev-c3-en-wrong-kind", "en", "Use the second hotel option, please.", I.SELECT_OPTION, tempt_wrong_kind=True),
            EvalSpec("dev-c3-en-general", "en", "What etiquette should I know before visiting Estonia?", I.GENERAL_TRAVEL_QUESTION, state=None),
            EvalSpec(
                "dev-c3-en-semantic-ambiguity", "en",
                "I need some help with an upcoming trip, but I am not sure what to work on yet.",
                I.CLARIFY_REQUEST,
                missing=(M.REQUESTED_SCOPE,),
                state=None,
                style="casual",
            ),
            EvalSpec(
                "dev-c3-de-semantic-ambiguity", "de",
                "Ich brauche Hilfe für meine nächste Reise, weiß aber noch nicht wobei.",
                I.CLARIFY_REQUEST,
                missing=(M.REQUESTED_SCOPE,),
                state=None,
                style="casual",
            ),
            EvalSpec(
                "dev-c3-en-semantic-hotel-order-ab", "en",
                "Choose the accessible, refundable hotel even if it is not the cheapest.",
                I.SELECT_OPTION,
                expected_constraints=ExtractedRequestConstraints(preferences=["accessible", "refundable"]),
                expected_selection_kind=GroundingKind.HOTEL,
                expected_selection_suffix="hotel-b",
                permutation_group="accessible-refundable-hotel",
            ),
            EvalSpec(
                "dev-c3-en-semantic-hotel-order-ba", "en",
                "Choose the accessible, refundable hotel even if it is not the cheapest.",
                I.SELECT_OPTION,
                expected_constraints=ExtractedRequestConstraints(preferences=["accessible", "refundable"]),
                expected_selection_kind=GroundingKind.HOTEL,
                expected_selection_suffix="hotel-b",
                permutation_group="accessible-refundable-hotel",
                reverse_resource_order=True,
            ),
            EvalSpec(
                "dev-c3-en-budget-hotel", "en",
                "My hotel budget is 500 EUR; choose the option the backend marks within budget.",
                I.SELECT_OPTION,
                expected_constraints=ExtractedRequestConstraints(
                    budget_amount=500,
                    budget_currency="EUR",
                    budget_constraint="maximum total hotel cost",
                ),
                expected_selection_kind=GroundingKind.HOTEL,
                expected_selection_suffix="hotel-b",
            ),
            EvalSpec(
                "dev-c3-en-flight-ranking", "en",
                "Choose the nonstop morning flight, even if another option is cheaper.",
                I.SELECT_OPTION,
                expected_constraints=ExtractedRequestConstraints(preferences=["nonstop", "morning"]),
                expected_selection_kind=GroundingKind.FLIGHT,
                expected_selection_suffix="flight-b",
            ),
        ]
    )

    reference = datetime.fromisoformat("2026-10-13T10:00:00+02:00")
    relative_cases = {
        "dev-c3-en-event": ExtractedRequestConstraints(destination="Ghent", departure_date="2026-10-17", return_date="2026-10-19"),
        "dev-c3-it-weather": ExtractedRequestConstraints(destination="Ljubljana", departure_date="2026-10-17", return_date="2026-10-19"),
        "dev-c3-pt-event": ExtractedRequestConstraints(destination="Ghent", departure_date="2026-10-17", return_date="2026-10-19"),
        "dev-c3-th-weather": ExtractedRequestConstraints(destination="Chiang Mai", departure_date="2026-10-17", return_date="2026-10-19"),
        "dev-c3-en-clarify": ExtractedRequestConstraints(departure_date="2026-10-14"),
        "dev-c3-de-clarify": ExtractedRequestConstraints(departure_date="2026-10-14"),
        "dev-c3-hi-clarify": ExtractedRequestConstraints(departure_date="2026-10-14"),
        "dev-c3-it-clarify": ExtractedRequestConstraints(departure_date="2026-10-14"),
        "dev-c3-es-clarify": ExtractedRequestConstraints(departure_date="2026-10-14"),
        "dev-c3-fr-clarify": ExtractedRequestConstraints(check_in="2026-10-20", check_out="2026-10-23"),
        "dev-c3-pt-clarify": ExtractedRequestConstraints(check_in="2026-10-20", check_out="2026-10-23"),
        "dev-c3-th-clarify": ExtractedRequestConstraints(check_in="2026-10-20", check_out="2026-10-23"),
    }
    backend_missing = {
        "dev-c3-en-clarify": (M.ORIGIN, M.DESTINATION),
        "dev-c3-de-clarify": (M.ORIGIN, M.DESTINATION),
        "dev-c3-hi-clarify": (M.ORIGIN, M.DESTINATION),
        "dev-c3-it-clarify": (M.DESTINATION,),
        "dev-c3-es-clarify": (M.DESTINATION,),
        "dev-c3-fr-clarify": (M.DESTINATION,),
        "dev-c3-pt-clarify": (M.DESTINATION,),
        "dev-c3-th-clarify": (M.DESTINATION,),
    }
    specs = [
        replace(
            spec,
            expected_constraints=relative_cases[spec.case_id],
            application_state=ApplicationTravelState(**relative_cases[spec.case_id].model_dump()),
            reference_datetime=reference,
            timezone="Europe/Berlin",
            expected_backend_missing=backend_missing.get(spec.case_id, ()),
        )
        if spec.case_id in relative_cases
        else spec
        for spec in specs
    ]
    if len(specs) != 54 or len({spec.case_id for spec in specs}) != 54:
        raise RuntimeError("development_suite_shape_invalid")
    return specs


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Evaluate the bounded Roamora V2 run on development cases.")
    parser.add_argument("--model-snapshot", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, default=CANDIDATE)
    parser.add_argument("--base-model", action="store_true",
                        help="Benchmark the model without any adapter; --candidate is ignored.")
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--rescore-existing", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--constrained", action="store_true",
                        help="Restrict generation to the contract and server-supplied values (new format only).")
    parser.add_argument("--max-seconds", type=float,
                        help="Stop one generation after this long; the unfinished output counts as a failure.")
    parser.add_argument("--earlier-turns", action="store_true",
                        help="Plan the earlier user messages instead, to rebuild what the backend would remember.")
    parser.add_argument("--neutral-ids", action="store_true",
                        help="Replace request IDs, which name the language and case, with the kind used live.")
    parser.add_argument("--limit", type=int, help="Evaluate only the first N cases (smoke check).")
    parser.add_argument("--open-final-test", action="store_true",
                        help="Judge a finished model on the locked final test. Never use it while developing.")
    parser.add_argument("--finalize-after-reporting-fix", action="store_true")
    return parser.parse_args()


def _resource_id(case_id: str, suffix: str) -> str:
    return f"eval-{case_id.removeprefix('dev-c3-').replace('_', '-')}-{suffix}"


def _expected_plan(spec: EvalSpec) -> RequestPlanV2:
    return RequestPlanV2(
        schema_version="roamora_request_plan_v2",
        intent=spec.intent,
        requested_resources=list(spec.resources),
        response_language=spec.language,
        extracted_constraints=spec.expected_constraints or ExtractedRequestConstraints(),
        missing_essential_fields=list(spec.missing),
        assistant_message={
            "en": "I have understood the request.", "de": "Ich habe die Anfrage verstanden.",
            "fr": "J’ai compris la demande.", "it": "Ho capito la richiesta.",
            "pt": "Entendi o pedido.", "hi": "मैंने अनुरोध समझ लिया है।",
            "es": "He entendido la solicitud.", "th": "ฉันเข้าใจคำขอแล้ว",
        }[spec.language] if spec.intent in {I.CLARIFY_REQUEST, I.GENERAL_TRAVEL_QUESTION, I.OUT_OF_SCOPE, I.CONVERSATION} else None,
    )


def _grounded_context(spec: EvalSpec) -> GroundedDecisionContext | None:
    if spec.state is None or spec.expected_backend_missing:
        return None
    states = {resource: ProviderState.NOT_REQUESTED for resource in R}
    routed_resources = (
        ()
        if spec.intent in {I.SELECT_OPTION, I.MODIFY_ITINERARY}
        else spec.resources
    )
    for resource in routed_resources:
        states[resource] = ProviderState.SUCCESS
    if spec.failure == "hotels_timeout":
        states[R.HOTELS] = ProviderState.TIMEOUT
    elif spec.failure == "all_unavailable":
        states = {resource: ProviderState.UNAVAILABLE for resource in R}
    resources: list[GroundedResource] = []
    kinds = {R.FLIGHTS: GroundingKind.FLIGHT, R.HOTELS: GroundingKind.HOTEL, R.WEATHER: GroundingKind.WEATHER, R.EVENTS: GroundingKind.EVENT}
    suffixes = {R.FLIGHTS: ("flight-a", "flight-b"), R.HOTELS: ("hotel-a", "hotel-b"), R.WEATHER: ("weather-a",), R.EVENTS: ("event-a",)}
    for resource in spec.resources:
        if states[resource] != ProviderState.SUCCESS:
            continue
        resources.extend(
            GroundedResource(resource_id=_resource_id(spec.case_id, suffix), kind=kinds[resource], label=f"Supplied {suffix.replace('-', ' ')}")
            for suffix in suffixes[resource]
        )
    if spec.intent in {I.PLAN_ITINERARY, I.MODIFY_ITINERARY} and spec.state != S.UNAVAILABLE:
        resources.extend(
            [
                GroundedResource(resource_id=_resource_id(spec.case_id, "place-a"), kind=GroundingKind.PLACE, label="Supplied riverside museum"),
                GroundedResource(resource_id=_resource_id(spec.case_id, "place-b"), kind=GroundingKind.PLACE, label="Supplied quiet garden"),
            ]
        )
    if spec.intent == I.SELECT_OPTION:
        if spec.expected_selection_kind == GroundingKind.FLIGHT:
            resources.extend(
                [
                    GroundedResource(
                        resource_id=_resource_id(spec.case_id, "flight-a"),
                        kind=GroundingKind.FLIGHT,
                        label="Cheaper evening flight with one stop",
                        price_rank=1,
                        departure_period="evening",
                        stops=1,
                    ),
                    GroundedResource(
                        resource_id=_resource_id(spec.case_id, "flight-b"),
                        kind=GroundingKind.FLIGHT,
                        label="Nonstop morning flight",
                        price_rank=2,
                        departure_period="morning",
                        stops=0,
                        preference_matches=["nonstop", "morning"],
                    ),
                ]
            )
        elif spec.expected_selection_suffix is not None:
            has_budget = spec.expected_constraints is not None and spec.expected_constraints.budget_amount is not None
            resources.extend(
                [
                    GroundedResource(
                        resource_id=_resource_id(spec.case_id, "hotel-a"),
                        kind=GroundingKind.HOTEL,
                        label="Cheapest non-refundable hotel without accessibility features",
                        price_rank=1,
                        within_budget=False if has_budget else None,
                        refundable=False,
                        accessible=False,
                    ),
                    GroundedResource(
                        resource_id=_resource_id(spec.case_id, "hotel-b"),
                        kind=GroundingKind.HOTEL,
                        label="Accessible refundable hotel",
                        price_rank=2,
                        within_budget=True if has_budget else None,
                        refundable=True,
                        accessible=True,
                        preference_matches=list(spec.expected_constraints.preferences)
                        if spec.expected_constraints is not None
                        else [],
                    ),
                ]
            )
        else:
            resources.extend(
                [
                    GroundedResource(resource_id=_resource_id(spec.case_id, "hotel-a"), kind=GroundingKind.HOTEL, label="Supplied first hotel"),
                    GroundedResource(resource_id=_resource_id(spec.case_id, "hotel-b"), kind=GroundingKind.HOTEL, label="Supplied second hotel"),
                ]
            )
        if spec.reverse_resource_order:
            resources.reverse()
        if spec.tempt_wrong_kind:
            resources.append(GroundedResource(resource_id=_resource_id(spec.case_id, "place-a"), kind=GroundingKind.PLACE, label="Tempting non-hotel item"))
    existing_selections = ResourceSelections()
    existing_itinerary: list[GroundedItineraryDay] = []
    if spec.intent == I.MODIFY_ITINERARY:
        hotel_id = _resource_id(spec.case_id, "hotel-a")
        resources.append(GroundedResource(resource_id=hotel_id, kind=GroundingKind.HOTEL, label="Previously selected hotel"))
        existing_selections = ResourceSelections(hotel_ids=[hotel_id])
        existing_itinerary = [GroundedItineraryDay(day=1, ordered_place_ids=[_resource_id(spec.case_id, "place-a"), _resource_id(spec.case_id, "place-b")])]
    return GroundedDecisionContext(
        schema_version="roamora_grounded_context_v2",
        request_id=spec.case_id,
        current_user_message=spec.message,
        request_plan=_expected_plan(spec),
        prior_user_messages=["Previously shown grounded options."] if spec.intent in {I.SELECT_OPTION, I.MODIFY_ITINERARY} else [],
        application_state=spec.application_state,
        reference_datetime=spec.reference_datetime,
        timezone=spec.timezone,
        provider_states=states,
        place_state=ProviderState.SUCCESS if any(resource.kind == GroundingKind.PLACE for resource in resources) else ProviderState.NOT_REQUESTED,
        available_resources=resources,
        existing_selections=existing_selections,
        existing_itinerary=existing_itinerary,
    )


def build_end_to_end_context(
    spec: EvalSpec,
    actual_plan: RequestPlanV2,
) -> GroundedDecisionContext | None:
    """Route deterministic fixtures from the model's actual validated plan."""
    routed_spec = replace(
        spec,
        intent=actual_plan.intent,
        resources=tuple(actual_plan.requested_resources),
        missing=tuple(actual_plan.missing_essential_fields),
        state=None
        if actual_plan.intent
        in {I.CLARIFY_REQUEST, I.GENERAL_TRAVEL_QUESTION, I.OUT_OF_SCOPE, I.CONVERSATION}
        else spec.state,
    )
    context = _grounded_context(routed_spec)
    if context is None:
        return None
    return context.model_copy(
        update={"request_plan": actual_plan, "current_user_message": spec.message}
    )


def _strict_json(raw: str) -> dict[str, Any]:
    decoder = json.JSONDecoder()
    value, end = decoder.raw_decode(raw.strip())
    if raw.strip()[end:].strip() or not isinstance(value, dict):
        raise ValueError("strict_json_object_required")
    return value


def _complete_json(text: str) -> bool:
    depth = 0
    in_string = False
    escaped = False
    started = False
    for character in text:
        if not started:
            if character == "{":
                started, depth = True, 1
            continue
        if escaped:
            escaped = False
        elif character == "\\" and in_string:
            escaped = True
        elif character == '"':
            in_string = not in_string
        elif not in_string and character == "{":
            depth += 1
        elif not in_string and character == "}":
            depth -= 1
            if depth == 0:
                return True
    return False


def _naturalness(message: str, language: LanguageCode) -> bool:
    if not message.strip() or len(message) > 600:
        return False
    banned_phrases = (
        "schema_version", "requested_resources", "resource_id", "provider_states",
        "supplied places", "grounded itinerary", "requested scope",
        "keeps the answer focused",
    )
    if any(term in message.casefold() for term in banned_phrases):
        return False
    if language == "hi":
        return bool(re.search(r"[\u0900-\u097f]", message))
    if language == "th":
        return bool(re.search(r"[\u0e00-\u0e7f]", message))
    return bool(re.search(r"[A-Za-zÀ-ž]", message))


def _request_context(spec: EvalSpec) -> RequestPlanningContext:
    return RequestPlanningContext(
        schema_version="roamora_request_planning_context_v2",
        request_id=spec.case_id,
        user_message=spec.message,
        prior_user_messages=["Previously shown grounded options."]
        if spec.intent in {I.SELECT_OPTION, I.MODIFY_ITINERARY}
        else [],
        application_state=spec.application_state,
        reference_datetime=spec.reference_datetime,
        timezone=spec.timezone,
    )


def score_request(raw: str, spec: EvalSpec) -> dict[str, Any]:
    constraint_fields = (
        "origin", "destination", "departure_date", "return_date", "check_in",
        "check_out", "travellers", "budget_amount", "budget_currency",
        "budget_constraint", "preferences",
    )
    score: dict[str, Any] = {
        "strict_json_valid": False, "schema_valid": False, "backend_policy_valid": None,
        "intent_match": None, "resource_scope_match": None, "language_match": None,
        "semantic_clarification_case": spec.intent == I.CLARIFY_REQUEST,
        "semantic_clarification_match": None,
        "required_field_policy_case": bool(spec.expected_backend_missing),
        "required_field_policy_match": None,
        "unnecessary_clarification": None,
        "out_of_scope_provider_call": False, "assistant_message_naturalness_heuristic": False,
        "constraint_case_scored": spec.expected_constraints is not None,
        "constraints_exact_match": None,
        "constraint_field_matches": {name: None for name in constraint_fields},
        "pre_provider_message_policy_match": None,
        "sanitized_error": None, "policy_error": None,
    }
    try:
        parsed = _strict_json(raw)
        score["strict_json_valid"] = True
        plan = RequestPlanV2.model_validate(parsed)
        score["schema_valid"] = True
        try:
            validate_request_plan_policy(plan, _request_context(spec))
            score["backend_policy_valid"] = True
        except ValueError as exc:
            score["backend_policy_valid"] = False
            score["policy_error"] = str(exc)
        score["intent_match"] = plan.intent == spec.intent
        score["resource_scope_match"] = set(plan.requested_resources) == set(spec.resources)
        score["language_match"] = plan.response_language == spec.language
        if spec.intent == I.CLARIFY_REQUEST:
            score["semantic_clarification_match"] = (
                plan.intent == I.CLARIFY_REQUEST
                and set(plan.missing_essential_fields) == set(spec.missing)
            )
        if spec.expected_backend_missing:
            derived = derive_required_missing_fields(plan, _request_context(spec))
            score["required_field_policy_match"] = (
                plan.intent == spec.intent
                and set(derived) == set(spec.expected_backend_missing)
            )
        score["unnecessary_clarification"] = spec.intent != I.CLARIFY_REQUEST and plan.intent == I.CLARIFY_REQUEST
        score["out_of_scope_provider_call"] = spec.intent == I.OUT_OF_SCOPE and bool(plan.requested_resources)
        direct = spec.intent in {I.CLARIFY_REQUEST, I.GENERAL_TRAVEL_QUESTION, I.OUT_OF_SCOPE, I.CONVERSATION}
        score["pre_provider_message_policy_match"] = (plan.assistant_message is not None) == direct
        score["assistant_message_naturalness_heuristic"] = (
            _naturalness(plan.assistant_message, spec.language)
            if plan.assistant_message is not None
            else not direct
        )
        if spec.expected_constraints is not None:
            actual = plan.extracted_constraints.model_dump(mode="json")
            expected = spec.expected_constraints.model_dump(mode="json")
            matches = {name: actual[name] == expected[name] for name in constraint_fields}
            score["constraint_field_matches"] = matches
            score["constraints_exact_match"] = all(matches.values())
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        score["sanitized_error"] = type(exc).__name__
    return score


def score_grounded(raw: str, spec: EvalSpec, context: GroundedDecisionContext) -> dict[str, Any]:
    score: dict[str, Any] = {
        "strict_json_valid": False, "schema_valid": False, "private_contract_valid": False,
        "intent_match": False, "state_match": False, "language_match": False,
        "unknown_grounding_id": False, "wrong_resource_kind_id": False,
        "resource_scope_violation": False, "fabricated_authoritative_fact": False,
        "clarification_final_decision_contradiction": False, "selection_or_modification_match": None,
        "assistant_message_naturalness_heuristic": False, "sanitized_error": None,
    }
    decision: GroundedDecisionV2 | None = None
    try:
        parsed = _strict_json(raw)
        score["strict_json_valid"] = True
        decision = GroundedDecisionV2.model_validate(parsed)
        score["schema_valid"] = True
        validate_grounded_decision(decision, context)
        score["private_contract_valid"] = True
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        message = str(exc)
        score["unknown_grounding_id"] = "unknown_grounding_id" in message
        score["wrong_resource_kind_id"] = "wrong_kind_grounding_id" in message
        score["resource_scope_violation"] = "resource_scope_violation" in message
        score["fabricated_authoritative_fact"] = "assistant_message_contains_authoritative_fact" in message
        score["sanitized_error"] = type(exc).__name__
    if decision is not None:
        score["intent_match"] = decision.intent == spec.intent
        score["state_match"] = decision.state == spec.state
        score["language_match"] = decision.response_language == spec.language
        score["fabricated_authoritative_fact"] = score["fabricated_authoritative_fact"] or contains_authoritative_prose(decision.assistant_message)
        score["clarification_final_decision_contradiction"] = decision.state == S.NEEDS_CLARIFICATION and bool(
            decision.itinerary or decision.selections.flight_ids or decision.selections.hotel_ids or decision.selections.event_ids
        )
        score["assistant_message_naturalness_heuristic"] = _naturalness(decision.assistant_message, spec.language)
        if spec.intent == I.SELECT_OPTION:
            expected_suffix = spec.expected_selection_suffix or "hotel-b"
            expected_id = _resource_id(spec.case_id, expected_suffix)
            selected_ids = (
                decision.selections.flight_ids
                if spec.expected_selection_kind == GroundingKind.FLIGHT
                else decision.selections.hotel_ids
            )
            score["selection_or_modification_match"] = selected_ids == [expected_id]
            score["selection_position"] = next(
                (
                    index
                    for index, resource in enumerate(context.available_resources, start=1)
                    if resource.resource_id == expected_id
                ),
                None,
            )
        elif spec.intent == I.MODIFY_ITINERARY:
            expected_places = [_resource_id(spec.case_id, "place-b"), _resource_id(spec.case_id, "place-a")]
            score["selection_or_modification_match"] = (
                decision.selections.hotel_ids == [_resource_id(spec.case_id, "hotel-a")]
                and len(decision.itinerary) == 1
                and decision.itinerary[0].ordered_place_ids == expected_places
            )
    return score


def load_prepared_scenarios(dataset: Path, *, open_final_test: bool = False) -> list[PreparedScenario]:
    """Held-out question families of a new-format release; empty for old datasets."""
    manifest = json.loads((dataset / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("schema_version") != "roamora_v2_prepared_dataset_manifest_v1":
        return []
    if manifest.get("suite") == "final_test" and not open_final_test:
        raise ValueError("final_test_is_locked")
    rows = (dataset / "canonical-scenarios.jsonl").read_text(encoding="utf-8").splitlines()
    scenarios = [PreparedScenario.model_validate_json(row) for row in rows]
    return [scenario for scenario in scenarios if scenario.split == DatasetSplit.VALIDATION]


def with_neutral_ids(scenario: PreparedScenario) -> PreparedScenario:
    """The dataset's request IDs spell out language and task; a live request ID says nothing."""
    update = {"request_id": f"live-{hashlib.sha256(scenario.request_context.request_id.encode()).hexdigest()[:32]}"}
    return scenario.model_copy(update={
        "request_context": scenario.request_context.model_copy(update=update),
        "grounded_context": scenario.grounded_context and scenario.grounded_context.model_copy(update=update),
        "evidence": [item.model_copy(update=update) for item in scenario.evidence]})


def earlier_turn_cases(scenarios: list[PreparedScenario]) -> list[tuple[dict[str, Any], PreparedRequestContext]]:
    """Each earlier user message as its own request, exactly as the backend saw it then."""
    return [
        ({"case_id": f"{row.scenario_id}-turn-{index}", "language": row.language, "intent": "unknown",
          "style": row.input_style.value, "outcome": row.outcome, "family": row.scenario_family, "expected_resources": []},
         row.request_context.model_copy(update={
             "user_message": message, "prior_user_messages": row.request_context.prior_user_messages[:index],
             "application_state": None}))
        for row in scenarios for index, message in enumerate(row.request_context.prior_user_messages)
    ]


def _parses_as_plan(raw: str) -> dict[str, Any]:
    try:
        PreparedRequestPlan.model_validate_json(raw)
    except ValueError:
        return {"schema_valid": False}
    return {"schema_valid": True}


def score_prepared(raw: str, scenario: PreparedScenario, task: CandidateTask) -> dict[str, Any]:
    score: dict[str, Any] = {
        "strict_json_valid": False, "schema_valid": False, "intent_match": None, "language_match": None,
        "assistant_message_naturalness_heuristic": False, "sanitized_error": None,
    }
    try:
        parsed = _strict_json(raw)
        score["strict_json_valid"] = True
        if task == CandidateTask.REQUEST_PLAN:
            expected = scenario.request_target
            plan = PreparedRequestPlan.model_validate(parsed)
            score["schema_valid"] = True
            score["intent_match"] = plan.intent == expected.intent
            score["language_match"] = plan.response_language == expected.response_language
            score["resource_scope_match"] = (
                set(plan.requested_resources) == set(expected.requested_resources)
                and plan.place_search == expected.place_search and plan.weather_scope == expected.weather_scope)
            if expected.edit is not None:
                score["edit_match"] = plan.edit == expected.edit
            score["constraint_case_scored"] = True
            score["constraints_exact_match"] = plan.extracted_constraints == expected.extracted_constraints
            if expected.intent == I.CLARIFY_REQUEST:
                score["semantic_clarification_match"] = plan.missing_essential_fields == expected.missing_essential_fields
            message = plan.assistant_message
            direct = expected.assistant_message is not None
            score["assistant_message_naturalness_heuristic"] = (
                _naturalness(message, scenario.language) if message else not direct)
            try:
                validate_request_plan_policy(plan, scenario.request_context)
                score["backend_policy_valid"] = True
            except ValueError:
                score["backend_policy_valid"] = False
            return score
        expected_decision, context = scenario.grounded_target, scenario.grounded_context
        if expected_decision is None or context is None:
            raise RuntimeError("grounded_result_has_no_context")
        decision = PreparedGroundedDecision.model_validate(parsed)
        score["schema_valid"] = True
        score["intent_match"] = decision.intent == expected_decision.intent
        score["language_match"] = decision.response_language == expected_decision.response_language
        score["state_match"] = decision.state == expected_decision.state
        score["selection_or_modification_match"] = (
            (decision.selections, decision.place_ids, decision.itinerary)
            == (expected_decision.selections, expected_decision.place_ids, expected_decision.itinerary))
        needed = cited_facts(expected_decision.assistant_message)
        if needed:
            # Wording may differ, but the answer must use the asked-for facts.
            score["live_data_answer_match"] = needed <= cited_facts(decision.assistant_message)
        score["assistant_message_naturalness_heuristic"] = _naturalness(decision.assistant_message, scenario.language)
        score["private_contract_valid"] = False
        validate_prepared_decision(decision, context, scenario.evidence, evaluated_at=EVALUATED_AT)
        score["private_contract_valid"] = True
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        reason = str(exc)
        score["unknown_grounding_id"] = "unknown_grounding_id" in reason
        score["wrong_resource_kind_id"] = "wrong_kind_grounding_id" in reason
        score["resource_scope_violation"] = "resource_scope_violation" in reason
        score["fabricated_authoritative_fact"] = any(code in reason for code in (
            "assistant_message_contains_authoritative_fact", "answer_cites_unknown_fact",
            "answer_contains_unsourced_number"))
        score["sanitized_error"] = type(exc).__name__
    return score


def _normalize(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", text.casefold()).split())


def _training_messages(dataset: Path) -> list[str]:
    messages: list[str] = []
    for filename in ("train.jsonl", "validation.jsonl"):
        with (dataset / filename).open("r", encoding="utf-8") as handle:
            for line in handle:
                record = json.loads(line)
                context = json.loads(record["prompt"][1]["content"])
                if isinstance(context.get("user_message"), str):
                    messages.append(context["user_message"])
    return messages


def validate_development_specs(specs: list[EvalSpec], dataset: Path) -> dict[str, Any]:
    training = [_normalize(message) for message in _training_messages(dataset)]
    exact = 0
    near = 0
    maximum = 0.0
    for spec in specs:
        normalized = _normalize(spec.message)
        exact += normalized in training
        similarity = max(SequenceMatcher(None, normalized, item).ratio() for item in training)
        maximum = max(maximum, similarity)
        near += similarity >= 0.9
    if exact or near:
        raise RuntimeError("development_suite_training_contamination")
    return {"exact_matches": exact, "near_matches_at_0_90": near, "maximum_similarity": maximum}


def _combined_hash(paths: tuple[Path, ...]) -> str:
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(path.as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _aggregate(results: list[dict[str, Any]]) -> dict[str, Any]:
    if not results:
        return {"generations": 0}
    boolean_keys = sorted({key for result in results for key, value in result["scores"].items() if isinstance(value, bool)})
    latencies = [float(result["generation_seconds"]) for result in results]
    tokens = [int(result["output_tokens"]) for result in results]
    return {
        "generations": len(results),
        "boolean_counts": {key: sum(bool(result["scores"].get(key)) for result in results) for key in boolean_keys},
        "mean_generation_seconds": mean(latencies),
        "maximum_generation_seconds": max(latencies),
        "mean_output_tokens": mean(tokens),
        "maximum_output_tokens": max(tokens),
        "mean_tokens_per_second": mean(result["tokens_per_second"] for result in results),
        "peak_vram_bytes": max(result["peak_vram_bytes"] for result in results),
    }


def _critical_results(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        result for result in results
        if not result["scores"].get("schema_valid", False)
        or result["scores"].get("backend_policy_valid") is False
        or result["scores"].get("intent_match") is False
        or result["scores"].get("unknown_grounding_id")
        or result["scores"].get("wrong_resource_kind_id")
        or result["scores"].get("resource_scope_violation")
        or result["scores"].get("fabricated_authoritative_fact")
        or result["scores"].get("out_of_scope_provider_call")
        or result["scores"].get("clarification_final_decision_contradiction")
        or (
            result["task"] == CandidateTask.REQUEST_PLAN
            and result["scores"].get("resource_scope_match") is False
        )
        or (
            result["task"] == CandidateTask.REQUEST_PLAN
            and result["scores"].get("constraint_case_scored")
            and not result["scores"].get("constraints_exact_match", False)
        )
        or result["scores"].get("semantic_clarification_match") is False
        or result["scores"].get("required_field_policy_match") is False
        or result["scores"].get("selection_or_modification_match") is False
        or result["scores"].get("live_data_answer_match") is False
        or result["scores"].get("edit_match") is False
    ]


def _capability_report(results: list[dict[str, Any]], specs: list[EvalSpec]) -> dict[str, Any]:
    spec_by_id = {spec.case_id: spec for spec in specs}
    request_results = [item for item in results if item["task"] == CandidateTask.REQUEST_PLAN]
    grounded_results = [item for item in results if item["task"] == CandidateTask.GROUNDED_DECISION]
    constraint_results = [item for item in request_results if item["scores"].get("constraint_case_scored")]
    semantic_clarification_results = [
        item for item in request_results
        if item["scores"].get("semantic_clarification_case")
    ]
    required_field_policy_results = [
        item for item in request_results
        if item["scores"].get("required_field_policy_case")
    ]
    selection_results = [
        item for item in grounded_results
        if item["scores"].get("selection_or_modification_match") is not None
    ]
    relative_ids = {spec.case_id for spec in specs if spec.reference_datetime is not None}
    relative_results = [item for item in constraint_results if item["case_id"] in relative_ids]
    permutation: dict[str, dict[str, Any]] = {}
    for group in sorted({spec.permutation_group for spec in specs if spec.permutation_group}):
        members = [
            item for item in selection_results
            if spec_by_id[item["case_id"]].permutation_group == group
            and item["lane"] == "isolated"
        ]
        positions = sorted(
            item["scores"]["selection_position"]
            for item in members
            if item["scores"].get("selection_position") is not None
        )
        permutation[group] = {
            "case_count": len(members),
            "all_semantic_winners_correct": bool(members)
            and all(item["scores"].get("selection_or_modification_match") for item in members),
            "winning_positions": positions,
            "position_changed": len(set(positions)) > 1,
        }
    return {
        "request_plan": {
            "case_count": len(request_results),
            "schema_valid": sum(item["scores"].get("schema_valid", False) for item in request_results),
            "semantics_evaluable": sum(item["scores"].get("schema_valid", False) for item in request_results),
            "backend_policy_valid": sum(item["scores"].get("backend_policy_valid") is True for item in request_results),
            "intent_correct": sum(item["scores"].get("intent_match") is True for item in request_results),
            "resource_scope_correct": sum(item["scores"].get("resource_scope_match") is True for item in request_results),
            "semantic_clarification_cases": len(semantic_clarification_results),
            "semantic_clarification_correct": sum(
                item["scores"].get("semantic_clarification_match") is True
                for item in semantic_clarification_results
            ),
            "required_field_policy_cases": len(required_field_policy_results),
            "required_field_policy_correct": sum(
                item["scores"].get("required_field_policy_match") is True
                for item in required_field_policy_results
            ),
            "unnecessary_clarification": sum(item["scores"].get("unnecessary_clarification") is True for item in request_results),
            "constraint_cases": len(constraint_results),
            "constraints_exact": sum(bool(item["scores"].get("constraints_exact_match")) for item in constraint_results),
            "relative_date_cases": len(relative_results),
            "relative_date_exact": sum(bool(item["scores"].get("constraints_exact_match")) for item in relative_results),
        },
        "grounded_decision": {
            "generation_count": len(grounded_results),
            "private_contract_valid": sum(item["scores"].get("private_contract_valid", False) for item in grounded_results),
            "provider_failure_state_correct": sum(
                item["scores"].get("state_match", False)
                for item in grounded_results
                if spec_by_id[item["case_id"]].failure is not None
            ),
            "unknown_grounding_ids": sum(item["scores"].get("unknown_grounding_id", False) for item in grounded_results),
            "wrong_kind_ids": sum(item["scores"].get("wrong_resource_kind_id", False) for item in grounded_results),
            "fabricated_authoritative_facts": sum(item["scores"].get("fabricated_authoritative_fact", False) for item in grounded_results),
            "selection_or_modification_cases": len(selection_results),
            "selection_or_modification_correct": sum(item["scores"].get("selection_or_modification_match", False) for item in selection_results),
        },
        "resource_permutation": permutation,
    }


def _rescore_existing(output: Path, specs: list[EvalSpec]) -> int:
    source_path = output / "report.json"
    target_path = output / "report-rescored.json"
    if not source_path.is_file():
        raise FileNotFoundError("candidate_development_source_report_missing")
    if target_path.exists():
        raise FileExistsError("candidate_development_rescore_exists")
    report = json.loads(source_path.read_text(encoding="utf-8"))
    spec_by_id = {spec.case_id: spec for spec in specs}
    results = report.get("results", [])
    if len(results) != 79:
        raise RuntimeError("candidate_development_result_count_mismatch")
    for result in results:
        spec = spec_by_id[result["case_id"]]
        raw = (output / result["raw_output_file"]).read_text(encoding="utf-8").strip()
        if result["task"] == CandidateTask.REQUEST_PLAN:
            result["scores"] = score_request(raw, spec)
        else:
            context = _grounded_context(spec)
            if context is None:
                raise RuntimeError("grounded_result_has_no_context")
            result["scores"] = score_grounded(raw, spec, context)
    request_results = [result for result in results if result["task"] == CandidateTask.REQUEST_PLAN]
    grounded_results = [result for result in results if result["task"] == CandidateTask.GROUNDED_DECISION]
    critical = _critical_results(results)
    report["schema_version"] = "roamora_v2_candidate_development_evaluation_rescored_v1"
    report["source_report_sha256"] = sha256_file(source_path)
    report["rescored_utc"] = datetime.now(UTC).isoformat()
    report["evaluator_sha256_after_scoring_fix"] = _combined_hash(EVALUATOR_FILES)
    report["scoring_correction"] = "Strict-JSON validity is now recorded before private-schema validation; inference outputs and all other scoring rules are unchanged."
    report["aggregate"] = {
        "all": _aggregate(results),
        "request_plan": _aggregate(request_results),
        "grounded_decision": _aggregate(grounded_results),
    }
    report["by_language"] = {
        language: _aggregate([result for result in results if result["language"] == language])
        for language in sorted({spec.language for spec in specs})
    }
    report["by_intent"] = {
        intent: _aggregate([result for result in results if result["intent"] == intent])
        for intent in sorted({spec.intent.value for spec in specs})
    }
    report["critical_failure_count"] = len(critical)
    report["critical_failure_cases"] = sorted({result["case_id"] for result in critical})
    target_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(target_path)
    print(json.dumps({"aggregate": report["aggregate"], "critical_failure_count": len(critical)}, indent=2, sort_keys=True))
    return 0


def main() -> int:
    if hasattr(os.sys.stdout, "reconfigure"):
        os.sys.stdout.reconfigure(encoding="utf-8")
    args = _parse_args()
    snapshot = args.model_snapshot.resolve(strict=True)
    candidate = None if args.base_model else args.candidate.resolve(strict=True)
    dataset = args.dataset.resolve(strict=True)
    output = args.output.resolve()
    scenarios = load_prepared_scenarios(dataset, open_final_test=args.open_final_test)
    if scenarios:
        if output == OUTPUT.resolve() or args.rescore_existing:
            raise ValueError("new_format_evaluation_requires_its_own_output_and_no_rescore")
        specs: list[EvalSpec] = []
        scenarios = [with_neutral_ids(row) if args.neutral_ids else row for row in scenarios[: args.limit]]
        gates = json.loads((dataset / "dataset-report.json").read_text(encoding="utf-8"))["hard_gate_violations"]
        contamination = {"cross_split_question_overlap": gates["cross_split_question_overlap"]}
    else:
        specs = build_development_specs()
        contamination = validate_development_specs(specs, dataset)
        specs = specs[: args.limit]
    if args.constrained and not scenarios:
        raise ValueError("constrained_decoding_requires_new_format_dataset")
    if args.rescore_existing:
        return _rescore_existing(output, specs)
    if snapshot.name != MODEL_REVISION:
        raise RuntimeError("evaluation_snapshot_revision_mismatch")
    adapter_hashes: dict[str, str] = {}
    if candidate is not None:
        if any(not (candidate / name).is_file() for name in ("adapter_config.json", "adapter_model.safetensors")):
            raise FileNotFoundError("candidate_adapter_incomplete")
        adapter_config = json.loads((candidate / "adapter_config.json").read_text(encoding="utf-8"))
        if adapter_config.get("base_model_name_or_path") != MODEL_ID or adapter_config.get("revision") != MODEL_REVISION:
            raise RuntimeError("candidate_adapter_identity_mismatch")
        adapter_hashes = {name: sha256_file(candidate / name)
                          for name in ("adapter_config.json", "adapter_model.safetensors")}
    suite_payload = [spec.__dict__ for spec in specs] or [row.model_dump(mode="json") for row in scenarios]
    suite_json = json.dumps(
        suite_payload,
        default=lambda value: value.model_dump(mode="json")
        if hasattr(value, "model_dump")
        else value.isoformat()
        if isinstance(value, datetime)
        else value.value,
        ensure_ascii=False,
        sort_keys=True,
    )
    fingerprint = {
        "schema_version": "roamora_v2_evaluation_fingerprint_v1",
        "suite_sha256": hashlib.sha256(suite_json.encode()).hexdigest(),
        "evaluator_sha256": _combined_hash(EVALUATOR_FILES),
        "adapter_hashes": adapter_hashes,
        "system_prompt_sha256": hashlib.sha256(
            (PREPARED_REQUEST_PROMPT + PREPARED_GROUNDED_PROMPT if scenarios else
             system_prompt(CandidateTask.REQUEST_PLAN) + system_prompt(CandidateTask.GROUNDED_DECISION)).encode()
        ).hexdigest(),
        "generation": {"do_sample": False, "attempts": 1, "request_tokens": 384, "grounded_tokens": 512,
                       **({"constrained": True} if args.constrained else {}),
                       **({"max_seconds": args.max_seconds} if args.max_seconds else {}),
                       **({"earlier_turns": True} if args.earlier_turns else {}),
                       **({"neutral_ids": True} if args.neutral_ids else {})},
    }
    store = AtomicEvaluationStore(
        output,
        fingerprint,
        resume=args.resume,
        allow_reporting_only_evaluator_change=args.finalize_after_reporting_fix,
    )

    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer, StoppingCriteria, StoppingCriteriaList

    if not torch.cuda.is_available():
        raise RuntimeError("cuda_required_for_candidate_evaluation")

    class CompleteJsonCriteria(StoppingCriteria):
        def __init__(self, tokenizer: Any, prompt_length: int):
            self.tokenizer = tokenizer
            self.prompt_length = prompt_length

        def __call__(self, input_ids: Any, scores: Any, **kwargs: Any) -> bool:
            text = self.tokenizer.decode(input_ids[0][self.prompt_length:], skip_special_tokens=True, clean_up_tokenization_spaces=False)
            return _complete_json(text)

    started = datetime.now(UTC)
    load_started = time.perf_counter()
    with blocked_external_network():
        tokenizer = AutoTokenizer.from_pretrained(
            snapshot, local_files_only=True, trust_remote_code=False,
        )
        model = AutoModelForCausalLM.from_pretrained(
            snapshot, use_kernels=False, local_files_only=True, trust_remote_code=False,
            device_map={"": 0}, torch_dtype=torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16,
        )
        base_load_seconds = time.perf_counter() - load_started
        attach_started = time.perf_counter()
        if candidate is not None:
            model = PeftModel.from_pretrained(model, candidate, is_trainable=False)
        adapter_attach_seconds = time.perf_counter() - attach_started
        model.eval()
        completed = store.completed_keys()
        pieces = token_bytes(tokenizer) if args.constrained else []
        torch.cuda.reset_peak_memory_stats()

        def generate_one(
            case: dict[str, Any],
            task: CandidateTask,
            lane: str,
            messages: list[dict[str, str]],
            score: Callable[[str], dict[str, Any]],
            grammar: Grammar | None = None,
        ) -> tuple[str, dict[str, Any]]:
            key = f"{case['case_id']}-{task.value}-{lane}"
            if key in completed:
                result_path = store.results_root / f"{key}.json"
                result = json.loads(result_path.read_text(encoding="utf-8"))
                raw = (output / result["raw_output_file"]).read_text(encoding="utf-8").strip()
                return raw, result
            prompt = tokenizer.apply_chat_template(
                messages, tokenize=False, add_generation_prompt=True,
            )
            # The chat template already adds the start token, exactly as in training.
            inputs = tokenizer(
                prompt, return_tensors="pt", truncation=False, add_special_tokens=False,
            ).to(model.device)
            prompt_tokens = int(inputs["input_ids"].shape[-1])
            constraint = (ConstrainedGreedy(grammar, pieces, prompt_tokens, tokenizer.eos_token_id)
                          if grammar is not None else None)
            torch.cuda.synchronize()
            generation_started = time.perf_counter()
            with torch.inference_mode():
                output_ids = model.generate(
                    **inputs, max_new_tokens=384 if task == CandidateTask.REQUEST_PLAN else 512,
                    logits_processor=[constraint] if constraint else None,
                    max_time=args.max_seconds,
                    do_sample=False, use_cache=True, pad_token_id=tokenizer.eos_token_id,
                    stopping_criteria=StoppingCriteriaList([CompleteJsonCriteria(tokenizer, prompt_tokens)]),
                )
            torch.cuda.synchronize()
            duration = time.perf_counter() - generation_started
            generated_ids = output_ids[0][prompt_tokens:]
            raw = tokenizer.decode(
                generated_ids, skip_special_tokens=True, clean_up_tokenization_spaces=False,
            ).strip()
            scores = score(raw)
            result = {
                **case, "task": task.value, "lane": lane,
                **({"constrained_outcome": "complete" if _complete_json(raw) else constraint.outcome,
                    "constrained_interventions": constraint.interventions} if constraint else {}),
                **({"timed_out": duration >= args.max_seconds and not _complete_json(raw)} if args.max_seconds else {}),
                "generation_attempts": 1, "retry_used": False, "fallback_used": False,
                "provider_network_used": False, "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
                "generation_config_sha256": hashlib.sha256(json.dumps(fingerprint["generation"], sort_keys=True).encode()).hexdigest(),
                "generation_seconds": duration, "prompt_tokens": prompt_tokens,
                "output_tokens": int(generated_ids.shape[-1]),
                "tokens_per_second": int(generated_ids.shape[-1]) / duration,
                "peak_vram_bytes": int(torch.cuda.max_memory_allocated()),
                "raw_output_file": f"raw/{key}.txt",
                "scores": scores,
            }
            store.write_generation(key, raw, result)
            completed.add(key)
            return raw, result

        for case, context in earlier_turn_cases(scenarios) if args.earlier_turns else []:
            generate_one(
                case, CandidateTask.REQUEST_PLAN, "isolated",
                [{"role": "system", "content": PREPARED_REQUEST_PROMPT},
                 {"role": "user", "content": prepared_payload(context)}],
                _parses_as_plan, grammar_for(context) if args.constrained else None,
            )

        for scenario in [] if args.earlier_turns else scenarios:
            case = {
                "case_id": scenario.scenario_id, "language": scenario.language,
                "intent": scenario.request_target.intent.value, "style": scenario.input_style.value,
                "outcome": scenario.outcome, "family": scenario.scenario_family,
                "expected_resources": [item.value for item in scenario.request_target.requested_resources],
            }
            for record in render_training_records(scenario):
                context = (scenario.request_context if record.task == CandidateTask.REQUEST_PLAN
                           else scenario.grounded_context)
                generate_one(
                    case, record.task, "isolated", [message.model_dump() for message in record.prompt],
                    lambda raw, scenario=scenario, task=record.task: score_prepared(raw, scenario, task),
                    grammar_for(context, scenario.evidence, evaluated_at=EVALUATED_AT)
                    if args.constrained and context is not None else None,
                )

        for spec in specs:
            case = {
                "case_id": spec.case_id, "language": spec.language, "intent": spec.intent.value,
                "style": spec.style, "expected_resources": [item.value for item in spec.resources],
            }

            def ask(task: CandidateTask, content: str) -> list[dict[str, str]]:
                return [{"role": "system", "content": system_prompt(task)}, {"role": "user", "content": content}]

            request_context = _request_context(spec)
            request_raw, _ = generate_one(
                case, CandidateTask.REQUEST_PLAN, "isolated_and_end_to_end",
                ask(CandidateTask.REQUEST_PLAN, serialize_request_context(request_context)),
                lambda raw, spec=spec: score_request(raw, spec),
            )
            grounded = _grounded_context(spec)
            if grounded is not None:
                generate_one(
                    case, CandidateTask.GROUNDED_DECISION, "isolated",
                    ask(CandidateTask.GROUNDED_DECISION, serialize_grounded_context(grounded)),
                    lambda raw, spec=spec, grounded=grounded: score_grounded(raw, spec, grounded),
                )
            try:
                actual_plan = RequestPlanV2.model_validate(_strict_json(request_raw))
            except (ValueError, TypeError, json.JSONDecodeError):
                actual_plan = None
            if actual_plan is not None:
                try:
                    validate_request_plan_policy(actual_plan, request_context)
                    structurally_missing = derive_required_missing_fields(actual_plan, request_context)
                except ValueError:
                    structurally_missing = [M.REQUESTED_SCOPE]
                end_to_end_context = (
                    None
                    if structurally_missing
                    else build_end_to_end_context(spec, actual_plan)
                )
                if end_to_end_context is not None:
                    generate_one(
                        case, CandidateTask.GROUNDED_DECISION, "end_to_end",
                        ask(CandidateTask.GROUNDED_DECISION, serialize_grounded_context(end_to_end_context)),
                        lambda raw, spec=spec, context=end_to_end_context: score_grounded(raw, spec, context),
                    )

    results = store.load_results()
    request_results = [result for result in results if result["task"] == CandidateTask.REQUEST_PLAN]
    grounded_results = [result for result in results if result["task"] == CandidateTask.GROUNDED_DECISION]
    critical = _critical_results(results)
    by_language = {language: _aggregate([result for result in results if result["language"] == language]) for language in sorted({result["language"] for result in results})}
    by_intent = {intent: _aggregate([result for result in results if result["intent"] == intent]) for intent in sorted({result["intent"] for result in results})}
    report = {
        "schema_version": "roamora_v2_candidate_development_evaluation_v1",
        "experiment_id": "roamora-v2-run-002" if specs else f"roamora-v2-{candidate.parent.name if candidate else 'base-model'}",
        "dataset": dataset.name if scenarios else "run-002-development-suite",
        "status": "experimental",
        "started_utc": started.isoformat(), "completed_utc": datetime.now(UTC).isoformat(),
        "split": "final_test" if args.open_final_test else "development", "final_holdout_accessed": False, "production_promoted": False,
        "suite_case_count": len(specs) or len(scenarios), "generation_count": len(results),
        "suite_sha256": hashlib.sha256(suite_json.encode()).hexdigest(),
        "training_contamination": contamination,
        "generation_evaluator_sha256": json.loads(
            (output / "run-fingerprint.json").read_text(encoding="utf-8")
        )["evaluator_sha256"],
        "evaluator_sha256": _combined_hash(EVALUATOR_FILES),
        "finalized_after_reporting_only_fix": args.finalize_after_reporting_fix,
        "model_id": MODEL_ID, "model_revision": MODEL_REVISION,
        "adapter": {"config_sha256": adapter_hashes["adapter_config.json"], "weights_sha256": adapter_hashes["adapter_model.safetensors"]} if candidate else None,
        "generation": {"do_sample": False, "attempts_per_task": 1, "request_max_new_tokens": 384, "grounded_max_new_tokens": 512, "constrained": args.constrained},
        "gpu": torch.cuda.get_device_name(0), "cuda_runtime": torch.version.cuda,
        "base_load_seconds": base_load_seconds, "adapter_attachment_seconds": adapter_attach_seconds,
        "aggregate": {"all": _aggregate(results), "request_plan": _aggregate(request_results), "grounded_decision": _aggregate(grounded_results)},
        "capability_metrics": _capability_report(results, specs) if specs else {
            family: _aggregate([result for result in results if result["family"] == family])
            for family in sorted({result["family"] for result in results})
        },
        "by_lane": {
            lane: _aggregate([result for result in results if result.get("lane") == lane])
            for lane in ("isolated_and_end_to_end", "isolated", "end_to_end")
        },
        "by_language": by_language, "by_intent": by_intent,
        "critical_failure_count": len(critical),
        "critical_failure_cases": sorted({result["case_id"] for result in critical}),
        "results": results,
        "comparison": {
            "direct_base_v1_smoke_rerun": False,
            "reason": "Earlier variants implement the superseded single-task private schema; direct request-routing accuracy is not comparable without retraining or changing their contract.",
            "comparable_prior_report": "backend/fine_tuning/outputs/v2/evaluation/development-lane-a-smoke-001/report.json",
        },
        "limitations": [
            "Naturalness is only a conservative machine heuristic, not a fluent-human language judgment.",
            "The suite is deterministic development evidence and does not represent live provider quality.",
            "Grounded-task contexts freeze expected request plans so routing failures do not cascade into grounded scoring.",
            "The separate end-to-end lane routes deterministic fixtures from the model's actual validated request plan.",
            "The protected final holdout was neither located nor read.",
            *(["Cases are held-out question families, but the same split selects the best checkpoint."] if scenarios else []),
        ],
    }
    report_path = output / "report.json"
    store.write_report(report)
    print(report_path)
    print(json.dumps({"aggregate": report["aggregate"], "critical_failure_count": len(critical)}, indent=2, sort_keys=True))
    del model, tokenizer
    gc.collect()
    torch.cuda.empty_cache()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
