"""发布运行器 Docker 预检的合成边界测试；不连接用户 Docker。"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import os
import shlex
import shutil
import signal
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from unittest.mock import patch

from ops.release.host_resources import release_docker_preflight as preflight_module


class _UnixHttpServer(socketserver.UnixStreamServer):
    daemon_threads = True


class ReleaseDockerPreflightTest(unittest.TestCase):
    """验证只读 Docker 预检、固定输出及身份漂移。"""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="lfpf-")).resolve()
        self._cleanup_diagnostic: str | None = None
        self.addCleanup(self._cleanup_fixture)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.socket_path = self.root / "docker.sock"
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.socket.bind(str(self.socket_path))
        self.log = self.root / "argv.jsonl"
        self.info = {
            "ID": "daemon-123",
            "OSType": "linux",
            "Architecture": "arm64",
            "ServerVersion": "27.0",
        }
        self.mode = "ok"
        self._write_cli()
        # The legacy fake CLI fixture is an explicitly classified synthetic Docker
        # daemon; real Unix HTTP API classification is covered by focused tests.
        self._engine_classification = patch.object(
            preflight_module, "_engine_identity", return_value=("docker", None)
        )
        self._engine_classification.start()
        self.addCleanup(self._engine_classification.stop)
        self.environment = {
            "PATH": os.pathsep.join(
                (str(self.bin), str(Path(sys.executable).parent), "/usr/bin", "/bin")
            ),
            "HOME": str(self.root),
            "DOCKER_HOST": f"unix://{self.socket_path}",
        }
        self.addCleanup(self._cleanup_recorded_descendant)

    def tearDown(self) -> None:
        self.socket.close()

    def _cleanup_fixture(self) -> None:
        if self._cleanup_diagnostic is None:
            shutil.rmtree(self.root, ignore_errors=True)

    def _cleanup_recorded_descendant(self) -> None:
        """只清理 fake CLI 明确记录的 synthetic child。"""
        record_path = self.root / "child.pid"
        if not record_path.exists():
            return
        try:
            record = json.loads(record_path.read_text(encoding="utf-8"))
            pid = int(record["child_pid"])
            pgid = int(record["process_group"])
        except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
            self._preserve_cleanup_diagnostic("invalid-child-record")
            return
        try:
            if os.getpgid(pid) != pgid:
                self._preserve_cleanup_diagnostic("child-process-group-changed")
                return
        except ProcessLookupError:
            return
        except (PermissionError, OSError):
            self._preserve_cleanup_diagnostic("child-process-group-unavailable")
            return
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        except (PermissionError, OSError):
            self._preserve_cleanup_diagnostic("child-terminate-denied")
            return
        if self._wait_pid_gone(pid, 0.5):
            return
        try:
            if os.getpgid(pid) != pgid:
                self._preserve_cleanup_diagnostic("child-process-group-changed")
                return
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            return
        except (PermissionError, OSError):
            self._preserve_cleanup_diagnostic("child-kill-denied")
            return
        if not self._wait_pid_gone(pid, 1):
            self._preserve_cleanup_diagnostic("child-still-live-after-kill")

    @staticmethod
    def _wait_pid_gone(pid: int, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            except (PermissionError, OSError):
                return False
            process_stat = Path(f"/proc/{pid}/stat")
            try:
                if process_stat.exists() and process_stat.read_text().split()[2] == "Z":
                    return True
            except OSError:
                pass
            time.sleep(0.02)
        return False

    def _preserve_cleanup_diagnostic(self, reason: str) -> None:
        self._cleanup_diagnostic = reason
        diagnostic = self.root / "cleanup-diagnostic.json"
        diagnostic.write_text(
            json.dumps(
                {
                    "reason": reason,
                    "child_record": str(self.root / "child.pid"),
                },
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        self.fail(f"synthetic child cleanup unresolved; evidence retained: {self.root}")

    def _write_cli(self) -> None:
        if self.mode == "hang":
            # 挂起夹具只需真实后代，不让 Python 启动时间消耗固定的一秒预算。
            source = f"""#!/bin/sh
/bin/sleep 60 &
child=$!
printf '{{"child_pid":%s,"process_group":%s}}\\n' "$child" "$$" > {shlex.quote(str(self.root / "child.pid"))}
wait "$child"
"""
            path = self.bin / "docker"
            path.write_text(source, encoding="utf-8")
            path.chmod(0o755)
            return
        source = f"""#!{sys.executable}
import json, os, sys, time, subprocess
args = sys.argv[1:]
with open({str(self.log)!r}, "a", encoding="utf-8") as stream:
    stream.write(json.dumps(args) + "\\n")
mode = {self.mode!r}
if "API_TOKEN" in os.environ:
    open({str(self.root / "token-leaked")!r}, "w").write("unexpected")
