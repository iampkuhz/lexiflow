"""原生任务中以平台身份和不可变记录摘要核对 LexiFlow 的工程验收来源。"""

from __future__ import annotations

import json
import os
import re
import subprocess
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from scripts.acceptance.evidence.acceptance_record_store import (
    content_hash,
    require_uuid,
)

_ISSUE: ContextVar[str | None] = ContextVar("acceptance_issue", default=None)
_ORIGIN = re.compile(
    r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
    r"(iampkuhz/lexiflow)(?:\.git)?",
    re.IGNORECASE,
)
STAGES = {
    "submitter_identity": ("submission", "in_progress"),
    "validator_identity": ("validation", "in_review"),
    "reviewer_identity": ("review", "started_2"),
}
_AUTHORITY = {
    "verifier": "multica.completed-run",
    "trust_boundary": "authenticated-multica-cli",
}


class SourceError(ValueError):
    """身份、工单、候选或历史交接证据不可信。"""


def native() -> bool:
    """残缺的任务环境也不能回退到本机 Codex 身份。"""
    return (
        _ISSUE.get() is not None
        or any(
            os.environ.get(key)
            for key in (
                "MULTICA_TASK_ID",
                "MULTICA_AGENT_ID",
                "MULTICA_DAEMON_PORT",
                "MULTICA_TASK_ENV_FILE",
            )
        )
        or os.environ.get("MULTICA_TOKEN", "").startswith("mat_")
    )


@contextmanager
def issue_scope(issue: str | None):
    """命令行只选择待核对的工单，不声明实际执行身份。"""
    token = _ISSUE.set(issue)
    try:
        yield
    finally:
        _ISSUE.reset(token)


def _read(root: Path, *args: str) -> str:
    try:
        return subprocess.run(
            args,
            cwd=root,
            check=True,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=20,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"},
        ).stdout.strip()
    except (OSError, UnicodeError, subprocess.SubprocessError):
        raise SourceError("无法读取原生来源，禁止使用手工填报的身份") from None


def _platform(root: Path, *args: str) -> Any:
    cli = os.environ.get("MULTICA_CLI_PATH") or "multica"
    try:
        return json.loads(_read(root, cli, *args, "--output", "json"))
    except json.JSONDecodeError:
        raise SourceError("Multica 未返回有效 JSON") from None


def _one(rows, predicate):
    if not isinstance(rows, list):
        raise SourceError("平台返回格式不完整")
    matches = [x for x in rows if isinstance(x, dict) and predicate(x)]
    if len(matches) != 1:
        raise SourceError("无法唯一核实来源")
    return matches[0]


def _git(root: Path) -> tuple[str, str]:
    origin = _ORIGIN.fullmatch(_read(root, "git", "remote", "get-url", "origin"))
    head = _read(root, "git", "rev-parse", "--verify", "HEAD^{commit}")
    if (
        not origin
        or not re.fullmatch("[0-9a-f]{40}", head)
        or Path(_read(root, "git", "rev-parse", "--show-toplevel")).resolve()
        != root.resolve()
        or _read(root, "git", "status", "--porcelain", "--untracked-files=normal")
    ):
        raise SourceError("必须使用干净的 LexiFlow 候选检出")
    return origin[1].lower(), head


def _actor(agent: str, run: str, issue: str):
    return {
        "actor_id": agent,
        "session_id": run,
        "parent_session_id": issue,
        "client": "multica",
    }


