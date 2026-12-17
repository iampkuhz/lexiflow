"""合成producer 与产物检查的直接替身测试。"""

from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from scripts.checks.release.source import release_test_artifact_builder as artifacts


class TestReleaseRuntimeArtifacts(unittest.TestCase):
    def test_producer_validates_exact_two_generation_result(self):
        self._build_synthetic_result()

    def _build_synthetic_result(self, formal=False):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = root / "repo"
            adapter_entry = (
                "BOOT-INF/lib/adapters-"
                + (Path(__file__).resolve().parents[2] / "ops/release/version.txt")
                .read_text(encoding="ascii")
                .strip()
                + ".jar"
            )
            for path in (
                "backend/product/api/build/release/boot",
                "extension/dist",
                "ops/release",
                "ops/docker",
                "infra/sqlite",
            ):
                (repo / path).mkdir(parents=True, exist_ok=True)
            (repo / "infra/sqlite/schema.sql").write_bytes(b"synthetic-schema")
            scratch = root / "scratch"
            scratch.mkdir()
            cache = root / "cache"
            for path in ("caches/modules-2", "wrapper/dists"):
                (cache / path).mkdir(parents=True, exist_ok=True)
            npm = root / "npm-cache"
            npm.mkdir()
            java = root / "jdk/bin"
            java.mkdir(parents=True)
            (java / "java").write_text("", encoding="utf-8")

            def fake_run(argv, *, cwd, env, timeout=1800):
                tasks = [
                    item
                    for item in argv
                    if item in {":api:bootJar", ":api:releaseRuntimeBootJar"}
                ]
                if argv[0].endswith("backend/gradlew") and tasks:
                    self.assertEqual(
                        tasks, [":api:bootJar", ":api:releaseRuntimeBootJar"]
                    )
                    release_only = artifacts._RELEASE_ONLY_RESOURCES
                    for task in tasks:
                        adapter = io.BytesIO()
                        with zipfile.ZipFile(adapter, "w") as archive:
                            common = {
                                "lexicon/wordnet-3.0-license.txt": b"WordNet license",
                                "lexicon/wordnet-notice.txt": b"WordNet notice",
                                "io/lexiflow/Adapter.class": b"class",
                            }
                            for name, payload in common.items():
                                archive.writestr(name, payload)
                            if task == ":api:bootJar":
                                for name in release_only:
                                    archive.writestr(name, b"offline source evidence")
                        archive_path = (
                            repo
                            / "backend/product/api/build"
                            / (
                                "internal/boot/api-internal.jar"
                                if task == ":api:bootJar"
                                else "release/boot/api-release-runtime.jar"
                            )
                        )
                        archive_path.parent.mkdir(parents=True, exist_ok=True)
                        with zipfile.ZipFile(archive_path, "w") as archive:
                            archive.writestr("META-INF/MANIFEST.MF", b"manifest")
                            archive.writestr("BOOT-INF/classpath.idx", b"adapter index")
                            archive.writestr("BOOT-INF/layers.idx", b"layers")
                            archive.writestr(
                                "BOOT-INF/classes/application.yaml", b"runtime config"
                            )
                            archive.writestr(adapter_entry, adapter.getvalue())
                if argv[:3] == ["npm", "run", "build"]:
                    identity = json.loads(env["LEXIFLOW_EXPECTED_DATASET"])
                    self.assertEqual(
                        identity["releaseId"],
                        "synthetic-" + hashlib.sha256(b"zip-a").hexdigest(),
                    )
                if argv[0] == "npm":
                    self.assertEqual(os.devnull, env["npm_config_globalconfig"])
                    self.assertEqual(
                        str(scratch / "home/npmrc"), env["npm_config_userconfig"]
                    )
                if any("produceSyntheticReleaseDatasets" in item for item in argv):
                    output = Path(
                        next(
                            item.split("=", 1)[1]
                            for item in argv
                            if item.startswith("-Dlexiflow.release.fixture.output=")
                        )
                    )
                    output.mkdir(parents=True, exist_ok=False)
                    rows = []
                    for index, (name, payload) in enumerate(
                        (("dataset-a.zip", b"zip-a"), ("dataset-b.zip", b"zip-b")), 1
                    ):
                        (output / name).write_bytes(payload)
                        rows.append(
                            {
                                "file": name,
                                "bytes": len(payload),
                                "sha256": hashlib.sha256(payload).hexdigest(),
                                "datasetVersion": index,
                                "preparationPolicy": "lexiflow.deterministic-preparation.priority-v2",
                            }
                        )
                    report = {
                        "schemaVersion": 1,
                        "synthetic": True,
                        "formalReleaseEligible": formal,
                        "datasets": rows,
                    }
                    (output / "result.json").write_text(
                        json.dumps(report), encoding="utf-8"
                    )
                return __import__("subprocess").CompletedProcess(argv, 0, b"", b"")

            env = {
                "PATH": "/usr/bin:/bin",
                "npm_config_globalconfig": str(root / "untrusted-global-npmrc"),
                "npm_config_userconfig": str(root / "untrusted-user-npmrc"),
                "JAVA_HOME": str(java.parent.parent),
                "LEXIFLOW_RELEASE_GRADLE_CACHE": str(cache),
                "LEXIFLOW_RELEASE_NPM_CACHE": str(npm),
                "LEXIFLOW_REDIS_TEST_ENDPOINT": "https://isolated.invalid/private-endpoint",
            }
            with patch.object(artifacts, "_run", side_effect=fake_run):
                built = artifacts.build_local_inputs(repo, scratch, env)
            self.assertEqual(
                set(built), {"home", "fixtures", "artifact_root", "producer"}
            )
            self.assertIs(built["producer"]["formalReleaseEligible"], False)
            self.assertEqual(
                {row["file"] for row in built["producer"]["datasets"]},
                {"dataset-a.zip", "dataset-b.zip"},
            )

    def test_formal_license_assertion_is_rejected(self):
        # 实际消费者必须拒绝 producer 声称合成资料可正式分发。
        from scripts.checks.release.source.check_synthetic_release_lifecycle import (
            ConsumerError,
        )

        with self.assertRaisesRegex(ConsumerError, "synthetic-producer-result-invalid"):
            self._build_synthetic_result(formal=True)


