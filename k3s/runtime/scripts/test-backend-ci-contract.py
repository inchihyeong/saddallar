#!/usr/bin/env python3
"""Static CI contract checks for the unified Backend generator deployment."""

from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[3]
BACKEND_YAML = ROOT / ".gitlab" / "backend.yml"
RUNTIME_YAML = ROOT / ".gitlab" / "runtime.yml"
DATABASE_YAML = ROOT / ".gitlab" / "database.yml"
COMMON_YAML = ROOT / ".gitlab" / "common.yml"
COMMON_SCRIPT = ROOT / "k3s" / "runtime" / "scripts" / "deploy-backend-runtime.sh"
REDIS_SCRIPT = ROOT / "k3s" / "runtime" / "scripts" / "deploy-redis-runtime.sh"
TEST_ENCRYPTION_KEY = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="


def rules_text(job):
    return "\n".join(str(rule) for rule in job.get("rules", []))


def changes(rule):
    return rule.get("changes", [])


def main():
    backend = yaml.safe_load(BACKEND_YAML.read_text(encoding="utf-8"))
    runtime = yaml.safe_load(RUNTIME_YAML.read_text(encoding="utf-8"))
    database = yaml.safe_load(DATABASE_YAML.read_text(encoding="utf-8"))
    common = yaml.safe_load(COMMON_YAML.read_text(encoding="utf-8"))
    common_script = COMMON_SCRIPT.read_text(encoding="utf-8")
    redis_script = REDIS_SCRIPT.read_text(encoding="utf-8")

    bash_deploy = common[".runtime-bash-deploy"]
    assert bash_deploy["extends"] == ".k8s-deploy"
    bash_before_script = "\n".join(bash_deploy["before_script"])
    assert "apk add --no-cache bash" in bash_before_script
    assert "command -v bash" in bash_before_script
    assert 'kubectl config use-context "$KUBE_CONTEXT"' in bash_before_script

    for job in (
        runtime["redis-deploy"],
        backend["backend-deploy"],
        backend["backend-config-deploy"],
    ):
        assert ".runtime-bash-deploy" in job["extends"]
        assert "before_script" not in job

    redis_job = runtime["redis-deploy"]
    assert redis_job["extends"] == [".runtime-bash-deploy", ".redis-deploy-rules"]
    redis_inline = "\n".join(redis_job["script"])
    assert "deploy-redis-runtime.sh" in redis_inline
    assert "<<<" not in redis_inline
    assert "[[" not in redis_inline
    assert "local " not in redis_inline
    assert "pipefail" not in redis_inline
    assert "kubectl apply" not in redis_inline
    assert redis_script.startswith("#!/usr/bin/env bash\n")
    for fragment in (
        "set -euo pipefail",
        "umask 077",
        "materialize-runtime-inputs.sh",
        "cleanup-runtime-inputs.sh",
        "trap cleanup_redis_inputs EXIT INT TERM",
        "kustomize build",
        "REDIS_SELECTOR",
        "--dry-run=client",
        "kubectl apply",
        "rollout status",
        "saddallar-redis-secret-*",
        "get secret",
        "cleanup_redis_inputs",
    ):
        assert fragment in redis_script, fragment

    # Spring contexts in CI use a deterministic test-only key. Runtime deploy
    # jobs must continue to obtain keys only from File Variable materialization.
    for job in (backend["backend-test"], database["database-verify"]):
        assert job["variables"]["APPKEY_ENC_CURRENT_KEY_ID"] == "v1"
        assert job["variables"]["APPKEY_ENC_KEY_V1"] == TEST_ENCRYPTION_KEY
    for job in (
        backend["backend-deploy"],
        backend["backend-config-deploy"],
        runtime["redis-deploy"],
        database["database-migrate"],
    ):
        assert "APPKEY_ENC_CURRENT_KEY_ID" not in job.get("variables", {})
        assert "APPKEY_ENC_KEY_V1" not in job.get("variables", {})

    redis_rules = runtime[".redis-deploy-rules"]["rules"]
    # Phase 6: the OPS_TARGET reconcile rule comes first (manual), then the
    # config-only web flow; push rules follow. The web flows are exclusive
    # (workflow:rules never admits both), so their order does not matter.
    assert redis_rules[0] == {
        "if": '$CI_COMMIT_BRANCH == "Dev" && $CI_PIPELINE_SOURCE == "web" && $OPS_TARGET =~ /^(redis)$/',
        "when": "manual",
        "allow_failure": False,
    }
    assert "RUNTIME_CONFIG_ONLY" in str(redis_rules[1])
    assert "REDIS_CONFIG_ONLY" in str(redis_rules[1])
    # Phase 3: Redis deploy trigger = redis + runtime-shared + profile
    # (src/state/ci-own); shared CI files never expose the Redis mutation.
    expected_redis_changes = {
        "k3s/redis/base/**/*",
        "k3s/redis/env/**/*",
        ".gitlab/runtime.yml",
        "k3s/redis/scripts/**/*",
        "k3s/runtime/scripts/deploy-redis-runtime.sh",
        "k3s/runtime/overlays/**/*",
        "k3s/runtime/pruning/**/*",
        "k3s/runtime/scripts/materialize-runtime-inputs.sh",
        "k3s/runtime/scripts/cleanup-runtime-inputs.sh",
        "k3s/runtime/scripts/validate-runtime-inputs.sh",
        "k3s/runtime/scripts/sync-runtime-config.sh",
        "k3s/ACTIVE_PROFILE",
    }
    push_rules = [rule for rule in redis_rules if "changes" in rule]
    # Phase 7: Redis is always manual on Dev push (one rule, no auto/freeze).
    assert len(push_rules) == 1, push_rules
    assert push_rules[0]["if"] == '$CI_COMMIT_BRANCH == "Dev" && $CI_PIPELINE_SOURCE == "push"'
    assert (push_rules[0]["when"], push_rules[0]["allow_failure"]) == ("manual", False)
    for rule in push_rules:
        assert set(changes(rule)) == expected_redis_changes
        assert not {"BE/**/*", "k3s/backend/**/*", "k3s/runtime/**/*", ".gitlab/backend.yml"} & set(changes(rule))
        assert not {".gitlab-ci.yml", ".gitlab/common.yml"} & set(changes(rule))

    config_job = backend["backend-config-deploy"]
    assert config_job["resource_group"] == "runtime-deploy"
    assert config_job["needs"] == ["runtime-validate"]
    assert "RUNTIME_CONFIG_ONLY" in rules_text(config_job)
    config_script = "\n".join(config_job["script"])
    assert "CURRENT_BACKEND_IMAGE" in config_script
    assert "EXPECTED_IMAGE_PREFIX" in config_script
    assert "backend-build" not in config_script
    assert "database-migrate" not in config_script
    assert "pipefail" not in config_script
    assert "\n[[" not in config_script
    assert "<<<" not in config_script

    normal_job = backend["backend-deploy"]
    assert normal_job["resource_group"] == "runtime-deploy"
    normal_job_needs = {need if isinstance(need, str) else str(need) for need in normal_job["needs"]}
    assert normal_job_needs >= {
        "backend-build",
        "runtime-validate",
        "db-schema-check",
        # Phase 4: optional, so an app-only pipeline deploys without a migrate.
        str({"job": "database-migrate", "optional": True}),
    }
    assert "redis-deploy" not in normal_job["needs"]
    # Backend deploy follows the runtime overlay and its own deploy scripts,
    # but not unrelated runtime tooling (Phase 3 replaced k3s/runtime/**).
    for runtime_path in ("k3s/runtime/overlays/**/*", "k3s/runtime/scripts/deploy-backend-runtime.sh", "k3s/runtime/scripts/materialize-runtime-inputs.sh"):
        assert runtime_path in rules_text(normal_job), runtime_path
    assert "k3s/runtime/scripts/deploy-ai-runtime.sh" not in rules_text(normal_job)
    normal_script = "\n".join(normal_job["script"])
    assert "deploy-backend-runtime.sh" in normal_script
    assert "pipefail" not in normal_script
    assert "\n[[" not in normal_script
    assert "<<<" not in normal_script

    # The config-only web flow must not run test/build/deploy: every rule of
    # these jobs is limited to Dev push (or, for tests, an MR into Dev), so a
    # web pipeline can never match them.
    for job_name in ("backend-test", "backend-build", "backend-deploy"):
        for runtime_path in ("k3s/runtime/overlays/**/*", "k3s/runtime/scripts/deploy-backend-runtime.sh", "k3s/runtime/scripts/materialize-runtime-inputs.sh"):
            assert runtime_path in rules_text(backend[job_name]), (job_name, runtime_path)
        reconcile_if = '$CI_COMMIT_BRANCH == "Dev" && $CI_PIPELINE_SOURCE == "web" && $OPS_TARGET =~ /^(backend)$/'
        for rule in backend[job_name]["rules"]:
            if rule["if"] == reconcile_if:
                continue  # Phase 6 OPS_TARGET=backend reconcile; the only web rule allowed
            assert (
                '$CI_COMMIT_BRANCH == "Dev" && $CI_PIPELINE_SOURCE == "push"' in rule["if"]
                or rule["if"] == '$CI_PIPELINE_SOURCE == "merge_request_event" && $CI_MERGE_REQUEST_TARGET_BRANCH_NAME == "Dev"'
            ), (job_name, rule)
            assert "web" not in rule["if"], (job_name, rule)
            assert "RUNTIME_CONFIG_ONLY" not in rule["if"], (job_name, rule)
    assert all("merge_request_event" not in rule["if"] for rule in backend["backend-build"]["rules"])
    assert all("merge_request_event" not in rule["if"] for rule in backend["backend-deploy"]["rules"])

    assert "backend-runtime-rollout" not in runtime
    assert "rollout restart" not in "\n".join(
        str(value) for value in runtime.values()
    )
    # Phase 4: migrate follows only Flyway's own paths, never application changes.
    for app_path in ("BE/**/*", "k3s/backend/base/**/*", "k3s/runtime/overlays/**/*", "AI/contracts/**/*"):
        assert app_path not in rules_text(database["database-migrate"]), app_path
        assert app_path not in rules_text(database["flyway-build"]), app_path
    # database-verify still runs the Backend schema smoke test on BE changes.
    assert "BE/**/*" in rules_text(database["database-verify"])
    migrate_reconcile = '$CI_COMMIT_BRANCH == "Dev" && $CI_PIPELINE_SOURCE == "web" && $OPS_TARGET =~ /^(flyway)$/'
    for rule in database["database-migrate"]["rules"]:
        if rule["if"] == migrate_reconcile:
            assert rule["when"] == "manual", rule  # Phase 6 reconcile: one explicit click
            continue
        assert '$CI_COMMIT_BRANCH == "Dev" && $CI_PIPELINE_SOURCE == "push"' in rule["if"], rule

    required_fragments = (
        "BACKEND_IMAGE",
        "materialize-runtime-inputs.sh",
        "kustomize edit set image",
        "BACKEND_SELECTOR",
        "REDIS_SELECTOR",
        "CURRENT_REDIS_SECRET_NAME",
        "EXPECTED_REDIS_SECRET_NAME",
        "ensure_redis_ready",
        "kubectl apply",
        "rollout status",
        "ACTUAL_IMAGE",
        "ACTUAL_CONFIG_NAME",
        "ACTUAL_BACKEND_SECRET_NAME",
        "ACTUAL_REDIS_SECRET_NAME",
        "selected_service_monitor_count",
        "servicemonitor.monitoring.coreos.com/saddallar-backend",
        "saddallar-db-app",
        "metadata.name",
        "cleanup_backend_runtime",
        "cleanup-runtime-inputs.sh",
        "prune-runtime-generations.sh",
    )
    for fragment in required_fragments:
        assert fragment in common_script, fragment
    readiness_function = common_script.split("ensure_redis_ready() {", 1)[1].split("\n}\n", 1)[0]
    assert "kubectl -n \"${KUBE_NAMESPACE}\" rollout status" in readiness_function
    assert "deployment/redis" in readiness_function
    assert "--timeout=30s" in readiness_function
    assert "kubectl apply" not in readiness_function
    assert "rollout restart" not in readiness_function
    assert "ensure_redis_ready\n\nkubectl apply" in common_script
    assert "rollout restart" not in common_script
    prune_index = common_script.index("prune-runtime-generations.sh")
    assert "--apply" in common_script[prune_index:]
    assert prune_index < common_script.index("cleanup_backend_runtime\ntrap")

    # Only the Backend deploy script prunes; no runtime.yml job executes it
    # (it may still appear as a trigger path in rules:changes).
    runtime_script = "\n".join(
        str(job.get(key, ""))
        for job in runtime.values()
        if isinstance(job, dict)
        for key in ("script", "before_script", "after_script")
    )
    assert "prune-runtime-generations.sh" not in runtime_script

    print("Backend CI deployment contract: PASS")


if __name__ == "__main__":
    main()
