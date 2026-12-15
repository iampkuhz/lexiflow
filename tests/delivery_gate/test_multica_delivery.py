"""以真实临时 Git 仓、独立检出和合成平台响应验证正式链，绝不写实际工单。"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import yaml

from scripts.acceptance.evidence import multica_source as source
from scripts.acceptance.evidence.multica_transfer import transfer
from scripts.acceptance.task_operations.evaluate_task_acceptance import check_conditions
from scripts.acceptance.task_operations.record_independent_task_review import review
from scripts.acceptance.task_operations.run_independent_task_validation import (
    ValidationError,
    validate_batch,
)
from scripts.acceptance.task_operations.submit_task_for_acceptance import (
    SubmissionError,
    submit,
)
from scripts.verification import freeze_inputs, persist_report, verify_profile
from scripts.verification.reports.verification_report_store import validate_report
from tests.delivery_gate.fixtures import TASK_ID, DeliveryGateFixture


def uid():
    return str(uuid4())


class MulticaDeliveryFixture(DeliveryGateFixture):
    def _write_declarations(self):
        super()._write_declarations()
        registry = self.root / "config/engineering/module-checks.yaml"
        declarations = yaml.safe_load(registry.read_text())
        for check in declarations["checks"]:
            if check["check_id"] == "fixture.change":
                check["transaction_reuse"] = True
        registry.write_text(yaml.safe_dump(declarations, sort_keys=False))


class MulticaDeliveryTest(unittest.TestCase):
    def setUp(self):
        self.f = MulticaDeliveryFixture()
        self.addCleanup(self.f.cleanup)
        self.root = self.f.root.resolve()
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.env = self.enterContext(
            patch.dict(
                os.environ,
                {
                    "MULTICA_WORKSPACE_ID": uid(),
                    "MULTICA_TOKEN": "mat_fixture",
                    "MULTICA_SERVER_URL": "https://example.invalid",
                },
            )
        )
        self.enterContext(source.issue_scope("TEST-25"))
        self.project = uid()
        self.issue = {
            "id": uid(),
            "project_id": self.project,
            "workspace_id": self.env["MULTICA_WORKSPACE_ID"],
            "identifier": "TEST-25",
            "assignee_type": "agent",
        }
        url = "https://github.com/iampkuhz/lexiflow"
        self.resource = {
            "id": uid(),
            "resource_type": "github_repo",
            "project_id": self.project,
            "workspace_id": self.issue["workspace_id"],
            "resource_ref": {"url": url, "ref": "main"},
        }
        self.runs = []
        self.comments = []
        self.agents = {s: uid() for s in ("in_progress", "in_review", "started_2")}
        self.workflow = uid()
        self.enterContext(patch.object(source, "_platform", side_effect=self.platform))
        self.f._git("remote", "add", "origin", url)
        self.base = self.f._git("rev-parse", "HEAD").stdout.decode().strip()
        self.f.write("src/test.py", "content of src/test.py\n")
        self.f._git("add", "src/test.py")
        self.f._git("commit", "-m", "candidate")
        self.activate("in_progress")
        report = verify_profile(
            self.root,
            frozen_inputs=freeze_inputs(
                self.root, base=self.base, verification_scope="development-change"
            ),
        )
        persist_report(self.root, report)
        self.report = report["run_id"]

    def platform(self, root, *args):
        if args == ("issue", "get", "TEST-25"):
            return self.issue
        if args == ("project", "workflow", "get", self.project):
            return {
                "project_id": self.project,
                "workflow": {
                    "id": self.workflow,
                    "steps": [
                        {"status_key": s, "handler": {"type": "agent", "id": a}}
                        for s, a in self.agents.items()
                    ],
                },
            }
        if args == ("project", "resource", "list", self.project):
            return [self.resource]
        if args == ("issue", "runs", self.issue["id"]):
            return self.runs
        if args == (
            "issue",
            "comment",
            "list",
            self.issue["id"],
            "--since",
            "2026-01-01T00:00:00Z",
        ):
            return self.comments
        raise AssertionError(args)

    def activate(self, stage):
        agent = self.agents[stage]
        self.issue.update(status=stage, assignee_id=agent)
        self.env.update(MULTICA_AGENT_ID=agent, MULTICA_TASK_ID=uid())
        self.runs.append(
            {
                "id": self.env["MULTICA_TASK_ID"],
                "agent_id": agent,
                "status": "running",
                "created_at": "2026-01-01T00:00:00Z",
                "issue_id": self.issue["id"],
                "workspace_id": self.issue["workspace_id"],
            }
        )

    def checkout(self, name):
        path = self.work / name
        shutil.copytree(
            self.root, path, ignore=shutil.ignore_patterns("tmp", "__pycache__")
        )
        return path

    def send(self, root, name, next_stage):
        folder = self.work / name
        out = transfer(root, self.sid, folder, export=True)
        self.assertFalse(out["formal_pass_issued"])
        run = self.runs[-1]
        run["status"] = "completed"
        run["completed_at"] = "2026-01-01T00:01:00Z"
        self.comments.append(
            {
                "id": uid(),
                "issue_id": self.issue["id"],
                "source_task_id": run["id"],
                "author_type": "agent",
                "author_id": run["agent_id"],
                "revision": 1,
                "content": "/note\n\n" + out["receipt_line"],
            }
        )
        self.activate(next_stage)
        return folder

    def start(self):
        self.sid = submit(self.root, task_id=TASK_ID, change_report_id=self.report)[
            "submission_id"
        ]
        return self.send(self.root, "submission", "in_review")

    def test_independent_checkouts(self):
        package = self.start()
        validate_root = self.checkout("validator")
        transfer(validate_root, self.sid, package, export=False)
        result = validate_batch(validate_root, submission_ids=[self.sid])[0]
        self.assertEqual(result["result"], "PASS", result)
        package = self.send(validate_root, "validation", "started_2")
        review_root = self.checkout("reviewer")
        transfer(review_root, self.sid, package, export=False)
        reviewer_bin = self.work / "review-bin"
        reviewer_bin.mkdir()
        reviewer_python = reviewer_bin / "python"
        reviewer_python.symlink_to(sys.executable)
        with (
            patch.dict(
                os.environ,
                {
                    "TMPDIR": str(self.work),
                    "PATH": f"{os.environ['PATH']}:{reviewer_bin}",
                },
            ),
            patch.object(sys, "executable", str(reviewer_python)),
        ):
            reviewed = review(
                review_root,
                validation_id=result["validation_id"],
                findings=[
                    {
                        "finding_id": "one",
                        "severity": "PASS",
                        "code": "scope",
                        "evidence": [{"detail": "已核对冻结差异"}],
                    }
                ],
            )
        self.assertEqual(reviewed["result"], "PASS")
        package = self.send(review_root, "review", "started_2")
        final = self.checkout("consumer")
        transfer(final, self.sid, package, export=False)
        with patch.dict(os.environ, {"TEMP": str(final), "TMP": str(self.work)}):
            decision = check_conditions(final, submission_id=self.sid)
            self.assertEqual(decision["result"], "PASS", decision)
            archived_report = next(
                (final / "tmp/quality/delivery-gate/current/validations").glob(
                    "*/report.json"
                )
            )
            with self.assertRaisesRegex(
                ValueError, "verification report check invalid"
            ):
                validate_report(final, json.loads(archived_report.read_text()))
        different_python = reviewer_bin / "different-python"
        different_python.write_bytes(b"different executable bytes\n")
        different_python.chmod(0o755)
        with patch.object(sys, "executable", str(different_python)):
            decision = check_conditions(final, submission_id=self.sid)
            self.assertNotEqual(decision["result"], "PASS", decision)
        with patch.dict(os.environ, {"TZ": "Pacific/Honolulu"}):
            decision = check_conditions(final, submission_id=self.sid)
            self.assertNotEqual(decision["result"], "PASS", decision)
        self.comments[0]["revision"] = 2
        self.assertNotEqual(
            check_conditions(final, submission_id=self.sid)["result"], "PASS"
        )

    def test_mismatch_does_not_publish(self):
        package = self.start()
        target = self.checkout("target")
        for obj, key, value in [
            (self.runs[0], "status", "running"),
            (self.runs[0], "issue_id", uid()),
            (self.runs[1], "agent_id", uid()),
            (self.issue, "workspace_id", uid()),
            (self.resource["resource_ref"], "ref", "feature"),
            (self.comments[0], "revision", 2),
            (self.comments[0], "content", "PASS"),
            (self.comments[0], "source_task_id", uid()),
            (self.comments[0], "author_id", uid()),
            (self.comments[0], "deleted_at", "expired"),
        ]:
            with (
                self.subTest(key=key),
                patch.dict(obj, {key: value}),
                self.assertRaises(ValueError),
            ):
                transfer(target, self.sid, package, export=False)
        self.assertFalse((target / "tmp").exists())
        report = next((package / "tmp/quality/verification-reports").glob("*.json"))
        report.chmod(0o600)
        report.write_text("{}")
        with self.assertRaises(ValueError):
            transfer(target, self.sid, package, export=False)
        self.assertFalse((target / "tmp").exists())

    def test_reject_self_validation(self):
        self.agents["in_review"] = self.agents["in_progress"]
        package = self.start()
        target = self.checkout("self")
        transfer(target, self.sid, package, export=False)
        with self.assertRaisesRegex(ValidationError, "self-validation-forbidden"):
            validate_batch(target, submission_ids=[self.sid])

    def test_no_fallback_or_release(self):
        with (
            patch.dict(self.env, {"MULTICA_TASK_ID": ""}),
            self.assertRaises(SubmissionError),
        ):
            submit(self.root, task_id=TASK_ID, change_report_id=self.report)
        with self.assertRaisesRegex(SubmissionError, "multica-mode-conflict"):
            submit(self.root, task_id=TASK_ID, release_handoff=True)
        self.f.write("src/test.py", "drift\n")
        with self.assertRaises(SubmissionError):
            submit(self.root, task_id=TASK_ID, change_report_id=self.report)

    def test_wrong_commit_and_missing_output(self):
        package = self.start()
        target = self.checkout("other")
        self.f._git("-C", str(target), "commit", "--allow-empty", "-m", "other")
        with self.assertRaises(source.SourceError):
            transfer(target, self.sid, package, export=False)
        target = self.checkout("missing")
        next((package / "tmp/quality/verification").glob("*/*.stdout.log")).unlink()
        with self.assertRaises(ValueError):
            transfer(target, self.sid, package, export=False)
        self.assertFalse((target / "tmp").exists())

    def test_cannot_pass_with_incomplete_evidence(self):
        package = self.start()
        target = self.checkout("no-checks")
        transfer(target, self.sid, package, export=False)
        self.assertNotEqual(
            check_conditions(target, submission_id=self.sid)["result"], "PASS"
        )
        wrong = self.work / "different"
        wrong.mkdir()
        with self.assertRaises(ValueError):
            transfer(target, self.sid, wrong, export=True)
