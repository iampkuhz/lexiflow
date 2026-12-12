"""用真实 Git 远端及两个 checkout 核对普通工单的原生交接格式。"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts.acceptance.__main__ import main
from scripts.agents.identity.multica_handoff import HandoffError, verify_handoff


def _id() -> str:
    return str(uuid.uuid4())


def _git(path: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(path), *args], text=True).strip()


class MulticaHandoffTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        remote = root / "remote.git"
        _git(root, "init", "-q", "--bare", str(remote))
        self.implementation = root / "implementation"
        self.verifier = root / "verifier"
        _git(root, "clone", "-q", str(remote), str(self.implementation))
        _git(self.implementation, "config", "user.email", "fixture@example.invalid")
        _git(self.implementation, "config", "user.name", "Implementation fixture")
        (self.implementation / "code.txt").write_text("candidate\n")
        _git(self.implementation, "add", "code.txt")
        _git(self.implementation, "commit", "--no-gpg-sign", "-qm", "candidate")
        _git(self.implementation, "push", "-q", "origin", "HEAD:refs/heads/candidate")
        _git(self.implementation, "push", "-q", "origin", "HEAD:refs/pull/17/head")
        _git(
            root,
            "clone",
            "-q",
            "--branch",
            "candidate",
            str(remote),
            str(self.verifier),
        )
        self.repo_url = "https://github.com/example/project"
        for checkout in (self.implementation, self.verifier):
            _git(checkout, "remote", "set-url", "origin", self.repo_url)
            _git(checkout, "config", f"url.{remote}.insteadOf", self.repo_url)
        self.commit = _git(self.implementation, "rev-parse", "HEAD")

        self.issue_id, self.workspace, self.handoff_id, self.review_id = (
            _id() for _ in range(4)
        )
        self.issue = {"id": self.issue_id, "workspace_id": self.workspace}
        self.handoff = self.receipt(
            self.handoff_id, f"候选 {self.repo_url}/pull/17 {self.commit}"
        )
        self.review = self.receipt(
            self.review_id, f"验收 {self.handoff_id} {self.commit} PASS"
        )
        self.runs = [
            self.run_record(receipt) for receipt in (self.handoff, self.review)
        ]
        self.native = patch(
            "scripts.agents.identity.multica_handoff._platform",
            side_effect=self._platform,
        )
        self.native.start()
        self.addCleanup(self.native.stop)

    def receipt(self, key, content):
        return {
            "id": key,
            "author_type": "agent",
            "author_id": _id(),
            "issue_id": self.issue_id,
            "source_task_id": _id(),
            "revision": 1,
            "content": content,
        }

    def run_record(self, receipt):
        return {
            "id": receipt["source_task_id"],
            "agent_id": receipt["author_id"],
            "issue_id": self.issue_id,
            "workspace_id": self.workspace,
        }

    def _platform(self, repo, *args):
        if args == ("get", self.issue_id):
            return self.issue
        if args == ("runs", self.issue_id):
            return self.runs
        if args == (
            "comment",
            "list",
            self.issue_id,
            "--thread",
            self.handoff_id,
            "--full",
        ):
            return [self.handoff]
        if args == (
            "comment",
            "list",
            self.issue_id,
            "--thread",
            self.review_id,
            "--full",
        ):
            return [self.review]
        raise AssertionError((repo, args))

    def verify(self, *, review=True):
        return verify_handoff(
            self.verifier,
            self.issue_id,
            self.handoff_id,
            review_id=self.review_id if review else None,
        )

    def test_can_verify_after_producer_checkout_is_unavailable(self):
        self.implementation.rename(self.implementation.with_name("unavailable"))
        ready = self.verify(review=False)
        self.assertEqual(ready["commit_id"], self.commit)
        self.assertNotIn("review_id", ready)
        self.assertNotEqual(
            self.verify()["reviewer_agent_id"], ready["producer_agent_id"]
        )

    def test_active_run_checks_the_current_seat_before_testing(self):
        with patch.dict(
            os.environ,
            {
                "MULTICA_TASK_ID": self.review["source_task_id"],
                "MULTICA_AGENT_ID": self.review["author_id"],
            },
        ):
            self.assertEqual(self.verify(review=False)["commit_id"], self.commit)
        with (
            patch.dict(
                os.environ,
                {
                    "MULTICA_TASK_ID": self.handoff["source_task_id"],
                    "MULTICA_AGENT_ID": self.handoff["author_id"],
                },
            ),
            self.assertRaisesRegex(HandoffError, "不能验收"),
        ):
            self.verify(review=False)
        with (
            patch.dict(
                os.environ,
                {
                    "MULTICA_TASK_ID": self.review["source_task_id"],
                    "MULTICA_AGENT_ID": self.handoff["author_id"],
                },
            ),
            self.assertRaisesRegex(HandoffError, "当前验收 Run"),
        ):
            self.verify(review=False)

    def test_public_cli_checks_native_receipt_without_local_actor(self):
        result = io.StringIO()
        with (
            patch(
                "scripts.agents.identity.codex_actor_identity.discover"
            ) as local_identity,
            redirect_stdout(result),
        ):
            status = main(
                [
                    "handoff",
                    self.issue_id,
                    self.handoff_id,
                    "--review-comment",
                    self.review_id,
                ],
                root=self.verifier,
            )
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(result.getvalue())["commit_id"], self.commit)
        local_identity.assert_not_called()

    def test_handoff_help_needs_no_formal_dependencies(self):
        result = subprocess.run(
            [sys.executable, "-S", "-m", "scripts.acceptance", "handoff", "--help"],
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertIn("handoff_comment", result.stdout)

    def test_old_formal_flag_is_removed_and_native_tasks_never_use_local_actor(self):
        argv = ["submit", "--task-id", "fixture"]
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as legacy:
            main([*argv, "--change-report-id", "unused"], root=self.verifier)
        self.assertEqual(legacy.exception.code, 2)

        output = io.StringIO()
        with (
            patch.dict(os.environ, {"MULTICA_DAEMON_PORT": "1"}),
            patch(
                "scripts.agents.identity.codex_actor_identity.discover"
            ) as local_identity,
            redirect_stdout(output),
        ):
            status = main(
                [*argv, "--formal-change-report-id", "unused"], root=self.verifier
            )
        self.assertEqual(status, 2)
        self.assertEqual(
            json.loads(output.getvalue())["reason"], "multica-native-handoff-required"
        )
        local_identity.assert_not_called()

    def test_branch_candidate_without_a_pr(self):
        self.handoff["content"] = f"候选 {self.repo_url}/tree/candidate {self.commit}"
        self.assertEqual(self.verify()["commit_id"], self.commit)

    def test_rejects_wrong_issue_and_run_or_edited_receipt(self):
        for field, value in {
            "issue_id": _id(),
            "source_task_id": self.review["source_task_id"],
            "revision": 2,
            "author_type": "member",
        }.items():
            with self.subTest(field=field), patch.dict(self.handoff, {field: value}):
                with self.assertRaisesRegex(HandoffError, "不匹配"):
                    self.verify()

    def test_rejects_self_review_and_other_candidate(self):
        self.review["author_id"] = self.handoff["author_id"]
        self.runs[1]["agent_id"] = self.handoff["author_id"]
        with self.assertRaisesRegex(HandoffError, "不能验收"):
            self.verify()
        self.review["author_id"] = self.runs[1]["agent_id"] = _id()
        self.review["content"] = f"验收 {_id()} {self.commit} PASS"
        with self.assertRaisesRegex(HandoffError, "其他交接"):
            self.verify()

    def test_rejects_remote_or_checkout_drift(self):
        _git(
            self.implementation, "commit", "--allow-empty", "-qm", "candidate advanced"
        )
        _git(self.implementation, "push", "-q", "origin", "HEAD:refs/pull/17/head")
        with self.assertRaisesRegex(HandoffError, "远端候选已变化"):
            self.verify()
        self.handoff["content"] = f"候选 {self.repo_url}/tree/candidate {self.commit}"
        (self.verifier / "code.txt").write_text("uncommitted change")
        with self.assertRaisesRegex(HandoffError, "须处于候选提交且干净"):
            self.verify()

    def test_rejects_wrong_repository(self):
        self.handoff["content"] = (
            f"候选 https://github.com/example/other/pull/17 {self.commit}"
        )
        with self.assertRaisesRegex(HandoffError, "当前 origin"):
            self.verify()
