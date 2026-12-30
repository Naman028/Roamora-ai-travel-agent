from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import Field, model_validator

from backend.fine_tuning.v2.candidate_contracts import (
    CandidateTask,
    GroundedDecisionContext,
    GroundedDecisionV2,
    RequestPlanV2,
    RequestPlanningContext,
    PreparedRequestContext,
    PreparedRequestPlan,
    PreparedGroundedContext,
    PreparedGroundedDecision,
)
from backend.fine_tuning.v2.candidate_evidence import ProviderEvidence
from backend.fine_tuning.v2.contracts import ChatMessage, LanguageCode, StrictModel


DATASET_VERSION = "roamora-v2-run-002-dataset"
CANONICAL_SCHEMA_VERSION = "roamora_v2_candidate_scenario_v2"


class DatasetSplit(StrEnum):
    TRAIN = "train"
    VALIDATION = "validation"


class InputStyle(StrEnum):
    CLEAN = "clean"
    CASUAL = "casual"
    BROKEN_GRAMMAR = "broken_grammar"
    TYPOS = "typos"
    SHORTHAND = "shorthand"
    ASR_LIKE = "asr_like"


class AuthorshipKind(StrEnum):
    DETERMINISTIC_GENERATED = "deterministic_generated"
    LLM_AUTHORED_DURING_DESIGN = "llm_authored_during_design"
    TEACHER_GENERATED_PIPELINE = "teacher_generated_pipeline"
    HUMAN_AUTHORED = "human_authored"
    HUMAN_REVIEWED = "human_reviewed"
    MACHINE_TRANSLATED = "machine_translated"


class HumanReviewStatus(StrEnum):
    NOT_REVIEWED = "not_reviewed"
    CODEX_CONTENT_REVIEWED = "codex_content_reviewed"
    FLUENT_HUMAN_REVIEWED = "fluent_human_reviewed"


class ConstraintSourceKind(StrEnum):
    CURRENT_USER_MESSAGE = "current_user_message"
    PRIOR_USER_MESSAGE = "prior_user_message"
    APPLICATION_STATE = "application_state"
    REFERENCE_DATETIME = "reference_datetime"


class HistoryLanguageMode(StrEnum):
    NONE = "none"
    SAME_LANGUAGE = "same_language"
    CODE_SWITCHING = "code_switching"


class ConstraintAttribution(StrictModel):
    source: ConstraintSourceKind
    source_index: int | None = Field(default=None, ge=0, le=2)
    evidence: str = Field(min_length=1, max_length=160)

    @model_validator(mode="after")
    def validate_source_index(self) -> "ConstraintAttribution":
        if (self.source == ConstraintSourceKind.PRIOR_USER_MESSAGE) != (self.source_index is not None):
            raise ValueError("prior_source_index_required_only_for_prior_messages")
        return self


class Provenance(StrictModel):
    structured_truth_authorship: Literal[AuthorshipKind.DETERMINISTIC_GENERATED]
    language_authorship: AuthorshipKind
    authoring_agent: str = Field(min_length=1, max_length=100)
    authoring_version: str = Field(min_length=1, max_length=100)
    generated_utc: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
    human_review_status: HumanReviewStatus


