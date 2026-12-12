"""普通原生任务不会从任何公开验收动作回退到本机 Codex 校验。"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts.acceptance.__main__ import main
from scripts.acceptance.evidence.acceptance_record_store import list_submissions
from tests.delivery_gate.fixtures import DeliveryGateFixture


class MulticaCutoverTest(unittest.TestCase):
    def test_code_records_cannot_be_reused_by_a_native_task(self):
        fixture = DeliveryGateFixture()
        self.addCleanup(fixture.cleanup)
        fixture.create_submission()
        fixture.create_validation()
        commands = (
            ["validate", "--submission-id", fixture.submission_id],
            ["review", "--validation-id", fixture.validation_id],
            ["check", "--submission-id", fixture.submission_id],
            ["consume-existing", "--submission-id", fixture.submission_id],
        )
        with (
            patch.dict(os.environ, {"MULTICA_TASK_ID": "fixture"}),
            patch("scripts.agents.identity.codex_actor_identity.discover") as discover,
            patch(
                "scripts.agents.identity.codex_actor_identity.verify_proof"
            ) as verify,
        ):
            for argv in commands:
                with self.subTest(argv=argv), redirect_stdout(io.StringIO()) as stdout:
                    self.assertEqual(main(argv, root=fixture.root), 2)
                    self.assertEqual(
                        json.loads(stdout.getvalue())["reason"],
                        "multica-native-handoff-required",
                    )
        discover.assert_not_called()
        verify.assert_not_called()

    def test_old_record_directory_is_neither_consumed_nor_rewritten(self):
        fixture = DeliveryGateFixture()
        self.addCleanup(fixture.cleanup)
        legacy = fixture.root / "tmp/quality/delivery-gate/current/submissions"
        legacy.mkdir(parents=True)
        record = legacy / "legacy.json"
        record.write_text('{"schema_version":"lexiflow.delivery-gate-submission.v7"}')
        active = fixture.create_submission()

        records = list_submissions(fixture.root)
        self.assertEqual(
            [row["submission_id"] for row in records], [active["submission_id"]]
        )
        self.assertEqual(
            record.read_text(),
            '{"schema_version":"lexiflow.delivery-gate-submission.v7"}',
        )

    def test_public_cli_routes_native_receipt_without_local_actor(self):
        root = Path.cwd()
        receipt = {"commit_id": "a" * 40}
        with (
            patch(
                "scripts.agents.identity.multica_handoff.verify_handoff",
                return_value=receipt,
            ) as verify,
            patch(
                "scripts.agents.identity.codex_actor_identity.discover"
            ) as local_identity,
            redirect_stdout(io.StringIO()) as output,
        ):
            status = main(
                ["handoff", "IAMP-1", "producer", "--review-comment", "review"],
                root=root,
            )
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(output.getvalue()), receipt)
        verify.assert_called_once_with(root, "IAMP-1", "producer", review_id="review")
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
        root = Path.cwd()
        argv = ["submit", "--task-id", "fixture"]
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as legacy:
            main([*argv, "--change-report-id", "unused"], root=root)
        self.assertEqual(legacy.exception.code, 2)

        output = io.StringIO()
        with (
            patch.dict(os.environ, {"MULTICA_DAEMON_PORT": "1"}),
            patch(
                "scripts.agents.identity.codex_actor_identity.discover"
            ) as local_identity,
            redirect_stdout(output),
        ):
            status = main([*argv, "--formal-change-report-id", "unused"], root=root)
        self.assertEqual(status, 2)
        self.assertEqual(
            json.loads(output.getvalue())["reason"], "multica-native-handoff-required"
        )
        local_identity.assert_not_called()
