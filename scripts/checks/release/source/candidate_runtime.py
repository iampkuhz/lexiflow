"""实际候选和合成安装共用的固定 Node 请求、环境与结果边界。"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Mapping

from ops.release.host_resources import release_docker_preflight
from ops.release.integrity.candidate_runtime_result_contract import (
    RuntimeContractError,
    validate_runtime_result,
)
from scripts.checks.release.source import (
    check_synthetic_release_lifecycle as process_runtime,
)

ENDPOINT_ENV = "LEXIFLOW_RELEASE_ARM64_DOCKER_HOST"
CHECKER = "ops/podman/candidates/check-podman-candidate-lifecycle.mjs"
ConsumerError = process_runtime.ConsumerError


def decode_json(raw: bytes) -> Any:
    """拒绝重复字段、非标准数字和损坏的 UTF-8。"""
    try:
        return json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=process_runtime._pairs,
            parse_constant=process_runtime._reject_constant,
        )
    except (ValueError, UnicodeDecodeError):
        raise ConsumerError("FAIL", "candidate-runtime-json-invalid") from None


def _sha(value: Any) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"[a-f0-9]{64}", value))


def validate_request(request: Any) -> None:
    """只接受带原生绑定、规范候选路径和摘要的精确请求。"""
    if (
        not isinstance(request, dict)
        or set(request) != {"target", "podmanBindingSha256"}
        or not _sha(request["podmanBindingSha256"])
    ):
        raise ConsumerError("FAIL", "candidate-runtime-request-invalid")
    value = request["target"]
    if (
        not isinstance(value, dict)
        or set(value) != {"candidateDirectory", "candidateSha256"}
        or not isinstance(value["candidateDirectory"], str)
        or not Path(value["candidateDirectory"]).is_absolute()
        or os.path.normpath(value["candidateDirectory"]) != value["candidateDirectory"]
        or value["candidateDirectory"].startswith("//")
        or any(
            ord(char) < 32 or ord(char) == 127 for char in value["candidateDirectory"]
        )
        or not _sha(value["candidateSha256"])
    ):
        raise ConsumerError("FAIL", "candidate-runtime-request-invalid")


def validate_result(value: Any, request: Mapping[str, Any]) -> None:
    """核验共享完整事实，再独立绑定本次原始请求的候选摘要。"""
    try:
        validate_runtime_result(value)
    except RuntimeContractError as exc:
        raise ConsumerError("FAIL", str(exc)) from None
    if (
        value["status"] == "PASS"
        and value["target"]["candidateSha256"] != request["target"]["candidateSha256"]
    ):
        raise ConsumerError("FAIL", "candidate-runtime-binding-invalid")


def read_binding(endpoint: str) -> str:
    """只信任本次从规范 socket 及原生 Podman API 读取的身份。"""
    try:
        return release_docker_preflight.candidate_podman_binding(endpoint)
    except (OSError, ValueError):
        raise ConsumerError("FAIL", "candidate-runtime-binding-unavailable") from None


def check_binding(endpoint: str, expected: str) -> None:
    """与首次冻结的摘要比较，禁止就地接受替换后的引擎。"""
    if not _sha(expected) or read_binding(endpoint) != expected:
        raise ConsumerError("FAIL", "candidate-runtime-binding-invalid")


def run_candidate(
    root: Path, request: dict[str, Any], environ: Mapping[str, str], timeout: float
) -> dict[str, Any]:
    """只运行固定入口，传递最小环境并在执行前后验证同一引擎。"""
    validate_request(request)
    endpoint = environ.get(ENDPOINT_ENV)
    if not endpoint:
        raise ConsumerError("BLOCKED", "candidate-runtime-endpoint-unavailable")
    env = {
        key: environ[key]
        for key in ("PATH", "LANG", "LC_ALL", "TMPDIR", "TZ", "HOME", ENDPOINT_ENV)
        if key in environ
    }
    python = shutil.which("python3", path=env.get("PATH", ""))
    if not python or not os.path.samefile(python, sys.executable):
        raise ConsumerError("BLOCKED", "candidate-runtime-python-mismatch")
    digest = request["podmanBindingSha256"]
    with tempfile.TemporaryFile() as stream:
        stream.write(json.dumps(request, separators=(",", ":")).encode())
        stream.seek(0)
        check_binding(endpoint, digest)
        try:
            stdout, _ = process_runtime._run_bounded(
                ["node", CHECKER], root, env, timeout, input_stream=stream
            )
        finally:
            check_binding(endpoint, digest)
    result = decode_json(stdout)
    validate_result(result, request)
    return result
