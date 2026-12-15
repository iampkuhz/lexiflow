"""独立 Review 仅消费不可变的冻结证据，不执行交付命令或重做 validation。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from scripts.acceptance.evidence.acceptance_actor_identity import (
    discover_authority,
    verify_authority,
)
from scripts.acceptance.evidence.acceptance_record_store import (
    RecordError,
    content_hash,
    delivery_gate_locator,
    list_layer,
    load_layer,
    load_submission,
    publish_json,
)
from scripts.acceptance.evidence.implementation_run_evidence import (
    ProducerError,
    producer_identity,
)
from scripts.acceptance.task_definition.task_acceptance_plan import (
    review_required,
    verify_validation_evidence,
)


class ReviewError(ValueError):
    """独立审查的意见或冻结证据不可信时返回拒绝原因。"""

    def __init__(self, code: str, detail: str) -> None:
        self.code, self.detail = code, detail
        super().__init__(f"{code}: {detail}")


def _discover_runtime(repo: Path) -> dict[str, Any]:
    return discover_authority(repo, ReviewError, role="reviewer_identity")


def _load_submission(repo: Path, submission_id: str) -> dict[str, Any]:
    try:
        return load_submission(repo, submission_id)
    except RecordError as exc:
        raise ReviewError(exc.code, exc.detail) from None


def _load_validation(repo: Path, validation_id: str) -> dict[str, Any]:
    try:
        return load_layer(repo, "validations", validation_id)
    except RecordError as exc:
        raise ReviewError(exc.code, exc.detail) from None


def _verify_independence(
    submission: dict[str, Any], validation: dict[str, Any], runtime: dict[str, Any]
) -> None:
    try:
        implementation_identity = producer_identity(submission)
    except ProducerError as exc:
        raise ReviewError(exc.code, exc.detail) from None
    reviewer = {
        runtime["identity"].get("actor_id"),
        runtime["identity"].get("agent_id"),
    } - {None, ""}
    if not reviewer:
        raise ReviewError("reviewer-identity-invalid", "native actor is missing")
    subjects = (
        (
            "submitter",
            submission.get("submitter_identity", {}),
            "self-review-forbidden",
        ),
        (
            "producer",
            implementation_identity,
            "self-review-forbidden",
        ),
        (
            "validator",
            validation.get("validator_identity", {}),
            "reviewer-not-independent",
        ),
    )
    for label, identity, code in subjects:
        values = {
            identity.get("actor_id"),
            identity.get("agent_id"),
        } - {None, ""}
        if not values:
            raise ReviewError(f"{label}-identity-invalid", label)
        if reviewer.intersection(values):
            raise ReviewError(code, f"reviewer identity overlaps {label}")


def _verify_validation(
    submission: dict[str, Any], validation: dict[str, Any], repo: Path
) -> None:
    if validation.get("submission_id") != submission.get(
        "submission_id"
    ) or validation.get("submission_content_hash") != submission.get("content_hash"):
        raise ReviewError(
            "validation-submission-mismatch",
            "validation is not bound to this submission",
        )
    if validation.get("frozen_input_fingerprint") != submission.get(
        "verification_freeze", {}
    ).get("input_fingerprint"):
        raise ReviewError(
            "input-drift", "validation frozen input does not match submission"
        )
    authority_error = verify_authority(repo, validation, "validator_identity")
    if authority_error:
        raise ReviewError(authority_error, "validator")
    if validation.get("result") != "PASS":
        raise ReviewError("validation-not-pass", str(validation.get("result")))
    descriptor = validation.get("verification_report")
    if not isinstance(descriptor, dict):
        raise ReviewError("validation-evidence-missing", "report descriptor missing")
    try:
        verify_validation_evidence(
            repo, submission, validation, validator_authority_verified=True
        )
    except (KeyError, RecordError) as exc:
        raise ReviewError(
            getattr(exc, "code", "validation-evidence-invalid"),
            getattr(exc, "detail", "report"),
        ) from None


def _findings(findings: Any) -> list[dict[str, Any]]:
    if not isinstance(findings, list) or not findings:
        raise ReviewError("evidence-incomplete", "explicit findings are required")
    ids: set[str] = set()
    for index, finding in enumerate(findings):
        if not isinstance(finding, dict) or set(finding) != {
            "finding_id",
            "severity",
            "code",
            "evidence",
        }:
            raise ReviewError("evidence-incomplete", f"finding[{index}] schema")
        finding_id, severity, code, evidence = (
            finding["finding_id"],
            finding["severity"],
            finding["code"],
            finding["evidence"],
        )
        if (
            not isinstance(finding_id, str)
            or not finding_id
            or finding_id in ids
            or severity not in {"PASS", "BLOCKED", "FAIL"}
            or not isinstance(code, str)
            or not code
        ):
            raise ReviewError("evidence-incomplete", f"finding[{index}] fields")
        if (
            not isinstance(evidence, list)
            or not evidence
            or not all(
                isinstance(item, dict)
                and isinstance(item.get("detail"), str)
                and item["detail"]
                for item in evidence
            )
        ):
            raise ReviewError("evidence-incomplete", f"finding[{index}] evidence")
        ids.add(finding_id)
    return findings


def _finding_result(findings: list[dict[str, Any]]) -> str:
    severities = {item["severity"] for item in findings}
    return (
        "FAIL"
        if "FAIL" in severities
        else "BLOCKED"
        if "BLOCKED" in severities
        else "PASS"
    )


def review(
    root: str | Path,
    *,
    validation_id: str,
    findings: list[dict[str, Any]],
) -> dict[str, Any]:
    """记录明确的独立审阅意见。从精确 validation 派生冻结 submission，身份由本机 runtime 发现；只发布 review 记录，不运行检查命令。"""
    repo = Path(root).resolve()
    validation = _load_validation(repo, validation_id)
    submission_id = validation["submission_id"]
    submission = _load_submission(repo, submission_id)
    from scripts.acceptance.task_operations.run_independent_task_validation import (
        ValidationError,
        _verify_frozen,
    )

    try:
        _verify_frozen(repo, submission)
    except (ValidationError, KeyError, TypeError, ValueError, OSError) as exc:
        raise ReviewError(
            getattr(exc, "code", "submission-not-current"), str(exc)
        ) from None
    if not review_required(submission):
        raise ReviewError(
            "review-not-required", "risk plan does not authorize a review receipt"
        )
    runtime = _discover_runtime(repo)
    _verify_independence(submission, validation, runtime)
    _verify_validation(submission, validation, repo)
    reviewed_findings = _findings(findings)
    decision = _finding_result(reviewed_findings)
    try:
        if list_layer(repo, "reviews", "validation_id", validation_id):
            raise ReviewError("review-already-published", validation_id)
    except RecordError as exc:
        raise ReviewError(exc.code, exc.detail) from None
    review_id = str(uuid.uuid4())
    record = {
        "schema_version": "lexiflow.delivery-gate-review.v5",
        "review_id": review_id,
        "submission_id": submission_id,
        "validation_id": validation_id,
        "submission_content_hash": submission["content_hash"],
        "validation_content_hash": validation["content_hash"],
        "reviewer_identity": runtime["identity"],
        "runtime_proof": runtime["proof"],
        "authority": runtime["authority"],
        "findings": reviewed_findings,
        "result": decision,
        "created_at": datetime.now(UTC)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z"),
        "delivery_rerun": False,
    }
    try:
        published = publish_json(
            repo, delivery_gate_locator("reviews", review_id), record
        )
    except RecordError as exc:
        raise ReviewError(exc.code, exc.detail) from None
    return {
        "review_id": review_id,
        "submission_id": submission_id,
        "validation_id": validation_id,
        "result": decision,
        "content_hash": content_hash(record),
        "record_sha256": published["sha256"],
        "delivery_rerun": False,
    }
