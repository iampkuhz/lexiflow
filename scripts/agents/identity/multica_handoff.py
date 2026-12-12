"""核对 Multica 普通工单的原生回执以及可从 Git 取回的固定候选。"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import uuid
from pathlib import Path
from typing import Any

_REPOSITORY = re.compile(
    r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
    r"([a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+?)(?:\.git)?"
)
_REF = re.compile(r"https://github\.com/([^/]+/[^/]+)/(pull|tree)/(.+)")
_RECEIPT = re.compile(r"候选 (\S+) (\S+)")
_REVIEW = re.compile(r"验收 (\S+) (\S+) PASS")


class HandoffError(ValueError):
    """原生来源缺失或交接候选与实际 Git 状态不一致。"""


def _uuid(value: str) -> str:
    try:
        if str(uuid.UUID(value)) != value:
            raise ValueError
    except (TypeError, ValueError, AttributeError):
        raise HandoffError("需要完整的 Multica UUID") from None
    return value


def _read(repo: Path, *command: str) -> str:
    try:
        return subprocess.run(
            command,
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
            timeout=20,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"},
        ).stdout.strip()
    except (UnicodeError, OSError, subprocess.SubprocessError):
        raise HandoffError(f"无法读取 {command[0]} 的原生记录") from None


def _platform(repo: Path, *args: str) -> Any:
    # 在平台 Run 内走官方注入的 CLI 和凭据。外部读者使用自己的 CLI profile。
    cli = os.environ.get("MULTICA_CLI_PATH") or "multica"
    try:
        return json.loads(_read(repo, cli, "issue", *args, "--output", "json"))
    except json.JSONDecodeError:
        raise HandoffError("Multica CLI 未返回有效 JSON") from None


def _receipt(
    repo: Path, issue: dict[str, Any], runs: dict[str, dict[str, Any]], receipt_id: str
) -> dict[str, Any]:
    rows = _platform(
        repo, "comment", "list", issue["id"], "--thread", _uuid(receipt_id), "--full"
    )
    if not isinstance(rows, list):
        raise HandoffError("无法读取原生评论线程")
    matches = [
        row for row in rows if isinstance(row, dict) and row.get("id") == receipt_id
    ]
    if len(matches) != 1:
        raise HandoffError("找不到唯一的原生交接回执")
    receipt = matches[0]
    run = runs.get(receipt.get("source_task_id"))
    if (
        receipt.get("author_type") != "agent"
        or receipt.get("issue_id") != issue["id"]
        or receipt.get("revision") != 1
        or receipt.get("deleted_at")
        or receipt.get("content_truncated")
        or not isinstance(receipt.get("content"), str)
        or run is None
        or run.get("issue_id") != issue["id"]
        or run.get("workspace_id") != issue["workspace_id"]
        or not run.get("agent_id")
        or run["agent_id"] != receipt.get("author_id")
    ):
        raise HandoffError("回执的工单、Agent、来源 Run 或原始版本不匹配")
    return receipt


def _line(receipt: dict[str, Any], pattern: re.Pattern[str]) -> tuple[str, str]:
    starts_with = pattern.pattern.split(" ", 1)[0] + " "
    lines = [
        line for line in receipt["content"].splitlines() if line.startswith(starts_with)
    ]
    match = pattern.fullmatch(lines[0]) if len(lines) == 1 else None
    if match is None:
        raise HandoffError("回执需有唯一且完整的候选或验收行")
    return match.groups()


def _candidate(repo: Path, reference: str, commit_id: str) -> None:
    algorithm = _read(repo, "git", "rev-parse", "--show-object-format")
    length = {"sha1": 40, "sha256": 64}.get(algorithm)
    if (
        length is None
        or not re.fullmatch(r"[0-9a-f]+", commit_id)
        or len(commit_id) != length
    ):
        raise HandoffError("候选需要完整的 Git commit ID")
    candidate = _REF.fullmatch(reference)
    origin = _REPOSITORY.fullmatch(
        _read(repo, "git", "config", "--local", "--get", "remote.origin.url")
    )
    if candidate is None or origin is None or origin[1].lower() != candidate[1].lower():
        raise HandoffError("候选须引用当前 origin 的 PR 或分支")
    if candidate[2] == "pull":
        if not re.fullmatch(r"[1-9][0-9]*", candidate[3]):
            raise HandoffError("候选 PR 编号无效")
        ref = f"refs/pull/{candidate[3]}/head"
    else:
        ref = f"refs/heads/{candidate[3]}"
        _read(repo, "git", "check-ref-format", ref)
    remote = _read(repo, "git", "ls-remote", "--exit-code", "origin", ref)
    if remote != f"{commit_id}\t{ref}":
        raise HandoffError("Git 远端候选已变化或不唯一")
    local = _read(repo, "git", "rev-parse", "--verify", "HEAD^{commit}")
    if local != commit_id or _read(repo, "git", "status", "--porcelain"):
        raise HandoffError("当前 checkout 须处于候选提交且干净")


def verify_handoff(
    repo: Path, issue_ref: str, handoff_id: str, *, review_id: str | None = None
) -> dict[str, Any]:
    """只读验真已发布的候选或独立验收回执，不代跑测试或变更状态。"""
    issue = _platform(repo, "get", issue_ref)
    if (
        not isinstance(issue, dict)
        or not issue.get("id")
        or not issue.get("workspace_id")
    ):
        raise HandoffError("无法确认原生工单和工作区")
    records = _platform(repo, "runs", issue["id"])
    if not isinstance(records, list):
        raise HandoffError("无法读取原生 Run 记录")
    runs = {
        row["id"]: row for row in records if isinstance(row, dict) and row.get("id")
    }
    handoff = _receipt(repo, issue, runs, handoff_id)
    task_id = os.environ.get("MULTICA_TASK_ID")
    agent_id = os.environ.get("MULTICA_AGENT_ID")
    if review_id is None and (task_id or agent_id):
        current = runs.get(task_id, {})
        if (
            not agent_id
            or current.get("agent_id") != agent_id
            or current.get("issue_id") != issue["id"]
            or current.get("workspace_id") != issue["workspace_id"]
        ):
            raise HandoffError("当前验收 Run 与原生工单或 Agent 不符")
        if agent_id == handoff["author_id"]:
            raise HandoffError("实现席不能验收自己的交接")
    reference, commit_id = _line(handoff, _RECEIPT)
    _candidate(repo, reference, commit_id)
    result = {
        "issue_id": issue["id"],
        "handoff_id": handoff_id,
        "commit_id": commit_id,
        "reference": reference,
        "producer_agent_id": handoff["author_id"],
    }
    if review_id is not None:
        review = _receipt(repo, issue, runs, review_id)
        if review["author_id"] == handoff["author_id"]:
            raise HandoffError("实现席不能验收自己的交接")
        if _line(review, _REVIEW) != (handoff_id, commit_id):
            raise HandoffError("验收回执引用了其他交接或提交")
        result["review_id"] = review_id
        result["reviewer_agent_id"] = review["author_id"]
    return result


def main() -> int:
    """从当前 checkout 只读核对普通交接回执。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("issue")
    parser.add_argument("handoff_comment")
    parser.add_argument("--review-comment")
    args = parser.parse_args()
    try:
        result = verify_handoff(
            Path.cwd(), args.issue, args.handoff_comment, review_id=args.review_comment
        )
    except HandoffError as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
