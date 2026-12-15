"""按白名单转交单个 Multica 工程候选的正式材料，不发布评论、不转交发行物。"""

from __future__ import annotations

import re
from pathlib import Path

from scripts.acceptance.evidence import multica_source as source
from scripts.acceptance.evidence.acceptance_record_store import (
    canonical_bytes,
    delivery_gate_locator,
    list_layer,
    load_submission,
    parse_json,
    publish_bytes,
    read_bound_bytes,
    read_optional_bytes,
    read_regular_bytes,
    require_uuid,
)

_CURRENT = "tmp/quality/delivery-gate/current"


def _materials(root, sid):
    submission = load_submission(root, sid)
    if submission["release_subject"] is not None or submission["producer"] != {
        "kind": "current-multica-task"
    }:
        raise source.SourceError("只允许原生实现席提交的工程候选")
    yield "submitter_identity", submission
    parent = submission
    for kind, key in [
        ("validations", "validator_identity"),
        ("reviews", "reviewer_identity"),
    ]:
        records = list_layer(root, kind, "submission_id", sid)
        if not records:
            break
        if len(records) != 1:
            raise source.SourceError("同一送验存在多份阶段记录")
        record = records[0]
        if record["submission_content_hash"] != submission["content_hash"] or (
            key == "reviewer_identity"
            and (
                record["validation_id"] != parent["validation_id"]
                or record["validation_content_hash"] != parent["content_hash"]
            )
        ):
            raise source.SourceError("阶段记录引用的上游材料不一致")
        yield key, record
        parent = record


def _report_files(root, data, seen):
    """报告内的执行输出也在验收摘要闭包内，按原位置和散列逐一读取。"""
    report = parse_json(data, "verification report")
    run = require_uuid(report["run_id"], "verification")
    if run in seen:
        return
    seen.add(run)
    for check in report["checks"]:
        binding = check.get("environment_binding")
        if binding is not None:
            from scripts.environment.services.isolated_redis import (
                verify_binding_receipts,
            )

            if not isinstance(binding, dict) or not verify_binding_receipts(
                root, binding
            ):
                raise source.SourceError("临时资源绑定或清理回执不完整")
            for name in ("binding.json", "cleanup-receipt.json"):
                path = f"{binding['directory']}/{name}"
                yield path, read_regular_bytes(root, path)
        witness = check.get("cross_view_source")
        if witness:
            desc = witness["source_report"]
            parent = require_uuid(check["process"]["source_run_id"], "source report")
            path = f"tmp/quality/verification-reports/{parent}.json"
            if desc["locator"] != path or len(seen) > 16:
                raise source.SourceError("跨报告来源不完整")
            parent_data = read_bound_bytes(root, path, desc["sha256"])
            yield path, parent_data
            yield from _report_files(root, parent_data, seen)
            continue
        for stream, desc in check["process"]["output_artifacts"].items():
            path = desc["locator"]
            if stream not in ("stdout", "stderr") or not re.fullmatch(
                rf"tmp/quality/verification/{run}/[A-Za-z0-9._-]+\.{stream}\.log", path
            ):
                raise source.SourceError("检查证据位置无效")
            artifact = read_bound_bytes(root, path, desc["sha256"])
            if len(artifact) != desc["bytes"]:
                raise source.SourceError("检查证据大小不符")
            yield path, artifact


def _attachments(root, key, record):
    sid = record["submission_id"]
    if key == "submitter_identity":
        report = record["change_report"]
        if not re.fullmatch(
            r"tmp/quality/verification-reports/[0-9a-f-]{36}\.json", report["locator"]
        ):
            raise source.SourceError("开发报告位置无效")
        files = [
            (report, report["locator"]),
            (record["diff"], f"{_CURRENT}/submissions/{sid}.diff.patch"),
        ]
    elif key == "validator_identity":
        files = [
            (
                record["verification_report"],
                f"{_CURRENT}/validations/{record['validation_id']}/report.json",
            )
        ]
    else:
        files = []
    for desc, path in files:
        if desc["locator"] != path:
            raise source.SourceError("附件路径超出正式交接范围")
        data = read_bound_bytes(root, path, desc["sha256"])
        if path.endswith(".json"):
            yield from _report_files(root, data, set())
        yield path, data


def transfer(repo: Path, sid: str, directory: Path, *, export: bool) -> dict:
    """导出只含指定链条的材料，导入前验证完整记录与附件，沿用不可覆盖的存储。"""
    if not directory.is_absolute() or directory.is_symlink():
        raise source.SourceError("必须指定独立的绝对目录")
    directory = directory.resolve()
    if (
        directory == repo
        or directory.is_relative_to(repo)
        or repo.is_relative_to(directory)
    ):
        raise source.SourceError("交接目录必须在检出之外")
    src, dest = (repo, directory) if export else (directory, repo)
    records = list(_materials(src, sid))
    files = {}
    actors = set()
    for i, (key, record) in enumerate(records):
        ident = record[key]
        if ident["actor_id"] in actors:
            raise source.SourceError("实现、独立验证和独立审查必须分离")
        actors.add(ident["actor_id"])
        if export and i == len(records) - 1:
            current = source.discover(repo, key)
            if (
                ident != current["identity"]
                or record["runtime_proof"] != current["proof"]
                or record["authority"] != current["authority"]
            ):
                raise source.SourceError("只允许本人在当前 Run 导出本阶段材料")
        else:
            source.verify(repo, record, key)
        kind = source.STAGES[key][0]
        loc = delivery_gate_locator(kind + "s", record[kind + "_id"])
        files.update(_attachments(src, key, record))
        files[loc] = canonical_bytes(record)
    if export:
        dest.mkdir(mode=0o700)
    pending = []
    for locator, data in files.items():
        old = read_optional_bytes(dest, locator)
        if old is None:
            pending.append((locator, data))
        elif old != data:
            raise source.SourceError("已有同名不同内容的记录，拒绝覆盖")
    for path, data in pending:
        publish_bytes(dest, path, data)
    result = {
        "result": "PASS",
        "operation": "export" if export else "import",
        "submission_id": sid,
        "files": len(files),
        "formal_pass_issued": False,
    }
    if export:
        result["receipt_line"] = source.receipt_line(record, key)
    return result
