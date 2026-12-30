from __future__ import annotations

import hashlib
import importlib
import json
import os
from pathlib import Path

import pytest

from backend.fine_tuning.v2 import train


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def test_completion_only_mask_proves_prompt_is_ignored() -> None:
    evidence = train._completion_mask_counts([[-100, -100, 41, 42]])
    assert evidence == {
        "masked_prompt_tokens": 2,
        "supervised_completion_tokens": 2,
        "first_supervised_token_index": 2,
    }
    with pytest.raises(RuntimeError, match="prompt_token_unexpectedly_supervised"):
        train._completion_mask_counts([[41, 42]])


@pytest.mark.skipif(not Path("backend/fine_tuning/outputs/v2/runs/run-002").is_dir(), reason="run-002 is local only")
def test_candidate_config_disables_padding_free_and_packing() -> None:
    config = train.TrainingConfig.model_validate_json(
        train.DEFAULT_CONFIG.read_text(encoding="utf-8")
    )
    assert config.padding_free is False
    assert config.packing is False
    assert config.experiment_id == "roamora-v2-run-002"
    assert len(config.dataset_approval_sha256) == 64
    assert len(config.independent_audit_sha256) == 64


def test_offline_environment_overrides_inherited_zero(monkeypatch) -> None:
    monkeypatch.setenv("HF_HUB_OFFLINE", "0")
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "0")
    importlib.reload(train)
    assert os.environ["HF_HUB_OFFLINE"] == "1"
    assert os.environ["TRANSFORMERS_OFFLINE"] == "1"


def test_dataset_and_model_artifact_tampering_is_rejected(tmp_path: Path) -> None:
    artifact = tmp_path / "train.jsonl"
    artifact.write_bytes(b"approved")
    expected = {"train.jsonl": _digest(b"approved")}
    train._verify_artifact_hashes(tmp_path, expected, "dataset_artifact_tampered")
    artifact.write_bytes(b"changed")
    with pytest.raises(RuntimeError, match="dataset_artifact_tampered"):
        train._verify_artifact_hashes(tmp_path, expected, "dataset_artifact_tampered")

    manifest = tmp_path / "manifest.json"
    manifest.write_bytes(b"manifest-one")
    train._verify_manifest_anchor(manifest, _digest(b"manifest-one"))
    manifest.write_bytes(b"manifest-two")
    with pytest.raises(RuntimeError, match="dataset_manifest_trusted_anchor_mismatch"):
        train._verify_manifest_anchor(manifest, _digest(b"manifest-one"))


def test_stale_security_audit_version_is_rejected(monkeypatch, tmp_path: Path) -> None:
    report = tmp_path / "audit.json"
    report.write_text(json.dumps({
        "schema_version": "roamora_v2_exact_environment_audit_v1",
        "installed_packages": {"transformers": "5.16.1"},
        "dependencies": [{"name": "transformers", "version": "5.16.1", "vulns": []}],
    }), encoding="utf-8")
    monkeypatch.setattr(train.importlib.metadata, "version", lambda name: "5.16.2")
    with pytest.raises(RuntimeError, match="security_audit_installed_environment_mismatch"):
        train._validate_audit(report)


def test_earlier_recorded_best_checkpoint_is_preserved(tmp_path: Path) -> None:
    trainer_output = tmp_path / "trainer"
    best = trainer_output / "checkpoint-8"
    latest = trainer_output / "checkpoint-16"
    best.mkdir(parents=True)
    latest.mkdir()
    resolved = train._resolve_best_checkpoint(
        {"best_model_checkpoint": str(best)}, trainer_output
    )
    assert resolved == best.resolve()
    assert resolved != latest.resolve()


def test_resume_contract_requires_fresh_n_to_n_plus_one_transition() -> None:
    train._verify_resume_transition(
        checkpoint_step=8, resumed_step=9, fresh_trainer=True
    )
    with pytest.raises(RuntimeError, match="resume_must_use_fresh_trainer"):
        train._verify_resume_transition(
            checkpoint_step=8, resumed_step=8, fresh_trainer=True
        )
    with pytest.raises(RuntimeError, match="resume_must_use_fresh_trainer"):
        train._verify_resume_transition(
            checkpoint_step=8, resumed_step=9, fresh_trainer=False
        )
