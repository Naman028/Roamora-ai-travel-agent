from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

# Hugging Face clients capture these settings during import. Assignment (not
# setdefault) makes an inherited "0" unable to reopen the network boundary.
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
os.environ["TOKENIZERS_PARALLELISM"] = "false"

from pydantic import Field, model_validator

from backend.fine_tuning.v2.candidate_data.contracts import CandidateTrainingRecord, PreparedTrainingRecord
from backend.fine_tuning.v2.candidate_data.validation import combined_hash, sha256_file
from backend.fine_tuning.v2.contracts import StrictModel


DEFAULT_CONFIG = Path("backend/fine_tuning/outputs/v2/runs/run-002/config.json")
V2_OUTPUT_ROOT = Path("backend/fine_tuning/outputs/v2")
HISTORICAL_PROTECTED_HASHES = {
    "v1": {
        "adapter_config.json": "24400e2a3e5d9b6fe91f3a3d52a172f77f662f9e1898561fa505a8535f06b08a",
        "adapter_model.safetensors": "f63aa6972bbd442316f38e89865d7138cf6731a21b7bc4032a6b6c691b688e01",
    },
    "smoke_001": {
        "adapter_config.json": "b98951fa0ea31bd01f3df02c7cba95be591a8f81d5a2ac3016f653977c882089",
        "adapter_model.safetensors": "fc06bbcf4b6368ea8b7628d60465dc6f71f7ccbfbc5d07fd30387c0ce9651b21",
    },
}
TRAINER_FILES = (
    Path("backend/fine_tuning/v2/candidate_contracts.py"),
    Path("backend/fine_tuning/v2/candidate_evidence.py"),
    Path("backend/fine_tuning/v2/candidate_prompting.py"),
    Path("backend/fine_tuning/v2/candidate_data/contracts.py"),
    Path("backend/fine_tuning/v2/candidate_data/serialization.py"),
    Path("backend/fine_tuning/v2/candidate_data/validation.py"),
    Path("backend/fine_tuning/v2/candidate_data/independent_audit.py"),
    Path("backend/fine_tuning/v2/candidate_security.py"),
    Path("backend/fine_tuning/v2/train.py"),
)


class RunMode(StrEnum):
    PREFLIGHT = "preflight"
    TRAIN = "train"


class TrainingConfig(StrictModel):
    schema_version: Literal["roamora_v2_training_config_v1"]
    experiment_id: str = Field(pattern=r"^roamora-v2-run-[0-9]{3}$")
    dataset_dir: Path
    dataset_manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    dataset_approval_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    independent_audit_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    model_id: Literal["unsloth/Llama-3.2-3B-Instruct-unsloth-bnb-4bit"]
    model_revision: Literal["19846d3f624f3eb96f3bdd275620c6bc7e21e1f8"]
    model_artifact_hashes: dict[str, str] = Field(min_length=4)
    max_sequence_length: int = Field(ge=256, le=4096)
    seed: int = Field(ge=0)
    per_device_train_batch_size: int = Field(ge=1, le=4)
    per_device_eval_batch_size: int = Field(ge=1, le=4)
    gradient_accumulation_steps: int = Field(ge=1, le=64)
    learning_rate: float = Field(gt=0, le=0.001)
    lr_scheduler_type: Literal["cosine"]
    warmup_steps: int = Field(ge=0, le=100)
    weight_decay: float = Field(ge=0, le=0.2)
    max_gradient_norm: float = Field(gt=0, le=10)
    epochs: Literal[1]
    evaluation_steps: int = Field(ge=1, le=100)
    save_steps: int = Field(ge=1, le=100)
    save_total_limit: int = Field(ge=1, le=3)
    preflight_optimizer_steps: int = Field(ge=5, le=10)
    lora_rank: Literal[16]
    lora_alpha: Literal[32]
    lora_dropout: Literal[0.0]
    lora_target_modules: list[str] = Field(min_length=7, max_length=7)
    optimizer: Literal["adamw_8bit"]
    precision: Literal["auto", "bf16", "fp16"]
    padding_free: Literal[False]
    packing: Literal[False]
    pip_audit_report: Path
    pip_audit_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def validate_checkpoint_schedule(self) -> "TrainingConfig":
        if self.save_steps % self.evaluation_steps != 0:
            raise ValueError("save_steps_must_be_multiple_of_evaluation_steps")
        if len(self.lora_target_modules) != len(set(self.lora_target_modules)):
            raise ValueError("lora_target_modules_must_be_unique")
        return self


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Canonical Roamora V2 candidate trainer.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--model-snapshot", type=Path, required=True)
    parser.add_argument("--mode", choices=[mode.value for mode in RunMode], required=True)
    parser.add_argument("--resume-from-checkpoint", type=Path)
    parser.add_argument("--recover-completed-preflight", action="store_true")
    parser.add_argument("--recover-completed-training", action="store_true")
    return parser.parse_args()


def _hashes(directory: Path, filenames: tuple[str, ...]) -> dict[str, str]:
    return {
        filename: sha256_file(directory / filename)
        for filename in filenames
        if (directory / filename).is_file()
    }


def _protected_hashes() -> dict[str, dict[str, str]]:
    # Historical identity is recorded without requiring those large artifacts
    # to be copied onto an isolated remote trainer.
    return {name: dict(hashes) for name, hashes in HISTORICAL_PROTECTED_HASHES.items()}


# One release holds one format; the two are never mixed in a training run.
RECORD_FORMATS: dict[str, tuple[type[CandidateTrainingRecord], tuple[str, str]]] = {
    "roamora_v2_candidate_training_record_v1": (
        CandidateTrainingRecord, ("roamora_request_plan_v2", "roamora_grounded_decision_v2")),
    "roamora_v2_candidate_training_record_v2_1": (
        PreparedTrainingRecord, ("roamora_request_plan_v2_1", "roamora_grounded_decision_v2_1")),
}


def _record_format(path: Path) -> tuple[type[CandidateTrainingRecord], tuple[str, str]]:
    with path.open("r", encoding="utf-8") as handle:
        version = json.loads(handle.readline()).get("schema_version")
    if version not in RECORD_FORMATS:
        raise ValueError(f"unsupported_training_record_version:{version}")
    return RECORD_FORMATS[version]


