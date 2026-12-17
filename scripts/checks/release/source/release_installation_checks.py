"""单 runtime-image 合成候选生命周期消费者。"""

from __future__ import annotations

import hashlib
import os
import pwd
import re
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ops.release.integrity.candidate_runtime_result_contract import PHASE_IDS
from scripts.checks.release.source import candidate_runtime
from scripts.checks.release.source.check_synthetic_release_lifecycle import (
    ConsumerError,
    PinnedEngine,
)
from scripts.checks.release.source.release_test_artifact_builder import _read_regular


def _host_home() -> str:
    # Check 内核不继承 HOME；从真实 OS uid 派生 Podman 宿主配置目录。
    try:
        value = pwd.getpwuid(os.getuid()).pw_dir
        if isinstance(value, str) and Path(value).is_absolute():
            home = Path(value).resolve(strict=True)
            if home.is_dir():
                return str(home)
    except (KeyError, OSError, RuntimeError):
        pass
    raise ConsumerError("FAIL", "host-home-invalid")


def _marker(scratch: Path, target: dict, evidence: Mapping[str, Any]) -> dict:
    directory = Path(target["candidateDirectory"])
    parent = scratch / "synthetic-releases"
    marker_path = directory / "candidate.json"
    if (
        not directory.is_absolute()
        or directory.is_symlink()
        or not directory.is_dir()
        or parent.is_symlink()
        or directory.parent != parent
        or directory.resolve().parent != parent.resolve()
        or marker_path.is_symlink()
        or not marker_path.is_file()
    ):
        raise ConsumerError("FAIL", "release-candidate-path-invalid")
    raw = _read_regular(marker_path, 2_000_000)
    if hashlib.sha256(raw).hexdigest() != target.get("candidateSha256"):
        raise ConsumerError("FAIL", "release-candidate-hash-mismatch")
    marker = candidate_runtime.decode_json(raw)
    if (
        not isinstance(marker, dict)
        or marker.get("sourceCommit") != evidence["sourceCommit"]
        or marker.get("softwareVersion") != evidence["softwareVersion"]
        or marker.get("kind") != "lexiflow-release-candidate"
        or not isinstance(marker.get("buildIdentity"), dict)
        or marker["buildIdentity"].get("dirty") is not False
        or marker["buildIdentity"].get("sourceCommit") != evidence["sourceCommit"]
        or marker["buildIdentity"].get("softwareVersion") != evidence["softwareVersion"]
    ):
        raise ConsumerError("FAIL", "release-candidate-source-mismatch")
    return marker


def _check_identity(value: dict, marker: dict) -> None:
    target = value["target"]
    if target["buildIdentity"] != marker["buildIdentity"] or target[
        "manifestSha256"
    ] != marker.get("manifestSha256"):
        raise ConsumerError("FAIL", "release-candidate-source-mismatch")


def _check_dataset(value: dict, dataset: dict, sql_version: str) -> None:
    phase = next(item for item in value["phases"] if item["id"] == "target-clean-init")
    expected = {
        "releaseId": "synthetic-" + dataset["sha256"],
        "preparationId": "synthetic-"
        + hashlib.sha256(b"lexiflow.deterministic-preparation.priority-v2").hexdigest(),
        "ruleId": "synthetic-no-model",
        "sqlVersion": sql_version,
        "sha256": dataset["sha256"],
    }
    if (
        phase["facts"]["publishedDatasetIdentity"] != expected
        or phase["facts"]["apiIdentity"]["datasetVersion"] != dataset["version"]
    ):
        raise ConsumerError("FAIL", "candidate-published-dataset-mismatch")