class TestSyntheticBuilderContract(unittest.TestCase):
    def test_single_runtime_descriptor_binds_each_distinct_dataset(self):
        import subprocess

        root = Path(__file__).resolve().parents[2]
        script = r"""
import { validateSyntheticInput, syntheticDescriptor } from './ops/release/test_tools/build-synthetic-release-candidates.mjs';
const rows = ['a','b'].map((letter,index) => ({file:`dataset-${letter}.zip`,bytes:3,sha256:String(index+1).repeat(64),datasetVersion:index+1,preparationPolicy:'lexiflow.deterministic-preparation.priority-v2'}));
const request = {scratchDirectory:'/tmp/synthetic',endpoint:'unix:///tmp/private.sock',podmanBindingSha256:'a'.repeat(64),datasets:rows};
validateSyntheticInput(request);
let duplicateRejected=false; try { validateSyntheticInput({...request,datasets:[rows[0],{...rows[1],datasetVersion:rows[0].datasetVersion}]}); } catch { duplicateRejected=true; }
const descriptor=syntheticDescriptor({softwareVersion:'1.2.3',sourceCommit:'f'.repeat(40)},[],[],rows[0],'e'.repeat(64));
process.stdout.write(JSON.stringify({duplicateRejected,descriptor}));
"""
        completed = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=root,
            env={
                "PATH": os.environ.get("PATH", os.defpath),
                "HOME": os.environ.get("HOME", ""),
            },
            check=True,
            capture_output=True,
            timeout=15,
        )
        result = json.loads(completed.stdout)
        self.assertTrue(result["duplicateRejected"])
        descriptor = result["descriptor"]
        self.assertEqual(descriptor["platforms"], ["linux/arm64"])
        self.assertEqual(descriptor["dataset"]["releaseId"], "synthetic-" + "1" * 64)
        self.assertEqual(descriptor["dataset"]["ruleId"], "synthetic-no-model")
        self.assertEqual(descriptor["apiContract"], "caption-hints.v5")
        self.assertEqual(descriptor["sqlVersion"], "e" * 64)
        self.assertEqual(
            [item["role"] for item in descriptor["artifacts"]], ["dataset"]
        )


