"""本机 Formal 的 Codex 来源核验与原生工单边界。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from scripts.agents.identity.multica_handoff import in_multica_task


class AuthorityError(ValueError):
    """正式证据签发者的可信来源身份不可用或不匹配。"""

    def __init__(self, code: str, detail: str, *, status: str = "FAIL"):
        self.code, self.detail, self.status = code, detail, status
        super().__init__(f"{code}: {detail}")


def reject_multica_code_gate(release: bool, error_type: type[ValueError]) -> None:
    """Multica 工单通过原生 handoff 入口处理，正式发行沿专用 Gate。"""
    if not release and in_multica_task():
        error = error_type(
            "multica-native-handoff-required",
            "普通 Multica 工单使用 python3 -m scripts.acceptance handoff",
        )
        error.status = "BLOCKED"
        raise error


def discover_authority(
    execution_target: Path, error_type: type[ValueError] = AuthorityError
) -> dict[str, Any]:
    """从本机实际 Codex 会话获取 Formal 签发身份和来源。"""
    from scripts.agents.identity.codex_actor_identity import CodexRuntimeError, discover

    try:
        runtime = discover(execution_target)
    except CodexRuntimeError as exc:
        error = error_type(exc.code, str(exc))
        error.status = exc.status
        raise error from None
    return {"identity": runtime.context, "proof": runtime.proof}


def verify_authority(
    execution_target: Path, record: dict[str, Any], identity_key: str
) -> str | None:
    """本机 Formal 消费实际原生来源，记录自身的文字声明不构成证据。"""
    from scripts.agents.identity.codex_actor_identity import (
        CodexRuntimeError,
        verify_proof,
    )

    identity = record.get(identity_key)
    proof = record.get("runtime_proof")
    if (
        not isinstance(identity, dict)
        or set(identity) != {"actor_id", "session_id", "parent_session_id", "client"}
        or any(not isinstance(value, str) or not value for value in identity.values())
        or not isinstance(proof, dict)
    ):
        return f"{identity_key}-authority-invalid"
    try:
        verify_proof(execution_target, proof, identity)
    except CodexRuntimeError as exc:
        return f"{identity_key}-source-{exc.code}"
    return None
