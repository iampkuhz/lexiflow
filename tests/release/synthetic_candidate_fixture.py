"""干净的合成源码、两代输入及只接收显式目标的进程替身。"""

import hashlib
import json
import os
import shlex
import shutil
import subprocess
import uuid
from pathlib import Path

from scripts.checks.release.source.frozen_source_fixture import consume_verify_snapshot
from scripts.verification.execution.check_runner import (
    resolve_child_check,
    snapshot_check_inputs,
)


def prepare(root: Path, endpoint: str) -> tuple[Path, dict, dict]:
    """仅替换本机构件和主机，真实执行 build、assemble、verify 与安装入口。"""
    repo = Path(__file__).resolve().parents[2]
    parent = root / "source-parent"
    parent.mkdir(mode=0o700)
    check = resolve_child_check(repo, "eng.release.lifecycle-runtime")
    fixture = consume_verify_snapshot(
        repo,
        {"run_id": str(uuid.uuid4()), "check_id": check["check_id"]},
        snapshot_check_inputs(repo, check),
        parent,
    )
    source = Path(fixture["fixture"])
    (source / "extension/dist").mkdir()
    jar = source / "backend/product/api/build/release/boot/api-release-runtime.jar"
    jar.parent.mkdir(parents=True)
    subprocess.run(
        [
            "node",
            "--input-type=module",
            "-e",
            """
import fs from 'node:fs';
import { jarBytes } from './ops/release/tests/zip-fixture.mjs';
import { resolveCleanBuildIdentity } from './ops/release/integrity/source-build-identity.mjs';
fs.writeFileSync(process.argv[1], jarBytes(resolveCleanBuildIdentity(process.cwd()), fs.readFileSync('infra/sqlite/schema.sql')));
""",
            str(jar),
        ],
        cwd=source,
        check=True,
        timeout=15,
    )
    (root / "artifacts").mkdir()
    data = root / "producer-output/synthetic-datasets"
    data.mkdir(parents=True)
    rows = []
    for version, name in enumerate(("dataset-a.zip", "dataset-b.zip"), 21):
        payload = json.dumps({"version": version}).encode()
        (data / name).write_bytes(payload)
        rows.append(
            {
                "file": name,
                "datasetVersion": version,
                "bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "preparationPolicy": "lexiflow.deterministic-preparation.priority-v2",
            }
        )
    bases = json.loads((source / "ops/docker/base-images.json").read_bytes())
    base = next(
        x["javaRuntime"] for x in bases["baseImages"] if x["platform"] == "linux/arm64"
    )
    (root / "host.json").write_text(json.dumps({"endpoint": endpoint, "base": base}))
    node = shlex.quote(shutil.which("node"))
    engine = shlex.quote(str(repo / "tests/release/synthetic-engine.mjs"))
    tools = root / "bin"
    docker = tools / "docker"
    docker.rename(tools / "preflight")
    docker.write_text(f"""#!/bin/sh
if [ "$1" = --config ]; then exec {node} {engine} "$@"; fi
exec {shlex.quote(str(tools / "preflight"))} "$@"
""")
    docker.chmod(0o700)
    wrapper = tools / "node"
    wrapper.write_text(f"""#!/bin/sh
case "$1" in
  *check-podman-candidate-lifecycle.mjs|*build-synthetic-release-candidates.mjs) exec {node} --import {engine} "$@" ;;
  *) exec {node} "$@" ;;
esac
""")
    wrapper.chmod(0o700)
    env = {
        "PATH": str(tools) + os.pathsep + os.environ["PATH"],
        "LEXIFLOW_RELEASE_ARM64_DOCKER_HOST": endpoint,
        "DOCKER_HOST": "unix:///daily",
        "CONTAINER_HOST": "unix:///daily",
        "NODE_OPTIONS": "--untrusted-option",
        "PRIVATE_TOKEN": "must-not-pass",
    }
    return (
        source,
        env,
        {
            "home": root,
            "artifact_root": root / "artifacts",
            "producer": {"datasets": rows},
        },
    )
