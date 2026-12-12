"""普通原生任务不会从任何公开验收动作回退到本机 Codex 校验。"""

from __future__ import annotations

import io
import json
import os
import unittest
from contextlib import redirect_stdout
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