class CanonicalCandidateScenario(StrictModel):
    schema_version: Literal["roamora_v2_candidate_scenario_v2"]
    dataset_version: Literal["roamora-v2-run-002-dataset"]
    scenario_id: str = Field(pattern=r"^c3-[a-z0-9-]{4,90}$")
    scenario_family: str = Field(pattern=r"^[a-z][a-z0-9_]{2,63}$")
    generation_family: str = Field(pattern=r"^[a-z][a-z0-9_]{2,63}$")
    split: DatasetSplit
    language: LanguageCode
    input_style: InputStyle
    coverage_tags: list[str] = Field(min_length=1, max_length=16)
    hard_negative: bool
    multi_turn: bool
    history_language_mode: HistoryLanguageMode
    constraint_attributions: dict[str, ConstraintAttribution] = Field(default_factory=dict)
    permutation_group: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_-]{2,95}$")
    request_context: RequestPlanningContext
    request_target: RequestPlanV2
    grounded_context: GroundedDecisionContext | None
    grounded_target: GroundedDecisionV2 | None
    provenance: Provenance

    @model_validator(mode="after")
    def validate_scenario(self) -> "CanonicalCandidateScenario":
        if len(self.coverage_tags) != len(set(self.coverage_tags)):
            raise ValueError("coverage_tags_must_be_unique")
        if self.request_target.response_language != self.language:
            raise ValueError("request_target_language_mismatch")
        if (self.grounded_context is None) != (self.grounded_target is None):
            raise ValueError("grounded_context_and_target_must_coexist")
        if self.grounded_context is not None:
            if self.grounded_context.request_plan != self.request_target:
                raise ValueError("grounded_context_must_freeze_request_plan")
            if self.grounded_target is None or self.grounded_target.response_language != self.language:
                raise ValueError("grounded_target_language_mismatch")
        if self.multi_turn != (self.history_language_mode != HistoryLanguageMode.NONE):
            raise ValueError("history_language_mode_mismatch")
        return self


class CandidateTrainingRecord(StrictModel):
    schema_version: Literal["roamora_v2_candidate_training_record_v1"]
    record_id: str = Field(pattern=r"^c3-[a-z0-9-]{4,95}$")
    dataset_version: Literal["roamora-v2-run-002-dataset"]
    scenario_id: str = Field(pattern=r"^c3-[a-z0-9-]{4,90}$")
    scenario_family: str = Field(pattern=r"^[a-z][a-z0-9_]{2,63}$")
    generation_family: str = Field(pattern=r"^[a-z][a-z0-9_]{2,63}$")
    split: DatasetSplit
    task: CandidateTask
    language: LanguageCode
    input_style: InputStyle
    coverage_tags: list[str] = Field(min_length=1, max_length=16)
    hard_negative: bool
    multi_turn: bool
    prompt: list[ChatMessage] = Field(min_length=2, max_length=2)
    completion: list[ChatMessage] = Field(min_length=1, max_length=1)
    provenance: Provenance

    @model_validator(mode="after")
    def validate_messages(self) -> "CandidateTrainingRecord":
        if [message.role for message in self.prompt] != ["system", "user"]:
            raise ValueError("prompt_must_be_system_then_user")
        if self.completion[0].role != "assistant":
            raise ValueError("completion_must_be_assistant")
        return self


PREPARED_DATASET_VERSION = "roamora-v2-dataset-20261228-b"


class PreparedScenario(CanonicalCandidateScenario):
    schema_version: Literal["roamora_v2_candidate_scenario_v2_1"]
    dataset_version: Literal["roamora-v2-dataset-20261018-a", "roamora-v2-dataset-20261018-b", "roamora-v2-dataset-20261018-c", "roamora-v2-dataset-20261018-d", "roamora-v2-dataset-20261228-a", "roamora-v2-dataset-20261228-b"]
    request_context: PreparedRequestContext
    request_target: PreparedRequestPlan
    grounded_context: PreparedGroundedContext | None
    grounded_target: PreparedGroundedDecision | None
    evidence: list[ProviderEvidence] = Field(default_factory=list, max_length=28)
    outcome: Literal["conversation", "routing", "grounding", "context", "clarification", "budget", "failure", "structured", "question"]


class PreparedTrainingRecord(CandidateTrainingRecord):
    schema_version: Literal["roamora_v2_candidate_training_record_v2_1"]
    dataset_version: Literal["roamora-v2-dataset-20261018-a", "roamora-v2-dataset-20261018-b", "roamora-v2-dataset-20261018-c", "roamora-v2-dataset-20261018-d", "roamora-v2-dataset-20261228-a", "roamora-v2-dataset-20261228-b"]
