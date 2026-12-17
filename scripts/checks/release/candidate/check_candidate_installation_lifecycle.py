"""将实际候选原生验收绑定到 Verify 冻结输入与输出附件。"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Mapping

from scripts.checks.release.source import (
    check_synthetic_release_lifecycle as process_runtime,
)
from scripts.environment.configuration.verification_environment import (
    MAX_REQUEST_BYTES,
    read_candidate_request_bytes,
)
from scripts.verification.execution.check_runner import (
    CANDIDATE_REQUEST_INPUT,
    CANDIDATE_RUNTIME_CHECK_IDS,
    decode_child_request,
    fingerprint_json,
)

from ops.release.integrity.candidate_runtime_result_contract import PHASE_IDS
from scripts.checks.release.source import candidate_runtime

REQUEST_ENV = "LEXIFLOW_CANDIDATE_RUNTIME_REQUEST"
ENDPOINT_ENV = candidate_runtime.ENDPOINT_ENV
ConsumerError = process_runtime.ConsumerError


def _equal(left: Any, right: Any) -> bool:
    return fingerprint_json(left) == fingerprint_json(right)


def _read_request(environ: Mapping[str, str]) -> tuple[dict[str, Any], str]:
    locator = environ.get(REQUEST_ENV, "")
    if not locator:
        raise ConsumerError("BLOCKED", "candidate-runtime-request-unavailable")
    try:
        raw = read_candidate_request_bytes(locator)
    except (OSError, ValueError):
        raise ConsumerError("FAIL", "candidate-runtime-request-invalid") from None
    if len(raw) > MAX_REQUEST_BYTES:
        raise ConsumerError("FAIL", "candidate-runtime-request-invalid")
    request = candidate_runtime.decode_json(raw)
    candidate_runtime.validate_request(request)
    return request, hashlib.sha256(raw).hexdigest()


def _check_snapshot(root: Path, envelope: Mapping[str, Any]) -> None:
    """从唯一声明重派生操作，在执行前后核对全部冻结输入。"""
    try:
        if envelope.get("check_id") not in CANDIDATE_RUNTIME_CHECK_IDS:
            raise ValueError("verify-context-invalid")
        decode_child_request(root, envelope)
    except (KeyError, ValueError, TypeError) as exc:
        reason = (
            "verify-snapshot-mismatch"
            if str(exc) == "verify-snapshot-mismatch"
            else "verify-context-invalid"
        )
        raise ConsumerError("FAIL", reason) from None


def run_consumer(
    root: Path, envelope: Mapping[str, Any], environ: Mapping[str, str]
) -> dict[str, Any]:
    """只运行固定 Node 候选入口，结束前再次核对冻结输入和请求字节。"""
    _check_snapshot(root, envelope)
    request, request_sha = _read_request(environ)
    frozen = [
        row["sha256"]
        for row in envelope["snapshot"]["files"]
        if row["locator"] == CANDIDATE_REQUEST_INPUT
    ]
    if frozen != [request_sha]:
        raise ConsumerError("FAIL", "candidate-runtime-request-drift")
    env = {
        key: environ[key]
        for key in ("PATH", "LANG", "LC_ALL", "TMPDIR", ENDPOINT_ENV)
        if key in environ
    }
    env["HOME"] = str(Path.home())
    result = candidate_runtime.run_candidate(root, request, env, 2100)
    _check_snapshot(root, envelope)
    after, after_sha = _read_request(environ)
    if request_sha != after_sha or not _equal(request, after):
        raise ConsumerError("FAIL", "candidate-runtime-request-drift")
    passed = result["status"] == "PASS"
    return {
        "status": result["status"],
        "reason": "" if passed else "candidate-runtime-not-passed",
        "checks_run": len(PHASE_IDS) if passed else 0,
        "failures": int(result["status"] == "FAIL"),
        "errors": 0,
        "skipped": 0,
        "run_id": envelope["run_id"],
        "check_id": envelope["check_id"],
        "verify_input_fingerprint": envelope["snapshot"]["fingerprint"],
        "request_sha256": request_sha,
        "runtime": result,
    }


def main() -> int:
    """消费父进程 envelope，仅输出带关联字段的标准 Check JSON。"""
    envelope = None
    try:
        envelope = process_runtime._read_envelope(
            sys.stdin, check_ids=CANDIDATE_RUNTIME_CHECK_IDS
        )
        result = run_consumer(Path(__file__).resolve().parents[4], envelope, os.environ)
    except Exception as error:  # 错误消息可能含本机路径，不写入公开附件。
        known = isinstance(error, ConsumerError)
        status = error.status if known else "FAIL"
        result = {
            "status": status,
            "reason": error.reason if known else "candidate-runtime-consumer-failed",
            "checks_run": 0,
            "failures": int(status == "FAIL"),
            "errors": 0,
            "skipped": 0,
        }
        if envelope is not None:
            result.update(
                run_id=envelope["run_id"],
                check_id=envelope["check_id"],
                verify_input_fingerprint=envelope["snapshot"]["fingerprint"],
            )
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
