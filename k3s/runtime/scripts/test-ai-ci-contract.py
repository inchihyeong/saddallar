#!/usr/bin/env python3
"""Static CI contract checks for Agent/MCP generated environment delivery."""

from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[3]
COMMON = ROOT / ".gitlab" / "common.yml"
AGENT = ROOT / ".gitlab" / "agent-server.yml"
MCP = ROOT / ".gitlab" / "mcp-server.yml"
MATERIALIZER = ROOT / "k3s" / "runtime" / "scripts" / "materialize-ai-runtime-inputs.sh"
CLEANER = ROOT / "k3s" / "runtime" / "scripts" / "cleanup-ai-runtime-inputs.sh"
DEPLOYER = ROOT / "k3s" / "runtime" / "scripts" / "deploy-ai-runtime.sh"


PUSH = '$CI_COMMIT_BRANCH == "Dev" && $CI_PIPELINE_SOURCE == "push"'


def push_rules(job: dict) -> list:
    return [rule for rule in job["rules"] if rule.get("if", "").startswith(PUSH)]


def main() -> None:
    common = yaml.safe_load(COMMON.read_text(encoding="utf-8"))
    agent = yaml.safe_load(AGENT.read_text(encoding="utf-8"))["agent-deploy"]
    mcp = yaml.safe_load(MCP.read_text(encoding="utf-8"))["mcp-deploy"]

    before_script = "\n".join(common[".runtime-bash-deploy"]["before_script"])
    assert "apk add --no-cache bash" in before_script
    assert 'kubectl config use-context "$KUBE_CONTEXT"' in before_script
    for job, service, variable in (
        (agent, "agent-server", "AGENT_PROD_SECRET_ENV"),
        (mcp, "mcp-server", "MCP_PROD_SECRET_ENV"),
    ):
        assert ".runtime-bash-deploy" in job["extends"]
        assert job["resource_group"] == "runtime-deploy"
        # Phase 7: Dev push deploys automatically unless DEPLOY_FREEZE is on.
        freeze, auto = push_rules(job)
        assert freeze["if"] == PUSH + ' && $DEPLOY_FREEZE == "true"'
        assert (freeze["when"], freeze["allow_failure"]) == ("manual", False)
        assert auto["if"] == PUSH and auto["when"] == "on_success" and "allow_failure" not in auto
        assert freeze["changes"] == auto["changes"]
        assert job["allow_failure"] == {"exit_codes": [3]}
        script = "\n".join(job["script"])
        assert "deploy-ai-runtime.sh" in script
        assert service in script
        assert "kubectl apply" not in script
        assert "<<<" not in script and "[[" not in script and "pipefail" not in script
        assert variable in MATERIALIZER.read_text(encoding="utf-8")

    # Tests run against uv.lock and fail if it is stale; images install
    # exactly uv.lock (not the newest versions pyproject ranges allow).
    import re
    for service, test_job_name in (("agent-server", "agent-test"), ("mcp-server", "mcp-test")):
        ci = yaml.safe_load((ROOT / ".gitlab" / f"{service}.yml").read_text(encoding="utf-8"))
        test_job = ci[test_job_name]
        assert "uv sync --locked --dev" in test_job["script"], test_job_name
        assert re.search(r"^ghcr\.io/astral-sh/uv:[0-9.]+-python3\.14-.*@sha256:[0-9a-f]{64}$", test_job["image"]["name"])
        assert not any("pip install" in line for line in test_job.get("before_script", []) + test_job["script"])
        dockerfile = (ROOT / "AI" / service / "Dockerfile").read_text(encoding="utf-8")
        assert re.search(r"^COPY --from=ghcr\.io/astral-sh/uv:[0-9.]+@sha256:[0-9a-f]{64} /uv /usr/local/bin/uv$",
                         dockerfile, re.M), service
        assert f"COPY {service}/pyproject.toml {service}/uv.lock ./" in dockerfile, service
        assert "uv sync --frozen --no-dev --no-install-project" in dockerfile, service
        assert "UV_PYTHON_DOWNLOADS=never" in dockerfile and "pip install" not in dockerfile, service
        # The uv binary in the image and in the test job are the same release.
        test_uv = re.search(r"uv:([0-9.]+)-python", test_job["image"]["name"]).group(1)
        image_uv = re.search(r"astral-sh/uv:([0-9.]+)@", dockerfile).group(1)
        assert test_uv == image_uv, (service, test_uv, image_uv)

    for script in (MATERIALIZER, CLEANER, DEPLOYER):
        text = script.read_text(encoding="utf-8")
        assert text.startswith("#!/usr/bin/env bash\n")
        assert "set -euo pipefail" in text
        assert "umask 077" in text
    deployer = DEPLOYER.read_text(encoding="utf-8")
    for fragment in (
        "materialize-ai-runtime-inputs.sh",
        "cleanup-ai-runtime-inputs.sh",
        'DEPLOYMENT_NAMES=("agent-server" "agent-worker")',
        'DEPLOYMENT_NAMES=("mcp-server")',
        "kustomize build",
        "--dry-run=client",
        "kubectl apply",
        'for index in "${!DEPLOYMENT_NAMES[@]}"',
        "rollout status",
        "ConfigMap reference is not hashed",
        "Secret reference is not hashed",
        "cleanup_ai_runtime",
    ):
        assert fragment in deployer, fragment

    print("AI CI environment delivery contract: PASS")


if __name__ == "__main__":
    main()
