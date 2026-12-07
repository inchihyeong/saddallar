#!/usr/bin/env python3
"""Offline tests for exact-name runtime generation pruning."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "k3s/runtime/scripts/prune-runtime-generations.sh"


FAKE_KUBECTL = r'''#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

fixture = json.loads(Path(os.environ["PRUNE_FIXTURE"]).read_text())
audit_path = Path(os.environ["PRUNE_AUDIT"])
delete_log = Path(os.environ["PRUNE_DELETE_LOG"])
args = sys.argv[1:]

def option(name):
    if name not in args:
        return ""
    index = args.index(name)
    return args[index + 1] if index + 1 < len(args) else ""

def fail():
    raise SystemExit(1)

if "-o" in args and option("-o") in ("yaml", "json"):
    with audit_path.open("a") as stream:
        stream.write("secret content format requested\n")
    fail()

command_index = next((index for index, value in enumerate(args) if value in ("get", "delete")), -1)
if command_index < 0:
    fail()

if args[command_index] == "delete":
    kind, name = args[command_index + 1], args[command_index + 2]
    with delete_log.open("a") as stream:
        stream.write(f"{kind}/{name}\n")
    print(f"{kind}/{name} deleted")
    raise SystemExit(0)

if args[command_index] != "get":
    fail()

kind = args[command_index + 1]
target = ""
if command_index + 2 < len(args) and not args[command_index + 2].startswith("-"):
    target = args[command_index + 2]
output = option("-o")
jsonpath = output.removeprefix("jsonpath=")
runtime_component_template = (
    'go-template={{ index .metadata.labels "saddallar.io/runtime-component" }}'
)

if kind == "deployment":
    if target == "backend":
        if fixture.get("missing_current"):
            fail()
        if "configMapRef.name" in jsonpath:
            print(fixture["current_backend_config"])
        elif "secretRef.name" in jsonpath:
            print(fixture["current_backend_secret"])
        elif "SPRING_DATA_REDIS_PASSWORD" in jsonpath:
            print(fixture["current_backend_redis"])
        else:
            fail()
        raise SystemExit(0)
    if target == "redis":
        if fixture.get("missing_current"):
            fail()
        if "REDIS_PASSWORD" in jsonpath:
            print(fixture["current_redis"])
        else:
            fail()
        raise SystemExit(0)
    fail()

if kind not in ("configmap", "secret"):
    fail()

resources = fixture["resources"].get(kind, {})
if not target:
    selector = option("-l")
    component = selector.split("=", 1)[1] if "=" in selector else ""
    for name, resource in resources.items():
        if resource["component"] == component:
            print(f"{kind}/{name}")
    raise SystemExit(0)

resource = resources.get(target)
if resource is None:
    fail()
if jsonpath == "{.metadata.creationTimestamp}":
    print(resource["timestamp"])
elif output == runtime_component_template:
    print(resource["component"])
elif output == "name":
    print(f"{kind}/{target}")
else:
    fail()
'''


def fixture(current_is_old=False):
    config = {}
    backend_secret = {}
    redis_secret = {}
    for index in range(5):
        timestamp = f"2026-09-20T00:0{index}:00Z"
        config[f"saddallar-backend-config-{chr(65 + index)}"] = {
            "component": "backend",
            "timestamp": timestamp,
        }
        backend_secret[f"saddallar-backend-secret-{chr(65 + index)}"] = {
            "component": "backend",
            "timestamp": timestamp,
        }
        redis_secret[f"saddallar-redis-secret-{chr(65 + index)}"] = {
            "component": "redis",
            "timestamp": timestamp,
        }

    current_index = 0 if current_is_old else 4
    return {
        "current_backend_config": f"saddallar-backend-config-{chr(65 + current_index)}",
        "current_backend_secret": f"saddallar-backend-secret-{chr(65 + current_index)}",
        "current_backend_redis": f"saddallar-redis-secret-{chr(65 + current_index)}",
        "current_redis": f"saddallar-redis-secret-{chr(65 + current_index)}",
        "resources": {
            "configmap": {
                **config,
                "saddallar-backend-config": {
                    "component": "backend",
                    "timestamp": "2026-01-01T00:00:00Z",
                },
                "unrelated-config": {
                    "component": "backend",
                    "timestamp": "2026-09-21T00:00:00Z",
                },
            },
            "secret": {
                **backend_secret,
                **redis_secret,
                "saddallar-backend-secret": {
                    "component": "backend",
                    "timestamp": "2026-01-01T00:00:00Z",
                },
            },
        },
    }


def run_case(temp: Path, data, history=2, mode="--dry-run"):
    fixture_path = temp / "fixture.json"
    audit_path = temp / "audit.log"
    delete_path = temp / "delete.log"
    policy_path = temp / "policy.env"
    fixture_path.write_text(json.dumps(data), encoding="utf-8")
    audit_path.write_text("", encoding="utf-8")
    delete_path.write_text("", encoding="utf-8")
    policy_path.write_text(f"RUNTIME_GENERATION_HISTORY={history}\n", encoding="utf-8")
    fake_dir = temp / "bin"
    fake_dir.mkdir(exist_ok=True)
    fake_path = fake_dir / "kubectl"
    fake_path.write_text(FAKE_KUBECTL, encoding="utf-8")
    fake_path.chmod(0o700)

    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{fake_dir}:{env['PATH']}",
            "KUBE_NAMESPACE": "saddallar",
            "PRUNE_FIXTURE": str(fixture_path),
            "PRUNE_AUDIT": str(audit_path),
            "PRUNE_DELETE_LOG": str(delete_path),
            "RUNTIME_PRUNING_POLICY_FILE": str(policy_path),
        }
    )
    result = subprocess.run(
        [str(SCRIPT), mode],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    deletes = delete_path.read_text(encoding="utf-8").splitlines()
    return result, deletes, audit_path.read_text(encoding="utf-8")


def main():
    script_text = SCRIPT.read_text(encoding="utf-8")
    assert (
        'go-template={{ index .metadata.labels "saddallar.io/runtime-component" }}'
        in script_text
    )
    assert "metadata.labels['saddallar.io/runtime-component']" not in script_text

    with tempfile.TemporaryDirectory(prefix="runtime-prune-test-") as directory:
        temp = Path(directory)

        # A/G: normal retention and dry-run do not delete.
        result, deletes, audit = run_case(temp, fixture())
        assert result.returncode == 0, result.stderr
        assert not deletes
        assert "PRUNE ConfigMap/saddallar-backend-config-A" in result.stdout
        assert "PRUNE Secret/saddallar-backend-secret-A" in result.stdout
        assert "PRUNE Secret/saddallar-redis-secret-A" in result.stdout
        assert not audit

        # H: apply deletes only exact stale hashed candidates.
        result, deletes, audit = run_case(temp, fixture(), mode="--apply")
        assert result.returncode == 0, result.stderr
        assert set(deletes) == {
            "configmap/saddallar-backend-config-A",
            "configmap/saddallar-backend-config-B",
            "secret/saddallar-backend-secret-A",
            "secret/saddallar-backend-secret-B",
            "secret/saddallar-redis-secret-A",
            "secret/saddallar-redis-secret-B",
        }
        assert not audit

        # B/C: stable names are ignored and current is kept even when old.
        result, deletes, _ = run_case(temp, fixture(current_is_old=True), mode="--apply")
        assert result.returncode == 0, result.stderr
        assert "KEEP current ConfigMap/saddallar-backend-config-A" in result.stdout
        assert "configmap/saddallar-backend-config-A" not in deletes
        assert "configmap/saddallar-backend-config" not in deletes

        # I: history=0 retains only each current generation.
        result, deletes, _ = run_case(temp, fixture(), history=0, mode="--apply")
        assert result.returncode == 0, result.stderr
        assert len(deletes) == 12
        assert "configmap/saddallar-backend-config-E" not in deletes
        assert "secret/saddallar-redis-secret-E" not in deletes

        # D: Redis reference mismatch fails before any delete.
        mismatch = fixture()
        mismatch["current_backend_redis"] = "saddallar-redis-secret-C"
        result, deletes, _ = run_case(temp, mismatch, mode="--apply")
        assert result.returncode != 0
        assert not deletes

        # E: missing current resource fails before any delete.
        missing = fixture()
        missing["missing_current"] = True
        result, deletes, _ = run_case(temp, missing, mode="--apply")
        assert result.returncode != 0
        assert not deletes

        # F: invalid retention policy fails before any delete.
        result, deletes, _ = run_case(temp, fixture(), history=11, mode="--apply")
        assert result.returncode != 0
        assert not deletes

    print("Runtime generation pruning offline tests: PASS")


if __name__ == "__main__":
    main()