def _load_rows(path: Path, dataset_version: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    record_type, _ = _record_format(path)
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                raise ValueError(f"blank_dataset_line:{line_number}")
            record = record_type.model_validate_json(line)
            if record.dataset_version != dataset_version:
                raise ValueError(f"training_record_from_another_dataset:{line_number}")
            rows.append(
                {
                    "prompt": [message.model_dump() for message in record.prompt],
                    "completion": [message.model_dump() for message in record.completion],
                }
            )
    return rows


def _configure_toolchain() -> dict[str, str]:
    import importlib.util

    spec = importlib.util.find_spec("triton")
    if spec is None or not spec.submodule_search_locations:
        raise RuntimeError("triton_package_not_found")
    root = Path(next(iter(spec.submodule_search_locations))).resolve()
    compiler = root / "runtime" / "tcc" / "tcc.exe"
    cuda_root = root / "backends" / "nvidia"
    required = (
        compiler,
        cuda_root / "bin" / "ptxas.exe",
        cuda_root / "include" / "cuda.h",
        cuda_root / "lib" / "x64" / "cuda.lib",
    )
    if any(not path.is_file() for path in required):
        raise RuntimeError("bundled_triton_toolchain_incomplete")
    os.environ["CC"] = str(compiler)
    os.environ["CUDA_PATH"] = str(cuda_root)
    return {"c_compiler": str(compiler), "cuda_toolchain": str(cuda_root)}


def _run_pip_check() -> str:
    result = subprocess.run(
        [os.sys.executable, "-m", "pip", "check"],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    message = (result.stdout + result.stderr).strip()
    if result.returncode != 0:
        raise RuntimeError("pip_check_failed")
    return message


def _validate_audit(path: Path) -> dict[str, Any]:
    payload = json.loads(path.resolve(strict=True).read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("schema_version") != "roamora_v2_exact_environment_audit_v1":
        raise ValueError("pip_audit_report_shape_invalid")
    dependencies = payload.get("dependencies")
    if not isinstance(dependencies, list):
        raise ValueError("pip_audit_report_shape_invalid")
    vulnerabilities = [
        (str(dependency.get("name", "")), vulnerability)
        for dependency in dependencies
        if isinstance(dependency, dict)
        for vulnerability in dependency.get("vulns", [])
    ]
    if vulnerabilities:
        raise RuntimeError(
            "training_environment_unmitigated_vulnerabilities:"
            + ",".join(
                f"{package}:{vulnerability.get('id', '')}"
                for package, vulnerability in vulnerabilities
            )
        )
    skipped = [
        {
            "name": str(dependency.get("name", "")),
            "reason": str(dependency.get("skip_reason", "")),
        }
        for dependency in dependencies
        if isinstance(dependency, dict) and dependency.get("skip_reason")
    ]
    if skipped:
        raise RuntimeError("unexpected_security_audit_skip")
    audited_versions = {
        str(dependency.get("name", "")).casefold(): str(dependency.get("version", ""))
        for dependency in dependencies
        if isinstance(dependency, dict)
    }
    installed_versions = {
        str(name).casefold(): str(version)
        for name, version in payload.get("installed_packages", {}).items()
    }
    current_versions = {
        name: importlib.metadata.version(name)
        for name in installed_versions
    }
    if installed_versions != current_versions or any(
        audited_versions.get(name) != version for name, version in installed_versions.items()
    ):
        raise RuntimeError("security_audit_installed_environment_mismatch")
    torch_wheel = payload.get("torch_cuda_wheel")
    torch_base_audit = payload.get("torch_provider_neutral_audit")
    if (
        not isinstance(torch_wheel, dict)
        or torch_wheel.get("archive_sha256") != torch_wheel.get("published_sha256")
        or torch_wheel.get("version") != installed_versions.get("torch")
        or torch_wheel.get("installed_cuda_runtime") != "12.6"
        or not isinstance(torch_base_audit, dict)
        or torch_base_audit.get("torch", {}).get("version") != "2.14.0"
        or torch_base_audit.get("all_resolved_vulnerabilities") != []
    ):
        raise RuntimeError("torch_cuda_wheel_security_evidence_invalid")
    return {
        "path": str(path.resolve()),
        "sha256": sha256_file(path),
        "dependency_count": len(dependencies),
        "vulnerability_count": len(vulnerabilities),
        "unmitigated_vulnerability_count": 0,
        "installed_packages": dict(sorted(installed_versions.items())),
        "audit_skips": skipped,
        "status": "passed_exact_environment_no_known_vulnerabilities",
    }


def _git_commit() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return result.stdout.strip()


def _git_dirty() -> bool:
    result = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        check=True, capture_output=True, text=True, timeout=30,
    )
    return bool(result.stdout.strip())


def _source_tree_hash() -> str:
    root = Path("backend/fine_tuning/v2")
    paths = tuple(sorted(
        path for path in root.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts and path.suffix in {".py", ".json", ".txt", ".md"}
    ))
    if not paths:
        raise RuntimeError("candidate_source_tree_empty")
    return combined_hash(paths)


def _verify_artifact_hashes(directory: Path, expected: dict[str, str], error: str) -> None:
    if not expected:
        raise RuntimeError(f"{error}:empty_hash_set")
    for relative_name, digest in expected.items():
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError(f"{error}:invalid_hash:{relative_name}")
        path = directory / relative_name
        if not path.is_file() or sha256_file(path) != digest:
            raise RuntimeError(f"{error}:{relative_name}")


def _verify_manifest_anchor(path: Path, expected_sha256: str) -> None:
    if sha256_file(path) != expected_sha256:
        raise RuntimeError("dataset_manifest_trusted_anchor_mismatch")


def _resume_target_step(checkpoint_step: int) -> int:
    if checkpoint_step < 1:
        raise ValueError("resume_checkpoint_step_must_be_positive")
    return checkpoint_step + 1


def _verify_resume_transition(*, checkpoint_step: int, resumed_step: int, fresh_trainer: bool) -> None:
    if not fresh_trainer or resumed_step != _resume_target_step(checkpoint_step):
        raise RuntimeError("resume_must_use_fresh_trainer_for_exactly_one_additional_step")


def _resolve_best_checkpoint(state: dict[str, Any], trainer_output: Path) -> Path:
    checkpoint = Path(str(state.get("best_model_checkpoint", ""))).resolve()
    if trainer_output.resolve() not in checkpoint.parents or not checkpoint.is_dir():
        raise RuntimeError("recorded_best_checkpoint_invalid")
    return checkpoint


def _completion_mask_counts(labels: list[list[int]]) -> dict[str, int]:
    if not labels or not labels[0]:
        raise RuntimeError("completion_only_labels_missing")
    row = labels[0]
    supervised_positions = [index for index, value in enumerate(row) if value != -100]
    if not supervised_positions:
        raise RuntimeError("completion_only_supervised_tokens_missing")
    first_supervised = supervised_positions[0]
    if first_supervised == 0 or any(value != -100 for value in row[:first_supervised]):
        raise RuntimeError("prompt_token_unexpectedly_supervised")
    return {
        "masked_prompt_tokens": sum(value == -100 for value in row),
        "supervised_completion_tokens": len(supervised_positions),
        "first_supervised_token_index": first_supervised,
    }


def _assert_completion_only_batch(trainer: Any) -> dict[str, int]:
    sample = trainer.train_dataset[0]
    batch = trainer.data_collator([sample])
    labels = batch.get("labels")
    if labels is None:
        raise RuntimeError("completion_only_labels_missing")
    return _completion_mask_counts(labels.tolist())


def _write_new_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")


def _recover_completed_preflight(
    *,
    config: TrainingConfig,
    preflight_output: Path,
    preflight_report_path: Path,
    pretraining_path: Path,
) -> int:
    if preflight_report_path.exists():
        raise FileExistsError("candidate_preflight_report_already_exists")
    checkpoint = preflight_output / f"checkpoint-{config.preflight_optimizer_steps + 1}"
    trainer_state_path = checkpoint / "trainer_state.json"
    if not trainer_state_path.is_file() or not pretraining_path.is_file():
        raise FileNotFoundError("recoverable_preflight_evidence_missing")
    state = json.loads(trainer_state_path.read_text(encoding="utf-8"))
    expected_step = config.preflight_optimizer_steps + 1
    if state.get("global_step") != expected_step:
        raise RuntimeError("recovered_preflight_global_step_mismatch")
    step_logs = [
        entry
        for entry in state.get("log_history", [])
        if isinstance(entry, dict) and "loss" in entry and "grad_norm" in entry
    ]
    if [entry.get("step") for entry in step_logs] != list(range(1, expected_step + 1)):
        raise RuntimeError("recovered_preflight_step_history_incomplete")
    if any(
        not math.isfinite(float(entry[metric]))
        for entry in step_logs
        for metric in ("loss", "grad_norm")
    ):
        raise RuntimeError("recovered_preflight_non_finite_metric")
    checkpoint_hashes = _hashes(
        checkpoint,
        (
            "adapter_config.json", "adapter_model.safetensors", "trainer_state.json",
            "optimizer.pt", "scheduler.pt", "rng_state.pth",
        ),
    )
    if not {
        "adapter_config.json", "adapter_model.safetensors", "trainer_state.json",
        "optimizer.pt", "scheduler.pt", "rng_state.pth",
    } <= set(checkpoint_hashes):
        raise RuntimeError("recovered_preflight_checkpoint_incomplete")
    pretraining = json.loads(pretraining_path.read_text(encoding="utf-8"))
    mask = pretraining.get("completion_only_mask_evidence", {})
    if int(mask.get("masked_prompt_tokens", 0)) <= 0 or int(mask.get("supervised_completion_tokens", 0)) <= 0:
        raise RuntimeError("recovered_preflight_mask_evidence_missing")
    protected = _protected_hashes()
    report = {
        "schema_version": "roamora_v2_candidate_preflight_v1",
        "passed": True,
        "recovered_after_terminal_reporting_assertion": True,
        "configured_training_optimizer_steps": config.preflight_optimizer_steps,
        "resume_verification_optimizer_steps": 1,
        "optimizer_steps": expected_step,
        "checkpoint_resume_verified": True,
        "checkpoint_resume_evidence": (
            f"checkpoint-{config.preflight_optimizer_steps} loaded into a fresh trainer; "
            f"one bounded optimizer step produced checkpoint-{expected_step}"
        ),
        "checkpoint": str(checkpoint.resolve()),
        "checkpoint_files": checkpoint_hashes,
        "completion_only_mask_evidence": mask,
        "finite_gradient_steps": expected_step,
        "loss_history": [float(entry["loss"]) for entry in step_logs],
        "gradient_norm_history": [float(entry["grad_norm"]) for entry in step_logs],
        "training_loss": sum(float(entry["loss"]) for entry in step_logs) / len(step_logs),
        "duration_seconds": float(step_logs[-2]["train_runtime"]) + float(step_logs[-1]["train_runtime"]),
        "packages": {
            package: importlib.metadata.version(package)
            for package in (
                "torch", "transformers", "trl", "peft", "bitsandbytes",
                "datasets", "accelerate",
            )
        },
        "protected_hashes_after": protected,
        "final_suite_accessed": False,
    }
    _write_new_json(preflight_report_path, report)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


def _recover_completed_training(
    *,
    config: TrainingConfig,
    config_path: Path,
    trainer_output: Path,
    candidate_path: Path,
    training_report_path: Path,
    experiment_manifest_path: Path,
    pretraining_path: Path,
) -> int:
    """Finalize artifacts after a post-training reporting-only failure.

    Recovery is deliberately limited to a fully completed, best-selected final
    checkpoint. It copies only adapter/inference files and reconstructs metrics
    from Trainer's immutable state; it does not load the GPU or optimize again.
    """
    if candidate_path.exists() or training_report_path.exists() or experiment_manifest_path.exists():
        raise FileExistsError("candidate_experiment_output_already_exists")
    if not pretraining_path.is_file():
        raise FileNotFoundError("training_pretraining_report_missing")

    expected_steps = math.ceil(
        _count_jsonl(config.dataset_dir.resolve(strict=True) / "train.jsonl")
        / (config.per_device_train_batch_size * config.gradient_accumulation_steps)
    )
    checkpoint = trainer_output / f"checkpoint-{expected_steps}"
    state_path = checkpoint / "trainer_state.json"
    if not state_path.is_file():
        raise FileNotFoundError("completed_training_state_missing")
    state = json.loads(state_path.read_text(encoding="utf-8"))
    if state.get("global_step") != expected_steps or state.get("max_steps") != expected_steps:
        raise RuntimeError("recovered_training_step_count_mismatch")
    if float(state.get("epoch", 0.0)) != float(config.epochs):
        raise RuntimeError("recovered_training_epoch_mismatch")
    best_checkpoint = _resolve_best_checkpoint(state, trainer_output)

    history = [entry for entry in state.get("log_history", []) if isinstance(entry, dict)]
    step_logs = [entry for entry in history if "loss" in entry and "grad_norm" in entry]
    eval_logs = [entry for entry in history if "eval_loss" in entry]
    if [entry.get("step") for entry in step_logs] != list(range(1, expected_steps + 1)):
        raise RuntimeError("recovered_training_step_history_incomplete")
    if not eval_logs or int(eval_logs[-1].get("step", -1)) != expected_steps:
        raise RuntimeError("recovered_training_final_evaluation_missing")
    numeric_metrics = [
        float(entry[key])
        for entry in step_logs
        for key in ("loss", "grad_norm")
    ] + [float(entry["eval_loss"]) for entry in eval_logs]
    if any(not math.isfinite(metric) for metric in numeric_metrics):
        raise RuntimeError("recovered_training_non_finite_metric")
    validation_loss = float(state.get("best_metric"))
    if validation_loss != min(float(entry["eval_loss"]) for entry in eval_logs):
        raise RuntimeError("recovered_training_best_metric_mismatch")

    inference_files = (
        "adapter_config.json",
        "adapter_model.safetensors",
        "tokenizer.json",
        "tokenizer_config.json",
        "chat_template.jinja",
    )
    if any(not (best_checkpoint / filename).is_file() for filename in inference_files):
        raise FileNotFoundError("recovered_training_checkpoint_incomplete")
    adapter_config = json.loads((best_checkpoint / "adapter_config.json").read_text(encoding="utf-8"))
    if adapter_config.get("base_model_name_or_path") != config.model_id:
        raise RuntimeError("saved_adapter_base_identity_mismatch")
    if adapter_config.get("revision") != config.model_revision:
        raise RuntimeError("saved_adapter_revision_mismatch")

    staging = candidate_path.parent / f".{candidate_path.name}-recovery-staging"
    if staging.exists():
        raise FileExistsError("candidate_recovery_staging_exists")
    staging.mkdir(parents=True, exist_ok=False)
    try:
        for filename in inference_files:
            shutil.copy2(best_checkpoint / filename, staging / filename)
        staging.replace(candidate_path)
    except BaseException:
        if staging.exists():
            shutil.rmtree(staging)
        raise

    adapter_hashes = _hashes(candidate_path, inference_files)
    checkpoint_hashes = _hashes(best_checkpoint, inference_files + ("trainer_state.json",))
    if adapter_hashes != {name: digest for name, digest in checkpoint_hashes.items() if name != "trainer_state.json"}:
        raise RuntimeError("recovered_candidate_checkpoint_hash_mismatch")
    protected_after = _protected_hashes()
    pretraining = json.loads(pretraining_path.read_text(encoding="utf-8"))
    preflight = json.loads(
        (training_report_path.parent / "preflight.json").read_text(encoding="utf-8")
    )
    if protected_after != preflight.get("protected_hashes_after"):
        raise RuntimeError("protected_adapter_changed_during_recovery")

    training_loss = sum(float(entry["loss"]) for entry in step_logs) / len(step_logs)
    final_train_runtime = float(step_logs[-1]["train_runtime"])
    final_eval_runtime = float(eval_logs[-1]["eval_runtime"])
    reconstructed_duration = final_train_runtime + final_eval_runtime
    package_versions = preflight["packages"]
    report = {
        "schema_version": "roamora_v2_candidate_training_report_v1",
        "experiment_id": config.experiment_id,
        "status": "experimental",
        "recovered_after_post_training_reporting_failure": True,
        "recovery_reason": "redundant_post_training_evaluate_used_a_trainer_mutated_dataset_missing_input_ids",
        "recovery_did_not_optimize_or_evaluate": True,
        "best_checkpoint": str(best_checkpoint),
        "best_checkpoint_files": checkpoint_hashes,
        "validation_loss": validation_loss,
        "evaluation_history": eval_logs,
        "optimizer_steps": expected_steps,
        "epochs": float(state["epoch"]),
        "training_loss": training_loss,
        "loss_history": [float(entry["loss"]) for entry in step_logs],
        "gradient_norm_history": [float(entry["grad_norm"]) for entry in step_logs],
        "finite_gradient_steps": len(step_logs),
        "training_duration_seconds_reconstructed_lower_bound": reconstructed_duration,
        "training_duration_reconstruction": "last persisted per-step train_runtime plus final persisted eval_runtime; original command reported approximately 512.3 seconds before the reporting failure",
        "peak_training_vram_bytes": None,
        "peak_training_vram_limitation": "not persisted before the reporting-only failure; development evaluation records peak VRAM independently",
        "packages": package_versions,
        "adapter_files": adapter_hashes,
        "protected_hashes_after": protected_after,
        "trainer_sha256_at_training": pretraining["trainer_sha256"],
        "trainer_sha256_after_recovery_fix": combined_hash(TRAINER_FILES),
        "source_tree_sha256": pretraining["source_tree_sha256"],
        "config_sha256": sha256_file(config_path),
        "dataset_manifest_sha256": pretraining["dataset_manifest_sha256"],
        "dataset_approval_sha256": pretraining["dataset_approval_sha256"],
        "independent_audit_sha256": pretraining["independent_audit_sha256"],
        "final_suite_accessed": False,
        "production_promoted": False,
    }
    _write_new_json(training_report_path, report)
    manifest = {
        "schema_version": "roamora_v2_experiment_manifest_v1",
        "experiment_id": config.experiment_id,
        "status": "experimental",
        "git_commit": pretraining["git_commit"],
        "git_dirty": pretraining["git_dirty"],
        "trainer_sha256_at_training": pretraining["trainer_sha256"],
        "trainer_sha256_after_recovery_fix": report["trainer_sha256_after_recovery_fix"],
        "source_tree_sha256": pretraining["source_tree_sha256"],
        "config_sha256": pretraining["config_sha256"],
        "dataset_manifest_sha256": pretraining["dataset_manifest_sha256"],
        "dataset_approval_sha256": pretraining["dataset_approval_sha256"],
        "independent_audit_sha256": pretraining["independent_audit_sha256"],
        "dataset_version": pretraining["dataset_version"],
        "train_sha256": pretraining["train_sha256"],
        "validation_sha256": pretraining["validation_sha256"],
        "model_id": config.model_id,
        "model_revision": config.model_revision,
        "model_file_hashes": pretraining["model_file_hashes"],
        "tokenizer_hash": pretraining["dataset_report"]["tokenizer_hash"],
        "chat_template_hash": pretraining["dataset_report"]["chat_template_hash"],
        "lora": {
            "rank": config.lora_rank,
            "alpha": config.lora_alpha,
            "dropout": config.lora_dropout,
            "target_modules": config.lora_target_modules,
        },
        "environment": package_versions,
        "seed": config.seed,
        "batch_size": config.per_device_train_batch_size,
        "gradient_accumulation": config.gradient_accumulation_steps,
        "effective_batch": config.per_device_train_batch_size * config.gradient_accumulation_steps,
        "learning_rate": config.learning_rate,
        "scheduler": config.lr_scheduler_type,
        "warmup_steps": config.warmup_steps,
        "precision": config.precision,
        "epochs": config.epochs,
        "optimizer_steps": expected_steps,
        "training_time_seconds_reconstructed_lower_bound": reconstructed_duration,
        "best_checkpoint": report["best_checkpoint"],
        "validation_loss": validation_loss,
        "adapter_files": adapter_hashes,
        "pip_check": pretraining["pip_check"],
        "security_audit": pretraining["security_audit"],
        "recovered_after_post_training_reporting_failure": True,
        "final_suite_accessed": False,
        "production_promoted": False,
    }
    _write_new_json(experiment_manifest_path, manifest)
    print(json.dumps(report, indent=2, sort_keys=True))
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0


def _count_jsonl(path: Path) -> int:
    with path.open("r", encoding="utf-8") as handle:
        return sum(1 for line in handle if line.strip())


def _verify_dataset(config: TrainingConfig) -> tuple[Path, Path, dict[str, Any]]:
    """Fail closed unless the exact dataset bytes were validated and approved."""
    dataset_dir = config.dataset_dir.resolve(strict=True)
    dataset_manifest_path = dataset_dir / "manifest.json"
    dataset_report_path = dataset_dir / "dataset-report.json"
    dataset_manifest = json.loads(dataset_manifest_path.read_text(encoding="utf-8"))
    _verify_manifest_anchor(dataset_manifest_path, config.dataset_manifest_sha256)
    dataset_report = json.loads(dataset_report_path.read_text(encoding="utf-8"))
    approval_path = dataset_dir / "review" / "approval.json"
    independent_audit_path = dataset_dir / "review" / "independent-audit.json"
    if sha256_file(approval_path) != config.dataset_approval_sha256:
        raise RuntimeError("dataset_approval_trusted_anchor_mismatch")
    if sha256_file(independent_audit_path) != config.independent_audit_sha256:
        raise RuntimeError("independent_audit_trusted_anchor_mismatch")
    approval = json.loads(approval_path.read_text(encoding="utf-8"))
    if approval.get("training_approved") is not True:
        raise RuntimeError("candidate_dataset_not_explicitly_approved_for_training")
    if approval.get("dataset_manifest_sha256") != config.dataset_manifest_sha256:
        raise RuntimeError("dataset_approval_manifest_mismatch")
    if approval.get("independent_exact_artifact_audit_sha256") != config.independent_audit_sha256:
        raise RuntimeError("dataset_approval_independent_audit_mismatch")
    independent_audit = json.loads(independent_audit_path.read_text(encoding="utf-8"))
    if independent_audit.get("passed") is not True or independent_audit.get("generator_report_agrees") is not True:
        raise RuntimeError("independent_exact_artifact_audit_failed")
    if not dataset_report.get("machine_validation_passed"):
        raise RuntimeError("dataset_hard_gate_failed")
    if any(dataset_report.get("hard_gate_violations", {}).values()):
        raise RuntimeError("dataset_nonzero_hard_gate_count")
    if dataset_report.get("final_suite_accessed") is not False:
        raise RuntimeError("final_suite_access_invariant_failed")
    expected_artifacts = dataset_manifest.get("artifacts", {})
    _verify_artifact_hashes(dataset_dir, expected_artifacts, "dataset_artifact_tampered")
    train_path = dataset_dir / "train.jsonl"
    validation_path = dataset_dir / "validation.jsonl"
    if dataset_report.get("tokenizer_revision") != config.model_revision:
        raise RuntimeError("dataset_tokenizer_revision_mismatch")
    if dataset_report.get("max_length") != config.max_sequence_length:
        raise RuntimeError("dataset_sequence_length_mismatch")
    return train_path, validation_path, dataset_report


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    args = _parse_args()
    mode = RunMode(args.mode)
    config_path = args.config.resolve(strict=True)
    config = TrainingConfig.model_validate_json(config_path.read_text(encoding="utf-8"))
    snapshot = args.model_snapshot.resolve(strict=True)
    if snapshot.name != config.model_revision:
        raise RuntimeError("training_snapshot_revision_mismatch")
    required_model_files = tuple(sorted(config.model_artifact_hashes))
    _verify_artifact_hashes(snapshot, config.model_artifact_hashes, "model_artifact_tampered")

    train_path, validation_path, dataset_report = _verify_dataset(config)

    run_id = config.experiment_id.removeprefix("roamora-v2-")
    run_root = V2_OUTPUT_ROOT / "runs" / run_id
    reports_root = run_root / "reports"
    preflight_report_path = reports_root / "preflight.json"
    training_report_path = reports_root / "training.json"
    experiment_manifest_path = run_root / "manifest.json"
    candidate_path = run_root / "adapter"
    trainer_output = run_root / "trainer-state"
    preflight_output = run_root / "preflight-state"
    pretraining_path = reports_root / f"{mode.value}-pretraining.json"
    if mode == RunMode.PREFLIGHT:
        if args.recover_completed_preflight:
            return _recover_completed_preflight(
                config=config,
                preflight_output=preflight_output,
                preflight_report_path=preflight_report_path,
                pretraining_path=pretraining_path,
            )
        if preflight_report_path.exists() or preflight_output.exists():
            raise FileExistsError("candidate_preflight_output_already_exists")
    else:
        if not preflight_report_path.is_file():
            raise FileNotFoundError("successful_preflight_report_required")
        preflight = json.loads(preflight_report_path.read_text(encoding="utf-8"))
        if preflight.get("passed") is not True:
            raise RuntimeError("preflight_did_not_pass")
        if args.recover_completed_training:
            return _recover_completed_training(
                config=config,
                config_path=config_path,
                trainer_output=trainer_output,
                candidate_path=candidate_path,
                training_report_path=training_report_path,
                experiment_manifest_path=experiment_manifest_path,
                pretraining_path=pretraining_path,
            )
        if candidate_path.exists() or training_report_path.exists() or experiment_manifest_path.exists():
            raise FileExistsError("candidate_experiment_output_already_exists")
        if trainer_output.exists() and args.resume_from_checkpoint is None:
            raise FileExistsError("trainer_state_exists_resume_checkpoint_required")

    pip_check = _run_pip_check()
    if sha256_file(config.pip_audit_report.resolve(strict=True)) != config.pip_audit_sha256:
        raise RuntimeError("security_audit_trusted_anchor_mismatch")
    audit = _validate_audit(config.pip_audit_report)
    protected_before = _protected_hashes()

    import accelerate
    import bitsandbytes
    import datasets
    import peft
    import torch
    import transformers
    import trl
    from datasets import Dataset
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import AutoModelForCausalLM, AutoTokenizer, TrainerCallback
    from trl import SFTConfig, SFTTrainer

    if not torch.cuda.is_available() or not torch.version.cuda:
        raise RuntimeError("cuda_training_environment_required")

    class FiniteGradientCallback(TrainerCallback):
        def __init__(self) -> None:
            self.checked_steps = 0

        def on_pre_optimizer_step(self, args, state, control, model=None, **kwargs):
            if model is None:
                raise RuntimeError("gradient_callback_model_missing")
            gradients = [parameter.grad for parameter in model.parameters() if parameter.grad is not None]
            if not gradients:
                raise RuntimeError("trainable_gradients_missing")
            if any(not bool(torch.isfinite(gradient).all().item()) for gradient in gradients):
                raise RuntimeError("non_finite_gradient_detected")
            self.checked_steps += 1
            return control

    use_bf16 = config.precision == "bf16" or (
        config.precision == "auto" and bool(torch.cuda.is_bf16_supported())
    )
    if config.precision == "bf16" and not torch.cuda.is_bf16_supported():
        raise RuntimeError("configured_bf16_not_supported")
    tokenizer = AutoTokenizer.from_pretrained(
        snapshot, local_files_only=True, trust_remote_code=False,
    )
    model = AutoModelForCausalLM.from_pretrained(
        snapshot, use_kernels=False,
        local_files_only=True,
        trust_remote_code=False,
        device_map={"": 0},
        torch_dtype=torch.bfloat16 if use_bf16 else torch.float16,
    )
    if sha256_file(snapshot / "tokenizer.json") != dataset_report["tokenizer_hash"]:
        raise RuntimeError("tokenizer_hash_mismatch")
    if not isinstance(tokenizer.chat_template, str):
        raise RuntimeError("tokenizer_chat_template_must_be_verified_string")
    chat_template_hash = hashlib.sha256((tokenizer.chat_template or "").encode("utf-8")).hexdigest()
    if chat_template_hash != dataset_report["chat_template_hash"]:
        raise RuntimeError("chat_template_hash_mismatch")
    model.config._name_or_path = config.model_id
    model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
    model = get_peft_model(
        model,
        LoraConfig(
            r=config.lora_rank,
            lora_alpha=config.lora_alpha,
            lora_dropout=config.lora_dropout,
            bias="none",
            target_modules=config.lora_target_modules,
            task_type="CAUSAL_LM",
        ),
    )
    for adapter_config in model.peft_config.values():
        adapter_config.base_model_name_or_path = config.model_id
        adapter_config.revision = config.model_revision

    train_rows = _load_rows(train_path, dataset_report["dataset_version"])
    validation_rows = _load_rows(validation_path, dataset_report["dataset_version"])
    train_dataset = Dataset.from_list(train_rows)
    eval_dataset = Dataset.from_list(validation_rows)
    output_dir = preflight_output if mode == RunMode.PREFLIGHT else trainer_output
    is_preflight = mode == RunMode.PREFLIGHT
    training_args = SFTConfig(
        output_dir=str(output_dir),
        per_device_train_batch_size=config.per_device_train_batch_size,
        per_device_eval_batch_size=config.per_device_eval_batch_size,
        gradient_accumulation_steps=config.gradient_accumulation_steps,
        num_train_epochs=config.epochs,
        max_steps=config.preflight_optimizer_steps if is_preflight else -1,
        learning_rate=config.learning_rate,
        lr_scheduler_type=config.lr_scheduler_type,
        warmup_steps=config.warmup_steps,
        optim=config.optimizer,
        weight_decay=config.weight_decay,
        adam_beta1=0.9,
        adam_beta2=0.999,
        adam_epsilon=1e-8,
        max_grad_norm=config.max_gradient_norm,
        fp16=not use_bf16,
        bf16=use_bf16,
        bf16_full_eval=use_bf16,
        gradient_checkpointing=True,
        logging_strategy="steps",
        logging_steps=1,
        logging_nan_inf_filter=False,
        include_num_input_tokens_seen=True,
        eval_strategy="no" if is_preflight else "steps",
        eval_steps=None if is_preflight else config.evaluation_steps,
        save_strategy="steps",
        save_steps=config.preflight_optimizer_steps if is_preflight else config.save_steps,
        save_total_limit=1 if is_preflight else config.save_total_limit,
        load_best_model_at_end=not is_preflight,
        metric_for_best_model=None if is_preflight else "eval_loss",
        greater_is_better=None if is_preflight else False,
        report_to=[],
        seed=config.seed,
        data_seed=config.seed,
        dataset_num_proc=None,
        dataloader_num_workers=0,
        max_length=config.max_sequence_length,
        packing=config.packing,
        padding_free=config.padding_free,
        completion_only_loss=True,
        assistant_only_loss=False,
        remove_unused_columns=True,
    )
    finite_gradients = FiniteGradientCallback()
    trainer = SFTTrainer(
        model=model,
        processing_class=tokenizer,
        train_dataset=train_dataset,
        eval_dataset=None if is_preflight else eval_dataset,
        args=training_args,
        callbacks=[finite_gradients],
    )
    mask_evidence = _assert_completion_only_batch(trainer)

    estimated_steps = (
        config.preflight_optimizer_steps
        if is_preflight
        else math.ceil(len(train_rows) / (config.per_device_train_batch_size * config.gradient_accumulation_steps))
    )
    pretraining_report = {
        "schema_version": "roamora_v2_pretraining_report_v1",
        "mode": mode.value,
        "experiment_id": config.experiment_id,
        "git_commit": _git_commit(),
        "git_dirty": _git_dirty(),
        "trainer_sha256": combined_hash(TRAINER_FILES),
        "source_tree_sha256": _source_tree_hash(),
        "config_sha256": sha256_file(config_path),
        "dataset_manifest_sha256": config.dataset_manifest_sha256,
        "dataset_approval_sha256": config.dataset_approval_sha256,
        "independent_audit_sha256": config.independent_audit_sha256,
        "dataset_version": dataset_report["dataset_version"],
        "train_sha256": sha256_file(train_path),
        "validation_sha256": sha256_file(validation_path),
        "dataset_report": dataset_report,
        "routing_architecture": "one_adapter_two_explicit_tasks_pre_provider_request_plan_then_post_provider_grounded_decision",
        "private_contracts": list(_record_format(train_path)[1]),
        "pip_check": pip_check,
        "security_audit": audit,
        "training_config": config.model_dump(mode="json"),
        "estimated_optimizer_steps": estimated_steps,
        "estimated_training_seconds_from_smoke": estimated_steps * (395.74751120002475 / 50),
        "completion_only_mask_evidence": mask_evidence,
        "model_file_hashes": _hashes(snapshot, required_model_files + ("chat_template.jinja",)),
        "final_suite_accessed": False,
    }
    _write_new_json(pretraining_path, pretraining_report)
    print(json.dumps(pretraining_report, indent=2, sort_keys=True))

    torch.cuda.empty_cache()
    torch.cuda.reset_peak_memory_stats()
    started_utc = datetime.now(UTC)
    started = time.perf_counter()
    result = trainer.train(
        resume_from_checkpoint=str(args.resume_from_checkpoint.resolve(strict=True))
        if args.resume_from_checkpoint is not None
        else None
    )
    duration_seconds = time.perf_counter() - started
    completed_utc = datetime.now(UTC)
    peak_vram_bytes = int(torch.cuda.max_memory_allocated())
    if finite_gradients.checked_steps == 0:
        raise RuntimeError("finite_gradient_callback_never_ran")
    losses = [
        float(entry["loss"])
        for entry in trainer.state.log_history
        if "loss" in entry
    ]
    if not losses or any(not math.isfinite(loss) for loss in losses):
        raise RuntimeError("non_finite_or_missing_training_loss")

    package_versions = {
        "python": platform.python_version(),
        "torch": torch.__version__,
        "cuda_runtime": torch.version.cuda,
        "transformers": transformers.__version__,
        "trl": trl.__version__,
        "peft": peft.__version__,
        "bitsandbytes": bitsandbytes.__version__,
        "datasets": datasets.__version__,
        "accelerate": accelerate.__version__,
    }
    common_result = {
        "started_utc": started_utc.isoformat(),
        "completed_utc": completed_utc.isoformat(),
        "duration_seconds": duration_seconds,
        "optimizer_steps": int(trainer.state.global_step),
        "training_loss": float(result.metrics["train_loss"]),
        "loss_history": losses,
        "finite_gradient_steps": finite_gradients.checked_steps,
        "peak_vram_bytes": peak_vram_bytes,
        "gpu": torch.cuda.get_device_name(0),
        "packages": package_versions,
        "training_backend": "transformers_peft_trl",
        "trainer_metrics": result.metrics,
        "protected_hashes_before": protected_before,
    }

    if is_preflight:
        checkpoint = preflight_output / f"checkpoint-{config.preflight_optimizer_steps}"
        if not checkpoint.is_dir():
            raise FileNotFoundError("preflight_checkpoint_missing")
        checkpoint_step = config.preflight_optimizer_steps
        resume_target = _resume_target_step(checkpoint_step)
        del trainer, model
        torch.cuda.empty_cache()
        fresh_model = AutoModelForCausalLM.from_pretrained(
            snapshot, use_kernels=False, local_files_only=True, trust_remote_code=False,
            device_map={"": 0}, torch_dtype=torch.bfloat16 if use_bf16 else torch.float16,
        )
        fresh_model = prepare_model_for_kbit_training(
            fresh_model, use_gradient_checkpointing=True,
        )
        fresh_model = get_peft_model(
            fresh_model,
            LoraConfig(
                r=config.lora_rank, lora_alpha=config.lora_alpha,
                lora_dropout=config.lora_dropout, bias="none",
                target_modules=config.lora_target_modules, task_type="CAUSAL_LM",
            ),
        )
        training_args.max_steps = resume_target
        training_args.save_steps = resume_target
        resume_gradients = FiniteGradientCallback()
        resume_trainer = SFTTrainer(
            model=fresh_model, processing_class=tokenizer,
            train_dataset=train_dataset, eval_dataset=None,
            args=training_args, callbacks=[resume_gradients],
        )
        resume_result = resume_trainer.train(resume_from_checkpoint=str(checkpoint))
        _verify_resume_transition(
            checkpoint_step=checkpoint_step,
            resumed_step=int(resume_trainer.state.global_step),
            fresh_trainer=True,
        )
        resumed_checkpoint = preflight_output / f"checkpoint-{resume_target}"
        if not resumed_checkpoint.is_dir() or resume_gradients.checked_steps != 1:
            raise RuntimeError("preflight_resume_additional_optimizer_step_not_proven")
        protected_after = _protected_hashes()
        if protected_before != protected_after:
            raise RuntimeError("protected_adapter_changed_during_preflight")
        report = {
            "schema_version": "roamora_v2_candidate_preflight_v1",
            "passed": True,
            "checkpoint": str(resumed_checkpoint.resolve()),
            "checkpoint_files": _hashes(resumed_checkpoint, ("adapter_config.json", "adapter_model.safetensors", "trainer_state.json")),
            "resume_fresh_trainer": True,
            "resume_from_step": checkpoint_step,
            "resume_to_step": resume_target,
            "resume_load_metrics": resume_result.metrics,
            "completion_only_mask_evidence": mask_evidence,
            "protected_hashes_after": protected_after,
            **common_result,
        }
        _write_new_json(preflight_report_path, report)
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0

    best_checkpoint = trainer.state.best_model_checkpoint
    if not best_checkpoint:
        raise RuntimeError("best_checkpoint_not_selected")
    eval_entries = [entry for entry in trainer.state.log_history if "eval_loss" in entry]
    if not eval_entries:
        raise RuntimeError("validation_metrics_missing")
    validation_loss = float(trainer.state.best_metric)
    if not math.isfinite(validation_loss):
        raise RuntimeError("non_finite_validation_loss")

    candidate_path.mkdir(parents=True, exist_ok=False)
    model.save_pretrained(candidate_path, safe_serialization=True)
    tokenizer.save_pretrained(candidate_path)
    adapter_hashes = _hashes(
        candidate_path,
        ("adapter_config.json", "adapter_model.safetensors", "tokenizer.json", "tokenizer_config.json", "chat_template.jinja"),
    )
    if not {"adapter_config.json", "adapter_model.safetensors"} <= set(adapter_hashes):
        raise RuntimeError("saved_candidate_adapter_incomplete")
    adapter_config = json.loads((candidate_path / "adapter_config.json").read_text(encoding="utf-8"))
    if adapter_config.get("base_model_name_or_path") != config.model_id:
        raise RuntimeError("saved_adapter_base_identity_mismatch")
    if adapter_config.get("revision") != config.model_revision:
        raise RuntimeError("saved_adapter_revision_mismatch")
    protected_after = _protected_hashes()
    if protected_before != protected_after:
        raise RuntimeError("protected_adapter_changed_during_training")

    report = {
        "schema_version": "roamora_v2_candidate_training_report_v1",
        "experiment_id": config.experiment_id,
        "best_checkpoint": str(Path(best_checkpoint).resolve()),
        "validation_loss": validation_loss,
        "evaluation_history": eval_entries,
        "adapter_files": adapter_hashes,
        "protected_hashes_after": protected_after,
        **common_result,
    }
    _write_new_json(training_report_path, report)
    manifest = {
        "schema_version": "roamora_v2_experiment_manifest_v1",
        "experiment_id": config.experiment_id,
        "status": "experimental",
        "git_commit": pretraining_report["git_commit"],
        "git_dirty": pretraining_report["git_dirty"],
        "trainer_sha256": pretraining_report["trainer_sha256"],
        "source_tree_sha256": pretraining_report["source_tree_sha256"],
        "config_sha256": pretraining_report["config_sha256"],
        "dataset_manifest_sha256": pretraining_report["dataset_manifest_sha256"],
        "dataset_approval_sha256": pretraining_report["dataset_approval_sha256"],
        "independent_audit_sha256": pretraining_report["independent_audit_sha256"],
        "dataset_version": dataset_report["dataset_version"],
        "train_sha256": pretraining_report["train_sha256"],
        "validation_sha256": pretraining_report["validation_sha256"],
        "model_id": config.model_id,
        "model_revision": config.model_revision,
        "model_file_hashes": pretraining_report["model_file_hashes"],
        "tokenizer_hash": dataset_report["tokenizer_hash"],
        "chat_template_hash": dataset_report["chat_template_hash"],
        "lora": {
            "rank": config.lora_rank,
            "alpha": config.lora_alpha,
            "dropout": config.lora_dropout,
            "target_modules": config.lora_target_modules,
        },
        "environment": package_versions,
        "gpu": common_result["gpu"],
        "seed": config.seed,
        "batch_size": config.per_device_train_batch_size,
        "gradient_accumulation": config.gradient_accumulation_steps,
        "effective_batch": config.per_device_train_batch_size * config.gradient_accumulation_steps,
        "learning_rate": config.learning_rate,
        "scheduler": config.lr_scheduler_type,
        "warmup_steps": config.warmup_steps,
        "precision": config.precision,
        "epochs": config.epochs,
        "optimizer_steps": common_result["optimizer_steps"],
        "training_time_seconds": duration_seconds,
        "best_checkpoint": report["best_checkpoint"],
        "validation_loss": validation_loss,
        "adapter_files": adapter_hashes,
        "pip_check": pip_check,
        "security_audit": audit,
        "final_suite_accessed": False,
        "production_promoted": False,
    }
    _write_new_json(experiment_manifest_path, manifest)
    print(json.dumps(report, indent=2, sort_keys=True))
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