def _summary(generation: int, value: dict) -> dict:
    """失败附件只保留固定阶段、安全错误码和可核实的清理事实。"""
    phases = value.get("phases")
    failure = value.get("failure")
    code = failure.get("code") if isinstance(failure, dict) else None
    cleanup = value.get("cleanup")
    settled = (
        isinstance(cleanup, dict)
        and cleanup.get("status") == "PASS"
        and cleanup.get("settled") is True
        and cleanup.get("ownedResourcesRemoved") is True
    )
    phase = (
        next(
            (
                p["id"]
                for p in phases
                if isinstance(p, dict)
                and p.get("id") in PHASE_IDS
                and p.get("status") in ("FAIL", "BLOCKED")
            ),
            "preflight",
        )
        if isinstance(phases, list)
        else "preflight"
    )
    passed = value["status"] == "PASS"
    return {
        "generation": generation,
        "status": value["status"],
        "phase": "binding-recheck" if passed else phase,
        "code": None
        if passed
        else (
            code
            if isinstance(code, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{2,80}", code)
            else "RUNTIME_FAILURE"
        ),
        "cleanup": "PASS" if settled else "BLOCKED",
    }


def execute_lifecycle(
    scratch: Path,
    evidence: Mapping[str, Any],
    binding: PinnedEngine,
    environ: Mapping[str, str],
    *,
    fixture_root: Path,
) -> dict[str, Any]:
    """在冻结源码中用同一引擎逐代核对安装和清理结果。"""
    candidates = evidence.get("releaseCandidates")
    datasets = evidence.get("datasetRecords")
    if (
        not isinstance(candidates, list)
        or len(candidates) != 2
        or not isinstance(datasets, list)
        or len(datasets) != 2
    ):
        raise ConsumerError("FAIL", "release-candidate-not-assembled")
    if (
        datasets[0].get("sha256") == datasets[1].get("sha256")
        or datasets[0].get("version") == datasets[1].get("version")
        or candidates[0].get("candidateSha256") == candidates[1].get("candidateSha256")
        or candidates[0].get("candidateDirectory")
        == candidates[1].get("candidateDirectory")
    ):
        raise ConsumerError("FAIL", "synthetic-generations-not-distinct")
    checker = fixture_root / candidate_runtime.CHECKER
    if checker.is_symlink() or not checker.is_file():
        raise ConsumerError("FAIL", "candidate-lifecycle-check-missing")
    env = {
        "PATH": environ.get("PATH", os.defpath),
        "HOME": _host_home(),
        "LC_ALL": "C",
        "LANG": "C",
        "TZ": "UTC",
        candidate_runtime.ENDPOINT_ENV: binding.endpoint,
    }
    results = []
    summaries = []
    deadline = time.monotonic() + 1100
    for i, (target, dataset) in enumerate(zip(candidates, datasets, strict=True), 1):
        summary = {"generation": i, "phase": "preflight", "cleanup": "NOT_RUN"}
        summaries.append(summary)
        try:
            marker = _marker(scratch, target, evidence)
            binding.recheck()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ConsumerError("BLOCKED", "candidate-runtime-lifecycle-timeout")
            request = {"target": target, "podmanBindingSha256": binding.digest}
            summary.update(phase="candidate-runtime", cleanup="BLOCKED")
            try:
                value = candidate_runtime.run_candidate(
                    fixture_root, request, env, remaining
                )
                summary.update(_summary(i, value))
            finally:
                binding.recheck()
            if value["status"] != "PASS":
                raise ConsumerError(
                    value["status"], "candidate-runtime-result-not-pass"
                )
            summary["phase"] = "candidate-verification"
            _check_identity(value, marker)
            summary["phase"] = "dataset-verification"
            _check_dataset(value, dataset, evidence["sqlVersion"])
            summary["phase"] = "final-cleanup"
            results.append(value)
        except ConsumerError as exc:
            if not summary.get("code"):
                summary.update(status=exc.status, code=exc.reason)
            exc.generations = summaries
            raise
    return {
        "platform": "linux/arm64",
        "generations": results,
        "lifecycleChecks": sum(len(item["phases"]) for item in results),
        "hostPortVerified": False,
        "realChromeVerified": False,
    }