class TestBuildSourceIdentity(unittest.TestCase):
    def test_shared_identity_selects_resolved_snapshot_paths(self):
        import subprocess

        version = "2.0.0-SNAPSHOT.20261006.gabc1234"
        result = subprocess.CompletedProcess(
            [],
            0,
            json.dumps({"softwareVersion": version, "sourceCommit": "a" * 40}).encode(),
            b"",
        )
        with patch.object(artifacts, "_run", return_value=result) as run:
            self.assertEqual(
                (version, "a" * 40), artifacts._source_identity(Path("/synthetic"), {})
            )
        self.assertEqual(
            ["node", "ops/release/integrity/source-build-identity.mjs", "--release"],
            run.call_args.args[0],
        )

    def test_source_identity_rejects_unsafe_output_paths(self):
        import subprocess

        from scripts.checks.release.source.check_synthetic_release_lifecycle import (
            ConsumerError,
        )

        for payload in [
            b"null",
            b"{}",
            b"not json",
            json.dumps(
                {"softwareVersion": "../../private", "sourceCommit": "a" * 40}
            ).encode(),
        ]:
            with (
                patch.object(
                    artifacts,
                    "_run",
                    return_value=subprocess.CompletedProcess([], 0, payload, b""),
                ),
                self.assertRaises(ConsumerError),
            ):
                artifacts._source_identity(Path("/synthetic"), {})