if mode == "orphan":
    child = subprocess.Popen(
        ["sleep", "60"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    with open({str(self.root / "child.pid")!r}, "w") as stream:
        json.dump({{"child_pid": child.pid, "process_group": os.getpgrp()}}, stream)
elif mode == "large":
    sys.stdout.write("x" * (256 * 1024 + 1))
elif mode == "fail-secret":
    sys.stderr.write("do-not-leak-secret")
    sys.exit(1)
elif "info" in args:
    info = {self.info!r}
    print("|".join(
        json.dumps(info.get(key))
        for key in ("ID", "OSType", "Architecture", "ServerVersion")
    ))
elif "compose" in args:
    if mode == "compose-fail": sys.exit(1)
    print("Docker Compose version v2")
"""
        path = self.bin / "docker"
        path.write_text(source, encoding="utf-8")
        path.chmod(0o755)

    def _wait_for_hang_fixture(self, original_popen, *args, **kwargs):
        """让真实 Popen 在运行预算开始前完成有界、可验证的夹具握手。"""
        process = original_popen(*args, **kwargs)
        record_path = self.root / "child.pid"
        deadline = time.monotonic() + 3.0
        try:
            while time.monotonic() < deadline:
                try:
                    record = json.loads(record_path.read_text(encoding="utf-8"))
                    child_pid = int(record["child_pid"])
                    process_group = int(record["process_group"])
                    if process_group != process.pid:
                        raise AssertionError("hang fixture process group mismatch")
                    if os.getpgid(child_pid) != process.pid:
                        raise AssertionError("hang fixture child is not in owned group")
                    os.kill(child_pid, 0)
                    return process
                except FileNotFoundError:
                    pass
                except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                    raise AssertionError("hang fixture readiness record is invalid")
                time.sleep(0.01)
            raise AssertionError("hang fixture readiness handshake timed out")
        except BaseException:
            # This group is the actual Popen we created, not an inferred PID.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait(timeout=1)
            raise

    def _preflight_with_ready_hang_fixture(self):
        original_popen = subprocess.Popen
        with patch.object(
            preflight_module.release_process.subprocess,
            "Popen",
            side_effect=lambda *args, **kwargs: self._wait_for_hang_fixture(
                original_popen, *args, **kwargs
            ),
        ):
            return self._preflight()

    def _preflight(self):
        return preflight_module.preflight(self.environment)

    def _assert_process_gone(self, pid: int) -> None:
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            process_stat = Path(f"/proc/{pid}/stat")
            if process_stat.exists() and process_stat.read_text().split()[2] == "Z":
                return
            time.sleep(0.02)
        self.fail("timed-out or orphaned child process remained alive")

    def test_pass_binds_socket_daemon_and_uses_only_readonly_argv(self) -> None:
        result = self._preflight()
        self.assertEqual(
            ("PASS", "docker-readonly-preflight-succeeded"),
            (result.status, result.reason),
        )
        self.assertIsNotNone(result.binding)
        commands = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertTrue(commands)
        self.assertTrue(
            all(
                command[:2] == ["--host", f"unix://{self.socket_path}"]
                for command in commands
            )
        )
        self.assertEqual(
            [
                "--host",
                f"unix://{self.socket_path}",
                "info",
                "--format",
                preflight_module._INFO_FORMAT,
            ],
            commands[0],
        )
        self.assertEqual(
            ["--host", f"unix://{self.socket_path}", "compose", "version"],
            commands[1],
        )
        self.assertTrue(
            all(
                not any(
                    token in command for token in ("load", "up", "stop", "rm", "config")
                )
                for command in commands
            )
        )
        self.assertEqual("PASS", preflight_module.recheck(result.binding).status)

    def test_explicit_unix_host_is_required(self) -> None:
        for endpoint in (
            "",
            "tcp://example.invalid:2376",
            "unix:///socket?query=x",
            "unix:///socket#fragment",
        ):
            with self.subTest(endpoint=endpoint):
                invalid = dict(self.environment, DOCKER_HOST=endpoint)
                self.assertEqual(
                    "invalid-host", preflight_module.preflight(invalid).reason
                )
        self.assertFalse(self.log.exists())

    def test_environment_is_filtered_and_values_are_not_returned(self) -> None:
        secret = "do-not-leak-secret"
        result = preflight_module.preflight(dict(self.environment, API_TOKEN=secret))
        self.assertEqual("PASS", result.status)
        rendered = repr(result)
        self.assertNotIn(secret, rendered)
        self.assertNotIn(str(self.socket_path), rendered)
        self.assertFalse((self.root / "token-leaked").exists())
        self.mode = "fail-secret"
        self._write_cli()
        failed = self._preflight()
        self.assertEqual("docker-daemon-unavailable", failed.reason)
        self.assertNotIn(secret, repr(failed))

    def test_context_and_user_config_are_not_discovery_inputs(self) -> None:
        self.environment.update(
            DOCKER_CONTEXT="bad context", DOCKER_CONFIG="/untrusted/config"
        )
        result = self._preflight()
        self.assertEqual("PASS", result.status)
        self.assertEqual({key for key, _ in result.binding.environment}, {"PATH"})
        commands = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertTrue(all("context" not in argv for argv in commands))
        self.environment.pop("DOCKER_HOST")
        with patch.object(preflight_module, "_run_bounded") as run:
            self.assertEqual("invalid-host", self._preflight().reason)
            run.assert_not_called()

    def test_empty_or_missing_path_uses_fixed_search_path(self) -> None:
        for path_entry in ({"PATH": ""}, {}):
            environment = {
                **path_entry,
                "HOME": str(self.root),
                "DOCKER_HOST": f"unix://{self.socket_path}",
            }
            with self.subTest(path_entry=path_entry):
                with patch.object(
                    preflight_module.shutil, "which", return_value=None
                ) as find_cli:
                    result = preflight_module.preflight(environment)
                self.assertEqual("docker-cli-missing", result.reason)
                find_cli.assert_called_once_with("docker", path="/usr/bin:/bin")

    def test_legal_socket_symlink_is_bound_to_canonical_target(self) -> None:
        alias = self.root / "docker-link.sock"
        alias.symlink_to(self.socket_path)
        self.environment["DOCKER_HOST"] = f"unix://{alias}"
        result = self._preflight()
        self.assertEqual("PASS", result.status)
        self.assertEqual(str(self.socket_path), result.binding.socket_path)
        second = self.root / "replacement.sock"
        replacement = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(replacement.close)
        second.unlink(missing_ok=True)
        replacement.bind(str(second))
        alias.unlink()
        alias.symlink_to(second)
        self.assertEqual(
            "socket-identity-changed",
            preflight_module.recheck(result.binding).reason,
        )
        replacement.close()

    def test_missing_or_non_socket_endpoint_is_blocked(self) -> None:
        self.environment["DOCKER_HOST"] = "unix:///missing/socket"
        self.assertEqual("local-socket-unavailable", self._preflight().reason)

    def test_invalid_daemon_identity_or_missing_fields_is_sanitized(self) -> None:
        self.info["ID"] = "bad id"
        self._write_cli()
        invalid = self._preflight()
        self.assertEqual("docker-info-invalid", invalid.reason)
        self.assertNotIn("bad id", repr(invalid))
        self.info.pop("ServerVersion")
        self._write_cli()
        self.assertEqual("docker-info-invalid", self._preflight().reason)

    def test_only_arm64_daemon_is_supported(self) -> None:
        for arch, expected in (
            ("arm64", "PASS"),
            ("aarch64", "PASS"),
            ("x86_64", "BLOCKED"),
        ):
            self.info["Architecture"] = arch
            self._write_cli()
            self.assertEqual(expected, self._preflight().status)

    def test_compose_failure_is_blocked(self) -> None:
        self.mode = "compose-fail"
        self._write_cli()
        self.assertEqual("compose-unavailable", self._preflight().reason)

    def test_cleanup_failure_is_a_fixed_fail_not_environment_blocked(self) -> None:
        info = b'"daemon-123"|"linux"|"arm64"|"27.0"\n'
        with patch.object(
            preflight_module,
            "_run_bounded",
            side_effect=(
                preflight_module._CommandResult("exited", 0, info),
                preflight_module._CommandResult("cleanup-failed", None, b""),
            ),
        ):
            result = self._preflight()
        self.assertEqual(
            ("FAIL", "docker-process-cleanup-failed"),
            (result.status, result.reason),
        )

        with patch.object(
            preflight_module,
            "_run_bounded",
            return_value=preflight_module._CommandResult("cleanup-failed", None, b""),
        ):
            info_failure = self._preflight()
        self.assertEqual(
            ("FAIL", "docker-process-cleanup-failed"),
            (info_failure.status, info_failure.reason),
        )

        self.environment["DOCKER_HOST"] = f"unix://{self.socket_path}"
        with patch.object(
            preflight_module,
            "_run_bounded",
            side_effect=(
                preflight_module._CommandResult("exited", 0, info),
                preflight_module._CommandResult("cleanup-failed", None, b""),
            ),
        ):
            compose_failure = self._preflight()
        self.assertEqual(
            ("FAIL", "docker-process-cleanup-failed"),
            (compose_failure.status, compose_failure.reason),
        )

    def test_preflight_rejects_socket_identity_drift_during_queries(self) -> None:
        info = os.fstat(self.socket.fileno())
        identity = (str(self.socket_path), info.st_dev, info.st_ino)
        changed = (identity[0], identity[1], identity[2] + 1)
        with patch.object(
            preflight_module,
            "_inspect_socket",
            side_effect=(identity, identity, changed),
        ):
            result = self._preflight()
        self.assertEqual(
            ("FAIL", "socket-identity-changed"), (result.status, result.reason)
        )

    def test_hang_fixture_does_not_depend_on_python_startup(self) -> None:
        self.mode = "hang"
        with patch.object(sys, "executable", str(self.root / "unavailable-python")):
            self._write_cli()
        with patch.object(preflight_module, "_TIMEOUT", 1.0):
            result = self._preflight_with_ready_hang_fixture()
        self.assertEqual("docker-info-unavailable", result.reason)
        record = json.loads((self.root / "child.pid").read_text())
        self._assert_process_gone(record["child_pid"])

    def test_bounded_runner_reaps_timed_out_group_and_hides_output(self) -> None:
        self.mode = "hang"
        self._write_cli()
        # 保留夹具一秒预算和真实进程组回收断言；生产预算仍为三十秒。
        with patch.object(preflight_module, "_TIMEOUT", 1.0):
            result = self._preflight_with_ready_hang_fixture()
        self.assertEqual("docker-info-unavailable", result.reason)
        child_pid = json.loads((self.root / "child.pid").read_text())["child_pid"]
        self._assert_process_gone(child_pid)
        self.mode = "large"
        self._write_cli()
        bounded = preflight_module._run_bounded(
            [str(self.bin / "docker"), "flood"],
            {"PATH": self.environment["PATH"]},
        )
        self.assertEqual("output-limit", bounded.status)
        self.assertEqual(b"", bounded.stdout)

    def test_successful_cli_exit_reaps_pipe_detached_descendant(self) -> None:
        self.mode = "orphan"
        self._write_cli()
        result = preflight_module._run_bounded(
            [str(self.bin / "docker"), "synthetic"],
            {"PATH": self.environment["PATH"]},
        )
        self.assertEqual("exited", result.status)
        child_pid = json.loads((self.root / "child.pid").read_text())["child_pid"]
        self._assert_process_gone(child_pid)

    def test_recheck_detects_daemon_id_drift(self) -> None:
        binding = self._preflight().binding
        self.info["ID"] = "different-daemon"
        self._write_cli()
        self.assertEqual(
            "daemon-identity-changed",
            preflight_module.recheck(binding).reason,
        )

    def _podman_http_server(self):
        self._engine_classification.stop()
        version = {
            "Components": [
                {"Name": "Podman Engine", "Details": {"APIVersion": "5.0.0"}}
            ],
            "ID": "random-compat-id-one",
        }
        info = {
            "host": {
                "os": "linux",
                "arch": "arm64",
                "hostname": "local",
                "security": {"rootless": True},
                "idMappings": {
                    "uidmap": [{"container_id": 0, "host_id": 1000, "size": 1}],
                    "gidmap": [{"container_id": 0, "host_id": 1000, "size": 1}],
                },
            },
            "store": {
                "graphDriverName": "overlay",
                "graphRoot": "/var/lib/containers/storage",
                "runRoot": "/run/user/1/containers",
                "volumePath": "/var/lib/containers/storage/volumes",
                "transientStore": False,
            },
            "version": {"Version": "5.6.2"},
        }
        responses = {"/version": version, "/v5.0.0/libpod/info": info}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                payload = json.dumps(responses[self.path]).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_args):
                pass

        api_path = self.root / "podman-api.sock"
        server = _UnixHttpServer(str(api_path), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"unix://{api_path}", version, info

    def test_two_synthetic_installs_through_real_node_entry(self):
        from scripts.checks.release.source import (
            check_synthetic_release_lifecycle as runtime,
            release_installation_checks as installation,
            release_test_artifact_builder as artifacts,
        )
        from tests.release.synthetic_candidate_fixture import prepare

        endpoint, _, _ = self._podman_http_server()
        fixture, env, inputs = prepare(self.root, endpoint)
        # 同一引擎上另一个构建的匿名镜像，不能计入本次查询或被删除。
        other = self.root / "other-build.json"
        sibling = json.dumps({
            "image": "sha256:" + "c" * 64,
            "labels": {"io.lexiflow.synthetic-build": "other-build"},
        })
        other.write_text(sibling)
        with patch.object(runtime, "_require_supported_host"):
            binding = runtime._binding(env)
        with patch.object(artifacts, "build_local_inputs", return_value=inputs):
            evidence = artifacts.produce_candidates(fixture, self.root, env, binding)
        self.assertFalse((self.root / "built.json").exists())
        self.assertEqual(other.read_text(), sibling)
        result = installation.execute_lifecycle(
            self.root, evidence, binding, env, fixture_root=fixture
        )
        self.assertEqual(result["lifecycleChecks"], 16)
        images = ["sha256:" + row["sha256"] for row in inputs["producer"]["datasets"]]
        self.assertEqual((self.root / "events").read_text().splitlines(), [
            "build " + images[0], "remove " + images[0], "build " + images[1], "remove " + images[1],
            "load " + images[0], "clean 11",
            "load " + images[1], "clean 11",
        ])
        for generation, target, row in zip(result["generations"], evidence["releaseCandidates"],
                                           inputs["producer"]["datasets"], strict=True):
            self.assertEqual(generation["target"]["candidateSha256"], target["candidateSha256"])
            self.assertEqual(generation["target"]["buildIdentity"]["sourceCommit"], evidence["sourceCommit"])
            self.assertTrue(generation["cleanup"]["settled"])
            api = generation["phases"][1]["facts"]["apiIdentity"]
            self.assertEqual(api["datasetVersion"], row["datasetVersion"])
            self.assertEqual(api["publishedDataset"]["sha256"], row["sha256"])

        # 用同版合成候选走正式请求的字节冻结、原 Node 入口及后复核。
        from scripts.checks.release.candidate import check_candidate_installation_lifecycle as actual
        from scripts.verification.execution.check_runner import (
            VERIFY_CHILD_INPUT_SCHEMA, resolve_child_check, snapshot_check_inputs,
        )

        request_file = self.root / "request.json"
        request_file.write_text(json.dumps({
            "target": evidence["releaseCandidates"][1], "podmanBindingSha256": binding.digest,
        }))
        env[actual.REQUEST_ENV] = str(request_file)
        check_id = "eng.release.candidate-runtime"
        with patch.dict(os.environ, {actual.REQUEST_ENV: str(request_file)}):
            snapshot = snapshot_check_inputs(fixture, resolve_child_check(fixture, check_id))
            report = actual.run_consumer(fixture, {"schema_version": VERIFY_CHILD_INPUT_SCHEMA,
                "check_id":check_id, "run_id":"12345678-1234-4234-8234-123456789012",
                "snapshot":snapshot}, env)
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["checks_run"], 8)
        self.assertEqual(report["request_sha256"], hashlib.sha256(request_file.read_bytes()).hexdigest())
        self.assertEqual(report["runtime"]["target"], result["generations"][1]["target"])
        self.assertEqual((self.root / "events").read_text().splitlines()[-2:], ["load " + images[1], "clean 11"])

    def test_failed_synthetic_build_requires_precise_image_cleanup(self):
        from scripts.checks.release.source import (
            check_synthetic_release_lifecycle as runtime,
            release_test_artifact_builder as artifacts,
        )
        from tests.release.synthetic_candidate_fixture import prepare

        endpoint, _, _ = self._podman_http_server()
        fixture, env, inputs = prepare(self.root, endpoint)
        with patch.object(runtime, "_require_supported_host"):
            binding = runtime._binding(env)
        host = self.root / "host.json"
        config = json.loads(host.read_bytes())
        events = self.root / "events"
        image = self.root / "built.json"
        for fault in ("before-iid", "save", "foreign", "wrong-build", "ambiguous", "residue"):
            with self.subTest(fault=fault):
                scratch = self.root / fault
                scratch.mkdir()
                (scratch / "artifacts").mkdir()
                shutil.copytree(self.root / "producer-output", scratch / "producer-output")
                host.write_text(json.dumps({**config, "fault":fault}))
                events.write_text("")
                with (patch.object(artifacts, "build_local_inputs", return_value={
                    **inputs, "artifact_root":scratch / "artifacts"
                }), self.assertRaisesRegex(runtime.ConsumerError, "release-command-failed") as raised):
                    artifacts.produce_candidates(fixture, scratch, env, binding)
                first = "sha256:" + inputs["producer"]["datasets"][0]["sha256"]
                expected = ["build " + first]
                if fault in ("before-iid", "save", "residue"):
                    expected.append("remove " + first)
                self.assertEqual(events.read_text().splitlines(), expected)
                self.assertEqual(image.exists(), fault not in ("before-iid", "save"))
                record, = raised.exception.generations
                self.assertEqual(record["cleanup"], "BLOCKED" if image.exists() else "PASS")
                if fault == "before-iid":
                    self.assertEqual(record["phase"], "image-build")
                image.unlink(missing_ok=True)

    def test_synthetic_failure_report_identifies_generation_phase_and_cleanup(self):
        from scripts.checks.release.source import (
            candidate_runtime,
            check_synthetic_release_lifecycle as runtime,
            release_test_artifact_builder as artifacts,
        )
        from scripts.verification.execution.check_runner import resolve_child_check
        from tests.release.synthetic_candidate_fixture import prepare

        endpoint, _, _ = self._podman_http_server()
        source, env, inputs = prepare(self.root, endpoint)
        repo = Path(__file__).resolve().parents[2]
        check_id = "eng.release.lifecycle-runtime"
        snapshot = runtime.snapshot_check_inputs(repo, resolve_child_check(repo, check_id))
        host = self.root / "host.json"
        config = json.loads(host.read_bytes())
        bounded = runtime._run_bounded

        def local_inputs(fixture, scratch, _env):
            jar = Path("backend/product/api/build/release/boot/api-release-runtime.jar")
            (fixture / jar).parent.mkdir(parents=True)
            shutil.copyfile(source / jar, fixture / jar)
            (fixture / "extension/dist").mkdir()
            (scratch / "artifacts").mkdir()
            shutil.copytree(self.root / "producer-output", scratch / "producer-output")
            return {**inputs, "artifact_root": scratch / "artifacts"}

        def observe(argv, *args, **kwargs):
            data, err = bounded(argv, *args, **kwargs)
            if fault == "version" and argv == ["node", candidate_runtime.CHECKER]:
                result = json.loads(data)
                self.assertEqual(result["status"], "PASS")
                for phase in result["phases"]:
                    api = phase["facts"].get("apiIdentity")
                    if api and api["datasetVersion"] == version:
                        api["datasetVersion"] = 99
                data = json.dumps(result).encode()
            return data, err

        for generation, row in enumerate(inputs["producer"]["datasets"], 1):
            version = row["datasetVersion"]
            for fault, phase, code, cleanup in (
                ("save", "image-save", "IMAGE_SAVE_FAILED", "PASS"),
                ("residue", "image-cleanup", "IMAGE_CLEANUP_UNPROVEN", "BLOCKED"),
                ("version", "dataset-verification", "candidate-published-dataset-mismatch", "PASS"),
            ):
                with self.subTest(generation=generation, fault=fault):
                    host.write_text(json.dumps({**config, "fault": fault, "faultVersion": version}))
                    image = self.root / "built.json"
                    image.unlink(missing_ok=True)
                    envelope = {
                        "schema_version": runtime.VERIFY_CHILD_INPUT_SCHEMA,
                        "run_id": str(uuid.uuid4()), "check_id": check_id, "snapshot": snapshot,
                    }
                    stdin = io.TextIOWrapper(io.BytesIO(json.dumps(envelope).encode()))
                    with (
                        stdin, patch.object(sys, "stdin", stdin),
                        contextlib.redirect_stdout(io.StringIO()) as stdout,
                        patch.dict(os.environ, env),
                        patch.object(runtime, "_require_supported_host"),
                        patch.object(runtime, "_check_environment", return_value=[]),
                        patch.object(artifacts, "build_local_inputs", side_effect=local_inputs),
                        patch.object(runtime, "_run_bounded", side_effect=observe),
                    ):
                        self.assertEqual(runtime.main(), 0)
                    report = json.loads(stdout.getvalue())
                    self.assertEqual(report["status"], "FAIL")
                    self.assertEqual(report["failures"], 1)
                    self.assertEqual(report["run_id"], envelope["run_id"])
                    self.assertEqual(image.exists(), fault == "residue")
                    expected = []
                    if generation == 2:
                        expected.append({
                            "generation": 1, "status": "PASS", "code": None, "cleanup": "PASS",
                            "phase": "final-cleanup" if fault == "version" else "candidate-verified",
                        })
                    expected.append({
                        "generation": generation, "status": "FAIL",
                        "phase": phase, "code": code, "cleanup": cleanup,
                    })
                    self.assertEqual(report.get("generations"), expected)

    def test_candidate_binding_checks_real_socket_and_native_store_across_languages(self):
        endpoint, version, info = self._podman_http_server()
        bind = preflight_module.candidate_podman_binding
        original = bind(endpoint)
        self.assertRegex(original, "^[a-f0-9]{64}$")
        node = subprocess.run(
            ["node", "--input-type=module", "-e", """
import { resolveCandidatePodmanBinding } from './ops/release/workflow/release-execution-environment.mjs';
console.log(resolveCandidatePodmanBinding(process.cwd(),process.env));
"""],
            cwd=Path(__file__).resolve().parents[2],
            env={"PATH": os.environ["PATH"], "LEXIFLOW_RELEASE_ARM64_DOCKER_HOST": endpoint},
            check=True, capture_output=True, text=True, timeout=35,
        )
        self.assertEqual(node.stdout, original + "\n")
        self.assertEqual(node.stderr, "")
        version["ID"] = "random-compat-id-two"
        self.assertEqual(bind(endpoint), original)
        for section, field, value in (
            ("host", "hostname", "other-host"),
            ("store", "graphRoot", "/other/storage"),
            ("store", "volumePath", "/other/volumes"),
            ("store", "runRoot", "/other/runtime"),
        ):
            with patch.dict(info[section], {field: value}):
                self.assertNotEqual(bind(endpoint), original)
        with patch.dict(version, {"Components": [{"Name": "Engine"}]}), self.assertRaises(ValueError):
            bind(endpoint)
        alias = self.root / "alias.sock"
        alias.symlink_to(self.root / "podman-api.sock")
        for invalid in ("", "tcp://localhost", endpoint + "?other", "unix://" + str(alias),
                        endpoint.replace("/podman-api", "/./podman-api")):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                bind(invalid)
        # 同路径、同名主机、相同存储响应，但 socket 已换，禁止复用原绑定。
        (self.root / "podman-api.sock").unlink()
        new, _, _ = self._podman_http_server()
        self.assertEqual(new, endpoint)
        self.assertNotEqual(bind(new), original)

    def test_podman_identity_ignores_compat_id_but_binds_stable_store_facts(
        self,
    ) -> None:
        endpoint, version, info = self._podman_http_server()
        first, error = preflight_module._engine_identity(endpoint)
        version["ID"] = "random-compat-id-two"
        second, second_error = preflight_module._engine_identity(endpoint)
        self.assertIsNone(error)
        self.assertIsNone(second_error)
        self.assertEqual(first, second)
        self.assertTrue(first.startswith("podman:"))
        info["host"]["security"]["rootless"] = False
        changed, changed_error = preflight_module._engine_identity(endpoint)
        self.assertIsNone(changed_error)
        self.assertNotEqual(first, changed)

    def test_podman_api_identity_matches_real_posix_product_encoding(self) -> None:
        """同一原生事实与真实产品函数严格绑定同一固定字节摘要。"""
        endpoint, _version, info = self._podman_http_server()
        source_root = Path(__file__).resolve().parents[2]
        for rootless, map_field in ((True, "0,1000,1;"), (False, "-")):
            with self.subTest(rootless=rootless):
                info["host"]["security"]["rootless"] = rootless
                if not rootless:
                    info["host"]["idMappings"] = {"uidmap": [], "gidmap": []}
                record = (
                    f"linux|arm64|local|{str(rootless).lower()}|present|"
                    f"{map_field}|{map_field}|overlay|/var/lib/containers/storage|"
                    "/run/user/1/containers|/var/lib/containers/storage/volumes|"
                    "false|5.6.2\n"
                )
                (self.bin / "podman").write_text(
                    '#!/bin/sh\n[ "$1" = --url ] && [ "$3" = info ] && '
                    '[ "$4" = --format ] && [ "$#" = 5 ] || exit 1\n'
                    f"printf '%s\\n' '{record.rstrip()}'\n",
                    encoding="ascii",
                )
                (self.bin / "podman").chmod(0o700)
                expected = (
                    "podman:" + hashlib.sha256(record.encode("ascii")).hexdigest()
                )
                identity, error = preflight_module._engine_identity(endpoint)
                self.assertIsNone(error)
                self.assertEqual(expected, identity)
                actual = subprocess.run(
                    [
                        "sh",
                        "-c",
                        '. "$1"; . "$2"; lf_podman_identity_query "$3"',
                        "product-identity",
                        str(
                            source_root
                            / "ops/release/runtime/release-installation-state.sh"
                        ),
                        str(
                            source_root
                            / "ops/release/runtime/release-installation-docker.sh"
                        ),
                        endpoint,
                    ],
                    env={"PATH": self.environment["PATH"], "LC_ALL": "C"},
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=10,
                    check=True,
                )
                self.assertEqual((expected + "\n").encode("ascii"), actual.stdout)

    def test_real_unix_http_fixture_preflight_and_recheck_bind_stable_facts(
        self,
    ) -> None:
        endpoint, version, info = self._podman_http_server()
        environment = dict(self.environment, DOCKER_HOST=endpoint)
        info_output = b'"cli-compat-random-id"|"linux"|"arm64"|"5.6.2"\n'

        def docker_result(_docker, _endpoint, args, _env):
            if args[0] == "info":
                return preflight_module._CommandResult("exited", 0, info_output)
            return preflight_module._CommandResult(
                "exited", 0, b"Docker Compose version\n"
            )

        with patch.object(preflight_module, "_run_docker", side_effect=docker_result):
            result = preflight_module.preflight(environment)
            self.assertEqual(
                ("PASS", "docker-readonly-preflight-succeeded"),
                (result.status, result.reason),
            )
            version["ID"] = "a-different-random-compat-id"
            self.assertEqual("PASS", preflight_module.recheck(result.binding).status)
            info["store"]["graphRoot"] = "/different/store"
            self.assertEqual(
                "daemon-identity-changed",
                preflight_module.recheck(result.binding).reason,
            )

    def test_real_unix_http_docker_classification_keeps_strict_cli_id(self) -> None:
        endpoint, version, _info = self._podman_http_server()
        version["Components"] = [{"Name": "Engine", "Version": "27.0"}]
        environment = dict(self.environment, DOCKER_HOST=endpoint)
        daemon_id = ["docker-id-one"]

        def docker_result(_docker, _endpoint, args, _env):
            if args[0] == "info":
                payload = "|".join(
                    json.dumps(value)
                    for value in (daemon_id[0], "linux", "arm64", "27.0")
                )
                return preflight_module._CommandResult(
                    "exited", 0, payload.encode() + b"\n"
                )
            return preflight_module._CommandResult(
                "exited", 0, b"Docker Compose version\n"
            )

        with patch.object(preflight_module, "_run_docker", side_effect=docker_result):
            result = preflight_module.preflight(environment)
            self.assertEqual("PASS", result.status)
            self.assertEqual("docker-id-one", result.binding.daemon_id)
            daemon_id[0] = "docker-id-two"
            self.assertEqual(
                "daemon-identity-changed",
                preflight_module.recheck(result.binding).reason,
            )

    def test_engine_component_classification_fails_closed(self) -> None:
        self._engine_classification.stop()
        cases = (
            ([], "engine-unrecognized"),
            (
                [{"Name": "Podman Engine"}, {"Name": "Podman Engine"}],
                "engine-component-invalid",
            ),
            ([{"Name": "Mystery Engine"}], "engine-unrecognized"),
            (
                [{"Name": "Podman Engine", "Details": {"APIVersion": "v5"}}],
                "podman-api-invalid",
            ),
        )
        for components, expected in cases:
            with self.subTest(components=components):
                with patch.object(
                    preflight_module,
                    "_unix_api_json",
                    side_effect=({"Components": components}, None),
                ):
                    _identity, error = preflight_module._engine_identity(
                        "unix:///unused"
                    )
                self.assertEqual(expected, error)
        with patch.object(
            preflight_module,
            "_unix_api_json",
            side_effect=({"Components": [{"Name": "Engine"}]},),
        ):
            self.assertEqual(
                ("docker", None), preflight_module._engine_identity("unix:///unused")
            )
        with patch.object(
            preflight_module,
            "_unix_api_json",
            side_effect=(
                {
                    "Components": [
                        {"Name": "Podman Engine", "Details": {"APIVersion": "5.0.0"}}
                    ]
                },
                None,
            ),
        ):
            self.assertEqual(
                "podman-info-unavailable",
                preflight_module._engine_identity("unix:///unused")[1],
            )

    def test_podman_fact_validation_rejects_bad_platform_maps_and_store_facts(
        self,
    ) -> None:
        self._engine_classification.stop()
        endpoint, _version, valid_info = self._podman_http_server()
        api_version = {
            "Components": [
                {"Name": "Podman Engine", "Details": {"APIVersion": "5.0.0"}}
            ]
        }
        cases = (
            ("host.os", lambda data: data["host"].update(os="darwin")),
            ("host.arch", lambda data: data["host"].update(arch=7)),
            ("hostname", lambda data: data["host"].update(hostname=4)),
            (
                "hostname delimiter",
                lambda data: data["host"].update(hostname="bad|host"),
            ),
            (
                "hostname newline",
                lambda data: data["host"].update(hostname="bad\nhost"),
            ),
            ("hostname unicode", lambda data: data["host"].update(hostname="本机")),
            ("rootless", lambda data: data["host"]["security"].update(rootless="true")),
            (
                "idMappings key",
                lambda data: data["host"].update(idMappings={"uids": [], "gids": []}),
            ),
            (
                "mapping size",
                lambda data: data["host"]["idMappings"]["uidmap"][0].update(size=True),
            ),
            ("store path missing", lambda data: data["store"].update(runRoot="")),
            (
                "store path relative",
                lambda data: data["store"].update(graphRoot="relative"),
            ),
            ("store path type", lambda data: data["store"].update(volumePath=[])),
            ("driver type", lambda data: data["store"].update(graphDriverName=1)),
            (
                "driver delimiter",
                lambda data: data["store"].update(graphDriverName="a|b"),
            ),
            ("store delimiter", lambda data: data["store"].update(graphRoot="/a|b")),
            (
                "empty rootless mappings",
                lambda data: data["host"].update(
                    idMappings={"uidmap": [], "gidmap": []}
                ),
            ),
            ("transient type", lambda data: data["store"].update(transientStore=1)),
            ("version type", lambda data: data["version"].update(Version=5)),
        )
        for name, mutate in cases:
            with self.subTest(fact=name):
                info = copy.deepcopy(valid_info)
                mutate(info)
                with patch.object(
                    preflight_module,
                    "_unix_api_json",
                    side_effect=(api_version, info),
                ):
                    _identity, error = preflight_module._engine_identity(endpoint)
                self.assertIn(
                    error, {"podman-info-invalid", "podman-platform-mismatch"}
                )

    def test_unix_api_response_overflow_is_rejected(self) -> None:
        endpoint, _version, _info = self._podman_http_server()
        with patch.object(preflight_module, "_MAX_API_RESPONSE", 16):
            self.assertIsNone(preflight_module._unix_api_json(endpoint, "/version"))

    def test_common_supervision_cleanup_failure_maps_to_fail(self):
        from ops.release.host_resources.release_process_control import ProcessError

        with patch.object(
            preflight_module.release_process,
            "run_owned",
            side_effect=ProcessError("FAIL", "release-process-group-signal-denied"),
        ):
            self.assertEqual("FAIL", self._preflight().status)


if __name__ == "__main__":
    unittest.main()