def _context(root: Path):
    ref = _ISSUE.get()
    if (
        not ref
        or not re.fullmatch(r"[A-Z][A-Z0-9]*-[1-9][0-9]*", ref)
        or not os.environ.get("MULTICA_SERVER_URL")
        or not os.environ.get("MULTICA_TOKEN", "").startswith("mat_")
    ):
        raise SourceError("原生验收需要任务凭据和明确工单")
    agent, run, workspace = (
        require_uuid(os.environ.get("MULTICA_" + key, ""), key)
        for key in ("AGENT_ID", "TASK_ID", "WORKSPACE_ID")
    )
    repo, head = _git(root)
    q = _platform(root, "issue", "get", ref)
    issue = require_uuid(q["id"], "issue")
    project = require_uuid(q["project_id"], "project")
    if (
        q["workspace_id"] != workspace
        or q["identifier"] != ref
        or q["assignee_type"] != "agent"
        or q["assignee_id"] != agent
    ):
        raise SourceError("当前任务与工单负责人或工作区不符")
    resources = _platform(root, "project", "resource", "list", project)
    resource = _one(resources, lambda v: v.get("resource_type") == "github_repo")
    origin = _ORIGIN.fullmatch(resource["resource_ref"]["url"])
    if (
        resource["project_id"] != project
        or resource["workspace_id"] != workspace
        or not origin
        or origin[1].lower() != repo
        or resource["resource_ref"]["ref"] != "main"
    ):
        raise SourceError("项目仓库与候选不符")
    binding = _platform(root, "project", "workflow", "get", project)
    if binding["project_id"] != project:
        raise SourceError("项目工作流不匹配")
    wf = binding["workflow"]
    runs = _platform(root, "issue", "runs", issue)
    scope = {
        "issue_id": issue,
        "workspace_id": workspace,
        "project_id": project,
        "workflow_id": require_uuid(wf["id"], "workflow"),
        "resource_id": require_uuid(resource["id"], "resource"),
        "repository": repo,
        "commit": head,
    }
    _match_run(runs, scope, agent, run, "running")
    _match_step(wf, q["status"], agent)
    return scope, agent, run, q["status"], runs, wf


def _match_run(runs, scope, agent, run, status):
    row = _one(runs, lambda r: r.get("id") == run)
    if (
        row.get("workspace_id") != scope["workspace_id"]
        or row.get("issue_id") != scope["issue_id"]
        or row.get("agent_id") != agent
        or row.get("status") != status
    ):
        raise SourceError("Run 状态、工单或执行者不匹配")
    return row


def _match_step(wf, stage, agent):
    step = _one(wf["steps"], lambda s: s.get("status_key") == stage)
    if step["handler"]["type"] != "agent" or step["handler"]["id"] != agent:
        raise SourceError("工作流阶段与实际处理人不匹配")


def discover(root: Path, key: str):
    """只接受当前工单处理阶段的实际运行者。"""
    scope, agent, run, stage, _, _ = _context(root)
    if stage != STAGES[key][1]:
        raise SourceError("实际处理阶段不匹配")
    return {
        "identity": _actor(agent, run, scope["issue_id"]),
        "proof": {**scope, "stage": stage},
        "authority": dict(_AUTHORITY),
    }


def receipt_line(record: dict[str, Any], key: str) -> str:
    """原始评论绑定完整正式记录和附件描述符，不能只写通过结论。"""
    kind = STAGES[key][0]
    return f"LexiFlow-Gate {kind} {record[kind + '_id']} {content_hash(record)}"


def verify(root: Path, record: dict[str, Any], key: str):
    """按来源 Run、原始回执与接收方当前候选重验已交接的证据。"""
    scope, _, _, _, runs, wf = _context(root)
    identity = record[key]
    agent = require_uuid(identity["actor_id"], "actor")
    run = require_uuid(identity["session_id"], "source-run")
    stage = STAGES[key][1]
    if (
        record.get("release_subject") is not None
        or identity != _actor(agent, run, scope["issue_id"])
        or record["authority"] != _AUTHORITY
        or record["runtime_proof"] != {**scope, "stage": stage}
        or record["content_hash"] != content_hash(record)
    ):
        raise SourceError("跨工单、跨仓库或提交不一致")
    _match_step(wf, stage, agent)
    completed = _match_run(runs, scope, agent, run, "completed")
    if not completed.get("completed_at") or not completed.get("created_at"):
        raise SourceError("来源 Run 缺少开始或完成证据")
    comments = _platform(
        root,
        "issue",
        "comment",
        "list",
        scope["issue_id"],
        "--since",
        completed["created_at"],
    )
    text = receipt_line(record, key)
    note = _one(
        comments,
        lambda r: (
            r.get("source_task_id") == run
            and text in (r.get("content") or "").splitlines()
        ),
    )
    if (
        note["issue_id"] != scope["issue_id"]
        or note.get("revision") != 1
        or note.get("author_type") != "agent"
        or note.get("author_id") != agent
        or note.get("deleted_at")
        or note.get("content_truncated")
        or [s for s in note["content"].splitlines() if s.startswith("LexiFlow-Gate ")]
        != [text]
    ):
        raise SourceError("原始交接回执的作者、修订或摘要不符")