class TestFixedSyntheticBridge(unittest.TestCase):
    """验证唯一 stdin 请求、归属和真实 marker 摘要，生产不接受 executor 注入。"""

    def test_single_anonymous_bridge_and_owned_result(self):
        self._produce()

    def test_changed_candidate_marker_rejected(self):
        from scripts.checks.release.source.check_synthetic_release_lifecycle import (
            ConsumerError,
        )

        with self.assertRaisesRegex(ConsumerError, "synthetic-bridge-result-invalid"):
            self._produce(corrupt=True)

    def test_foreign_candidate_directory_rejected(self):
        from scripts.checks.release.source.check_synthetic_release_lifecycle import (
            ConsumerError,
        )

        with self.assertRaisesRegex(ConsumerError, "synthetic-bridge-result-invalid"):
            self._produce(foreign=True)

    def test_failure_details_cannot_override_process_failure_or_leak_output(self):
        from dataclasses import replace

        row = {"phase": "image-save", "cleanup": "PASS"}
        message = {"status": "FAIL", "generations": [row]}
        failed = artifacts.release_process.ProcessFacts(
            1, json.dumps(message).encode(), b"/private/secret", False, False, True
        )
        for facts in (
            replace(failed, timed_out=True),
            replace(failed, overflow=True),
            replace(failed, cleanup_succeeded=False),
            replace(failed, returncode=0),
            replace(failed, returncode=7),
            replace(failed, stdout=b'{"status":"PASS",' + failed.stdout[1:]),
            replace(failed, stdout=b"/private/secret"),
            *(replace(failed, stdout=json.dumps({**message, "generations": rows}).encode())
              for rows in (
                  [{**row, "detail": "/private/secret"}],
                  [{**row, "phase": "/private/secret"}],
                  [{**row, "phase": "image-cleanup"}],
                  [row, row],
                  [row, row, row],
              )),
        ):
            with self.subTest(facts=facts), self.assertRaises(artifacts.ConsumerError) as raised:
                self._produce(facts=facts)
            self.assertEqual(raised.exception.status, "FAIL")
            self.assertEqual(raised.exception.generations, [])
            self.assertNotIn("secret", str(raised.exception))

    def test_post_build_drift_still_blocks_and_retains_cleanup_failure(self):
        raw = b'{"status":"FAIL","generations":[{"phase":"image-cleanup","cleanup":"BLOCKED"}]}'
        facts = artifacts.release_process.ProcessFacts(1, raw, b"", False, False, True)
        with self.assertRaisesRegex(artifacts.ConsumerError, "release-docker-binding-changed") as raised:
            self._produce(facts=facts, drift=True)
        self.assertEqual(raised.exception.generations, [{
            "generation": 1, "status": "FAIL", "phase": "image-cleanup",
            "code": "IMAGE_CLEANUP_UNPROVEN", "cleanup": "BLOCKED",
        }])

    def _produce(self, *, corrupt=False, foreign=False, facts=None, drift=False):
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            repo, scratch = root / "repo", root / "scratch"
            scratch.mkdir()
            for name, data in (
                (
                    "backend/product/api/build/release/boot/api-release-runtime.jar",
                    b"jar",
                ),
                (
                    "tmp/releases/2.0.0/" + "a" * 40 + "/lexiflow-extension-2.0.0.zip",
                    b"zip",
                ),
            ):
                file = repo / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(data)
            sql = repo / "infra/sqlite/schema.sql"
            sql.parent.mkdir(parents=True, exist_ok=True)
            sql.write_bytes(b"schema")
            for name in ("artifacts", "home"):
                (scratch / name).mkdir()
            rows = [
                {
                    "file": name,
                    "bytes": 3,
                    "sha256": str(i) * 64,
                    "datasetVersion": i,
                    "preparationPolicy": "lexiflow.deterministic-preparation.priority-v2",
                }
                for i, name in enumerate(("dataset-a.zip", "dataset-b.zip"), 1)
            ]
            built = {
                "home": scratch / "home",
                "artifact_root": scratch / "artifacts",
                "producer": {"datasets": rows},
            }
            from scripts.checks.release.source.check_synthetic_release_lifecycle import PinnedEngine
            binding = PinnedEngine(SimpleNamespace(endpoint="unix:///synthetic.sock"), "b" * 64)

            def bridge(argv, cwd, env, timeout, limit, *, input_stream):
                self.assertEqual((timeout, limit), (3600, 1_048_576))
                self.assertEqual(
                    argv,
                    [
                        "node",
                        str(
                            repo
                            / "ops/release/test_tools/build-synthetic-release-candidates.mjs"
                        ),
                    ],
                )
                self.assertEqual(
                    json.load(input_stream),
                    {
                        "scratchDirectory": str(scratch),
                        "endpoint": binding.endpoint,
                        "podmanBindingSha256": binding.digest,
                        "datasets": rows,
                    },
                )
                if facts is not None:
                    return facts
                parent = root if foreign else scratch / "synthetic-releases"
                parent.mkdir(exist_ok=True)
                candidates = []
                marker = json.dumps(
                    {
                        "kind": "lexiflow-release-candidate",
                        "softwareVersion": "2.0.0",
                        "sourceCommit": "a" * 40,
                        "buildIdentity": {
                            "softwareVersion": "2.0.0",
                            "sourceCommit": "a" * 40,
                            "dirty": False,
                        },
                    }
                ).encode()
                for i in range(2):
                    target = parent / f"candidate-{i}"
                    target.mkdir()
                    (target / "candidate.json").write_bytes(
                        marker + (b" " if corrupt else b"")
                    )
                    candidates.append(
                        {
                            "candidateDirectory": str(target),
                            "candidateSha256": hashlib.sha256(marker).hexdigest(),
                        }
                    )
                stdout = json.dumps(
                    {
                        "candidates": candidates,
                        "datasets": [
                            {"version": row["datasetVersion"], "sha256": row["sha256"]}
                            for row in rows
                        ],
                        "softwareVersion": "2.0.0",
                        "apiContract": "caption-hints.v5",
                    }
                ).encode()
                return artifacts.release_process.ProcessFacts(0, stdout, b"", False, False, True)

            with (
                patch.object(artifacts, "build_local_inputs", return_value=built),
                patch("ops.release.host_resources.release_docker_preflight.candidate_podman_binding",
                      return_value=binding.digest),
                patch.object(
                    artifacts, "_source_identity", return_value=("2.0.0", "a" * 40)
                ),
                patch(
                    "ops.release.host_resources.release_docker_preflight.recheck",
                    side_effect=[SimpleNamespace(status="PASS"),
                                 SimpleNamespace(status="FAIL" if drift else "PASS")],
                ),
                patch.object(artifacts.release_process, "run_owned", side_effect=bridge) as run,
            ):
                result = artifacts.produce_candidates(repo, scratch, {}, binding)
            run.assert_called_once()
            self.assertIs(result["formalReleaseEligible"], False)
            self.assertEqual(len(result["releaseCandidates"]), 2)
