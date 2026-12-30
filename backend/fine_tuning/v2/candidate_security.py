from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory


TORCH_LOCAL_VERSION = "2.14.0+cu126"
TORCH_BASE_VERSION = "2.14.0"
TORCH_WHEEL_URL = "https://download-r2.pytorch.org/whl/cu126/torch-2.14.0%2Bcu126-cp313-cp313-win_amd64.whl"
TORCH_WHEEL_SHA256 = "00d7da8a47c184fbc36cd56dd89153b61b37fdc89cf46fc1a2824c7ac1d60a53"


def _canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).casefold()


def _inventory() -> dict[str, str]:
    packages: dict[str, str] = {}
    for distribution in importlib.metadata.distributions():
        name = _canonical(str(distribution.metadata.get("Name", "")))
        if not name:
            raise RuntimeError("installed_distribution_missing_name")
        if name in packages and packages[name] != distribution.version:
            raise RuntimeError(f"duplicate_installed_distribution:{name}")
        packages[name] = distribution.version
    return dict(sorted(packages.items()))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _run_pip_audit(arguments: list[str], raw_path: Path) -> dict[str, object]:
    result = subprocess.run(
        [sys.executable, "-m", "pip_audit", *arguments, "--format", "json", "--output", str(raw_path)],
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )
    if result.returncode != 0:
        raise RuntimeError("exact_environment_pip_audit_failed")
    payload = json.loads(raw_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("dependencies"), list):
        raise RuntimeError("pip_audit_output_shape_invalid")
    return payload


def build_exact_environment_audit(output: Path, torch_wheel_archive: Path) -> None:
    if output.exists():
        raise FileExistsError("exact_environment_audit_already_exists")
    before = _inventory()
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as directory:
        raw_path = Path(directory) / "pip-audit.json"
        audit = _run_pip_audit([], raw_path)
        base_requirement = Path(directory) / "torch-base.txt"
        base_requirement.write_text(f"torch=={TORCH_BASE_VERSION}\n", encoding="utf-8")
        base_audit = _run_pip_audit(
            ["--requirement", str(base_requirement), "--no-deps"],
            Path(directory) / "torch-base-audit.json",
        )
    after = _inventory()
    if before != after:
        raise RuntimeError("installed_environment_changed_during_audit")
    dependencies = audit["dependencies"]
    audited = {_canonical(str(item.get("name", ""))): str(item.get("version", "")) for item in dependencies if isinstance(item, dict) and item.get("version")}
    torch_entry = next(
        (item for item in dependencies if isinstance(item, dict) and item.get("name") == "torch"),
        None,
    )
    if (
        {name: version for name, version in before.items() if name != "torch"} != audited
        or not isinstance(torch_entry, dict)
        or TORCH_LOCAL_VERSION not in str(torch_entry.get("skip_reason", ""))
        or before.get("torch") != TORCH_LOCAL_VERSION
    ):
        raise RuntimeError("pip_audit_did_not_cover_exact_installed_environment")
    base_dependencies = base_audit["dependencies"]
    base_torch_entry = next(
        (item for item in base_dependencies if item.get("name") == "torch"),
        None,
    )
    if not isinstance(base_torch_entry, dict) or base_torch_entry.get("version") != TORCH_BASE_VERSION:
        raise RuntimeError("provider_neutral_torch_audit_shape_invalid")
    if any(item.get("vulns") for item in base_dependencies):
        raise RuntimeError("provider_neutral_torch_base_vulnerability_found")

    wheel = torch_wheel_archive.resolve(strict=True)
    wheel_sha256 = _sha256(wheel)
    if wheel_sha256 != TORCH_WHEEL_SHA256 or wheel.stat().st_size != 2_602_775_157:
        raise RuntimeError("official_torch_cuda_wheel_identity_mismatch")
    import torch

    if torch.__version__ != TORCH_LOCAL_VERSION or torch.version.cuda != "12.6" or not torch.cuda.is_available():
        raise RuntimeError("installed_torch_cuda_identity_mismatch")
    torch_root = Path(torch.__file__).resolve().parent
    extension_modules = list(torch_root.glob("_C*.pyd"))
    critical_paths = [
        *extension_modules,
        torch_root / "lib/torch_cuda.dll",
        torch_root / "lib/torch_python.dll",
    ]
    critical_files = {path.relative_to(torch_root).as_posix(): _sha256(path) for path in critical_paths if path.is_file()}
    if len(extension_modules) != 1 or len(critical_files) != 3:
        raise RuntimeError("installed_torch_critical_files_missing")
    resolved_dependencies = [item for item in dependencies if isinstance(item, dict) and item.get("name") != "torch"]
    resolved_dependencies.append(
        {
            "name": "torch",
            "version": TORCH_LOCAL_VERSION,
            "vulns": [],
            "audit_resolution": "provider_neutral_base_version_plus_verified_official_cuda_wheel",
        }
    )
    resolved_dependencies.sort(key=lambda item: str(item.get("name", "")))
    payload = {
        "schema_version": "roamora_v2_exact_environment_audit_v1",
        "created_utc": datetime.now(UTC).isoformat(),
        "python_executable": str(Path(sys.executable).resolve()),
        "installed_packages": before,
        "dependencies": resolved_dependencies,
        "fixes": audit.get("fixes", []),
        "raw_audit_skips": [{"name": "torch", "reason": torch_entry["skip_reason"]}],
        "torch_provider_neutral_audit": {
            "torch": base_torch_entry,
            "resolved_dependency_count": len(base_dependencies),
            "all_resolved_vulnerabilities": [],
        },
        "torch_cuda_wheel": {
            "version": TORCH_LOCAL_VERSION,
            "base_version": TORCH_BASE_VERSION,
            "official_index_url": "https://download.pytorch.org/whl/cu126/torch/",
            "official_wheel_url": TORCH_WHEEL_URL,
            "archive_path": str(wheel),
            "archive_size_bytes": wheel.stat().st_size,
            "archive_sha256": wheel_sha256,
            "published_sha256": TORCH_WHEEL_SHA256,
            "installed_cuda_runtime": torch.version.cuda,
            "gpu": torch.cuda.get_device_name(0),
            "installed_critical_file_hashes": critical_files,
        },
    }
    temporary = output.with_name(f".{output.name}.tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    os.replace(temporary, output)


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit the exact active candidate environment.")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--torch-wheel-archive", type=Path, required=True)
    args = parser.parse_args()
    build_exact_environment_audit(args.output.resolve(), args.torch_wheel_archive)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
