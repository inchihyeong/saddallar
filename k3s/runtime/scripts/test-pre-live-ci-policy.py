#!/usr/bin/env python3
"""Static safety checks for the first Dev runtime deployment pipeline."""

from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[3]
CI_DIR = ROOT / ".gitlab"
POLICY = ROOT / "k3s" / "runtime" / "gitlab" / "resource-group-policy.env"


def load_yaml(name):
    return yaml.safe_load((CI_DIR / name).read_text(encoding="utf-8"))


def rule_with(job, fragment):
    for rule in job.get("rules", []):
        if fragment in rule.get("if", ""):
            return rule
    raise AssertionError(f"missing rule containing: {fragment}")


def assert_rule(rule, *, when, allow_failure=None):
    assert rule.get("when") == when, rule
    if allow_failure is not None:
        assert rule.get("allow_failure") is allow_failure, rule


def check_cnpg_runtime_verification(database):
    cnpg = load_yaml("cnpg.yml")
    deploy, verify, migrate = cnpg["cnpg-deploy"], cnpg["cnpg-verify"], database["database-migrate"]
    verifier = "k3s/database/cloudnative-pg/scripts/verify-cnpg-runtime.sh"
    guard_need = {"job": "db-change-guard", "optional": True}

    # All DB mutation/verification jobs share one lock.
    schema_check = database["db-schema-check"]
    groups = {job.get("resource_group") for job in (deploy, verify, migrate, schema_check)}
    assert groups == {"saddallar-db-migration"}, groups

    # cnpg-deploy: verification runs inside the job, never downgraded.
    assert deploy["script"] == [
        'bash "$CI_PROJECT_DIR/k3s/runtime/scripts/require-latest-desired-state.sh" cnpg-deploy',
        'bash "$CI_PROJECT_DIR/k3s/database/cloudnative-pg/scripts/deploy-cnpg.sh"',
    ]
    assert deploy["allow_failure"] is False
    assert deploy["timeout"] == "45m"
    assert guard_need in deploy["needs"] and "cnpg-validate" in deploy["needs"]
    assert deploy["artifacts"]["when"] == "always"
    assert deploy["variables"] == {
        "CNPG_CONVERGE_TOPOLOGY_SECONDS": "1200",
        "CNPG_CONVERGE_CONFIG_SECONDS": "300",
        "CNPG_SEMANTIC_SECONDS": "300",
    }

    # cnpg-verify: web + OPS_TASK only, manual, blocking, live expectation.
    assert verify["rules"] == [
        {
            "if": '$CI_COMMIT_BRANCH == "Dev" && $CI_PIPELINE_SOURCE == "web" && $OPS_TASK == "cnpg-verify"',
            "when": "manual",
            "allow_failure": False,
        },
        {"when": "never"},
    ]
    assert verify["allow_failure"] is False
    assert verify["needs"] == []
    assert verify["script"] == [f'bash "$CI_PROJECT_DIR/{verifier}" --expect-from=live --label=cnpg-verify']

    # database-migrate: live-topology preflight strictly before the migration.
    migrate_script = migrate["script"]
    preflight = next(i for i, line in enumerate(migrate_script) if verifier in line)
    migration = next(i for i, line in enumerate(migrate_script) if "run-k8s-migration.sh" in line)
    assert preflight < migration
    # Phase 4: migrate succeeds only if the live history then equals the repo.
    schema_verifier = "k3s/database/flyway/scripts/verify-schema-version.sh"
    postcheck = next(i for i, line in enumerate(migrate_script) if schema_verifier in line)
    assert migration < postcheck == len(migrate_script) - 1
    assert "|| true" not in migrate_script[postcheck]
    # db-schema-check: read-only, blocking, waits for migrate when present.
    assert schema_check["needs"] == [{"job": "database-migrate", "optional": True}]
    assert schema_check["allow_failure"] is False and "environment" not in schema_check
    assert schema_check["script"] == [f'bash "$CI_PROJECT_DIR/{schema_verifier}" --label=db-schema-check']
    assert "--expect-from=live" in migrate_script[preflight]
    assert "--expect-from=git" not in "\n".join(migrate_script)
    assert "|| true" not in migrate_script[preflight]
    assert guard_need in migrate["needs"]
    assert 'kubectl config use-context "$KUBE_CONTEXT"' in migrate["before_script"]

    # Only cnpg-deploy verifies against the Git target.
    for name in ("cnpg.yml", "database.yml", "backend.yml", "runtime.yml", "agent-server.yml", "mcp-server.yml"):
        text = (CI_DIR / name).read_text(encoding="utf-8")
        assert "--expect-from=git" not in text, name

    # Guard: Dev push only (changes is meaningless on web/schedule), both path sets.
    guard = cnpg["db-change-guard"]
    guard_rule = guard["rules"][0]
    assert guard_rule["if"] == '$CI_COMMIT_BRANCH == "Dev" && $CI_PIPELINE_SOURCE == "push"'
    # Only paths that change DB state: CNPG manifests and migration files.
    # CI definitions, scripts, the Flyway image and Job manifest never trip it
    # (Phase 3 merge pipeline #221612 was a false positive on ci-own paths).
    assert set(guard_rule["changes"]) == {
        "k3s/database/cloudnative-pg/kustomization.yaml",
        "k3s/database/cloudnative-pg/base/**/*",
        "k3s/database/cloudnative-pg/overlays/**/*",
        "k3s/database/cloudnative-pg/environments/**/*",
        "database/migrations/**/*",
    }
    assert guard["rules"][-1] == {"when": "never"}
    assert guard["variables"]["GIT_DEPTH"] == "0"
    assert guard["script"] == ['bash "$CI_PROJECT_DIR/k3s/database/cloudnative-pg/scripts/db-change-guard.sh"']


PUSH = '$CI_COMMIT_BRANCH == "Dev" && $CI_PIPELINE_SOURCE == "push"'


def assert_auto_deploy(job):
    """Phase 7 auto deploy: [freeze -> manual, then auto] on Dev push, same changes."""
    push = [r for r in job["rules"] if '$CI_PIPELINE_SOURCE == "push"' in r["if"]]
    assert len(push) == 2, push
    freeze, auto = push
    assert freeze["if"] == PUSH + ' && $DEPLOY_FREEZE == "true"'
    assert_rule(freeze, when="manual", allow_failure=False)
    assert auto["if"] == PUSH and auto.get("when") == "on_success"
    # No rule-level allow_failure: the job-level superseded exit code applies.
    assert "allow_failure" not in auto
    assert freeze["changes"] == auto["changes"]
    assert job["allow_failure"] == {"exit_codes": [3]}


def main():
    root_ci = yaml.safe_load((ROOT / ".gitlab-ci.yml").read_text(encoding="utf-8"))
    runtime = load_yaml("runtime.yml")
    backend = load_yaml("backend.yml")
    database = load_yaml("database.yml")
    agent = load_yaml("agent-server.yml")
    mcp = load_yaml("mcp-server.yml")
    kafka = load_yaml("kafka.yml")

    # Phase 7: the deploy policy is fixed per job; the global mode is gone.
    assert "RUNTIME_DEPLOY_MODE" not in (root_ci.get("variables") or {})
    for ci_file in sorted(CI_DIR.glob("*.yml")) + [ROOT / ".gitlab-ci.yml"]:
        assert "RUNTIME_DEPLOY_MODE" not in ci_file.read_text(encoding="utf-8"), ci_file.name
    for script in sorted((ROOT / "k3s").rglob("*.sh")):
        assert "RUNTIME_DEPLOY_MODE" not in script.read_text(encoding="utf-8"), script

    # Phase 3: validate = src/state/ci-own + bootstrap + ci-shared; deploy excludes
    # ci-shared and the operator-applied bootstrap.
    kafka_deploy_paths = {
        "k3s/infra/kafka/kustomization.yaml",
        "k3s/infra/kafka/workload/**/*",
        ".gitlab/kafka.yml",
        "k3s/infra/kafka/scripts/**/*",
    }
    kafka_paths = kafka_deploy_paths | {
        "k3s/infra/kafka/bootstrap/**/*",
        ".gitlab-ci.yml", ".gitlab/common.yml", ".gitlab/ci-policy.yml", ".gitlab/ops.yml", ".gitlab/paths/**/*",
        "k3s/runtime/gitlab/**/*", "k3s/runtime/scripts/require-latest-desired-state.sh",
    }
    kafka_rules = kafka[".kafka-change-rules"]
    mr_rule = rule_with(
        kafka_rules,
        'CI_PIPELINE_SOURCE == "merge_request_event"',
    )
    assert 'CI_MERGE_REQUEST_TARGET_BRANCH_NAME == "Dev"' in mr_rule["if"]
    assert_rule(mr_rule, when="on_success")
    assert set(mr_rule["changes"]) == kafka_paths

    dev_validate_rule = rule_with(kafka_rules, 'CI_PIPELINE_SOURCE == "push"')
    assert dev_validate_rule["if"] == '$CI_COMMIT_BRANCH == "Dev" && $CI_PIPELINE_SOURCE == "push"'
    assert_rule(dev_validate_rule, when="on_success")
    assert set(dev_validate_rule["changes"]) == kafka_paths
    assert "Dev_infra" not in str(kafka_rules)

    kafka_deploy = kafka["kafka-deploy"]
    assert kafka_deploy["resource_group"] == "infra-kafka-deploy"
    assert kafka_deploy["needs"] == ["kafka-validate"]
    deploy_rule = rule_with(kafka_deploy, 'CI_PIPELINE_SOURCE == "push"')
    # Phase 6: OPS_TARGET=kafka reconciles to HEAD, still one manual click.
    assert rule_with(kafka_deploy, '$OPS_TARGET') == {
        "if": '$CI_COMMIT_BRANCH == "Dev" && $CI_PIPELINE_SOURCE == "web" && $OPS_TARGET =~ /^(kafka)$/',
        "when": "manual",
        "allow_failure": False,
    }
    assert deploy_rule["if"] == '$CI_COMMIT_BRANCH == "Dev" && $CI_PIPELINE_SOURCE == "push"'
    assert_rule(deploy_rule, when="manual", allow_failure=False)
    assert set(deploy_rule["changes"]) == kafka_deploy_paths
    assert 'CI_PIPELINE_SOURCE == "merge_request_event"' not in str(
        kafka_deploy["rules"]
    )
    assert "Dev_infra" not in str(kafka_deploy["rules"])
    assert kafka_deploy["tags"] == ["k3s-cd"]
    assert kafka_deploy["variables"] == {
        "KUBERNETES_SERVICE_ACCOUNT_OVERWRITE": "kafka-deployer"
    }
    # The Kafka deploy identity must stay confined to kafka-deploy.
    for ci_file in sorted(CI_DIR.glob("*.yml")) + [ROOT / ".gitlab-ci.yml"]:
        text = ci_file.read_text(encoding="utf-8")
        occurrences = text.count("KUBERNETES_SERVICE_ACCOUNT_OVERWRITE")
        expected = 1 if ci_file.name == "kafka.yml" else 0
        assert occurrences == expected, f"{ci_file.name}: service account overwrite"

    deploy_script = (
        ROOT / "k3s" / "infra" / "kafka" / "scripts" / "deploy-kafka.sh"
    ).read_text(encoding="utf-8")
    assert (
        'EXPECTED_SERVICE_ACCOUNT="system:serviceaccount:gitlab-cd:kafka-deployer"'
        in deploy_script
    )
    whoami = deploy_script.index(
        "kubectl auth whoami -o jsonpath='{.status.userInfo.username}'"
    )
    identity_check = deploy_script.index(
        '[[ "$current_service_account" == "$EXPECTED_SERVICE_ACCOUNT" ]] || {'
    )
    assert whoami < identity_check < deploy_script.index("can_i create statefulsets.apps")
    assert identity_check < deploy_script.index("kubectl apply --dry-run=server")
    assert "gitlab-cd-default" not in deploy_script

    validate_rules = runtime[".runtime-config-rules"]
    validate_push = [r for r in validate_rules["rules"] if '$CI_PIPELINE_SOURCE == "push"' in r["if"]]
    assert len(validate_push) == 1 and validate_push[0]["if"] == PUSH
    assert_rule(validate_push[0], when="on_success")

    # The unused .runtime-deploy-rules template was removed (Phase 1); the
    # config-only flow is asserted on the jobs that implement it.
    assert ".runtime-deploy-rules" not in runtime
    validate_config_only = rule_with(validate_rules, "RUNTIME_CONFIG_ONLY")
    assert_rule(validate_config_only, when="on_success")
    # Web flows (OPS_TARGET reconcile, config-only) precede every push rule.
    first_push = next(i for i, r in enumerate(validate_rules["rules"]) if '$CI_PIPELINE_SOURCE == "push"' in r["if"])
    assert validate_rules["rules"].index(validate_config_only) < first_push
    for rule in validate_rules["rules"]:
        assert "merge_request_event" not in rule["if"], rule  # protected secrets
        assert ('$CI_PIPELINE_SOURCE == "push"' in rule["if"] or "RUNTIME_CONFIG_ONLY" in rule["if"]
                or rule["if"].endswith('$OPS_TARGET =~ /^(backend|redis)$/')), rule

    redis_deploy_rules = runtime[".redis-deploy-rules"]
    redis_config_only_rule = rule_with(redis_deploy_rules, "RUNTIME_CONFIG_ONLY")
    assert_rule(redis_config_only_rule, when="on_success")
    assert 'REDIS_CONFIG_ONLY == "true"' in redis_config_only_rule["if"]
    first_redis_push = next(i for i, r in enumerate(redis_deploy_rules["rules"]) if '$CI_PIPELINE_SOURCE == "push"' in r["if"])
    assert redis_deploy_rules["rules"].index(redis_config_only_rule) < first_redis_push
    # Phase 7: Redis is always manual on Dev push (no auto rule, no freeze rule).
    redis_push = [r for r in redis_deploy_rules["rules"] if '$CI_PIPELINE_SOURCE == "push"' in r["if"]]
    assert len(redis_push) == 1 and redis_push[0]["if"] == PUSH, redis_push
    redis_paths = {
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
    redis_manual = redis_push[0]
    assert_rule(redis_manual, when="manual", allow_failure=False)
    assert set(redis_manual["changes"]) == redis_paths
    assert not {"BE/**/*", "k3s/backend/**/*", "k3s/runtime/**/*", ".gitlab-ci.yml", ".gitlab/common.yml"} & redis_paths

    redis = runtime["redis-deploy"]
    assert ".redis-deploy-rules" in redis["extends"]
    assert redis["resource_group"] == "runtime-deploy"
    assert redis["needs"] == ["runtime-validate"]

    backend_deploy = backend["backend-deploy"]
    assert_auto_deploy(backend_deploy)
    assert backend_deploy["resource_group"] == "runtime-deploy"
    backend_deploy_needs = {need if isinstance(need, str) else str(need) for need in backend_deploy["needs"]}
    assert backend_deploy_needs >= {
        "backend-build",
        "runtime-validate",
        "db-schema-check",
        # Phase 4: optional, so an app-only pipeline deploys without a migrate.
        str({"job": "database-migrate", "optional": True}),
    }
    assert "redis-deploy" not in backend_deploy["needs"]

    config_deploy = backend["backend-config-deploy"]
    assert config_deploy["resource_group"] == "runtime-deploy"
    assert config_deploy["needs"] == ["runtime-validate"]
    assert_rule(rule_with(config_deploy, "RUNTIME_CONFIG_ONLY"), when="on_success")

    # Agent/MCP share the runtime lock and deploy automatically like Backend.
    for job in (agent["agent-deploy"], mcp["mcp-deploy"]):
        assert job["resource_group"] == "runtime-deploy"
        assert_auto_deploy(job)

    # Test/build remain automatic on Dev push. Tests also validate MRs into
    # Dev; builds never run in MR pipelines. Neither matches a web pipeline,
    # so the config-only flow skips them (see test-ci-pipeline-scenarios.py).
    for job_name in ("backend-test", "backend-build"):
        branch_rule = next(
            rule
            for rule in backend[job_name]["rules"]
            if rule.get("if") == '$CI_COMMIT_BRANCH == "Dev" && $CI_PIPELINE_SOURCE == "push"'
        )
        assert branch_rule.get("when", "on_success") == "on_success"
        assert "RUNTIME_CONFIG_ONLY" not in str(backend[job_name]["rules"])
    assert_rule(
        rule_with(backend["backend-test"], 'CI_MERGE_REQUEST_TARGET_BRANCH_NAME == "Dev"'),
        when=None,
    )
    assert "merge_request_event" not in str(backend["backend-build"]["rules"])

    db_migrate = database["database-migrate"]
    assert db_migrate["resource_group"] == "saddallar-db-migration"
    # Phase 7: always manual on Dev push; no auto or freeze rule.
    migrate_push = [r for r in db_migrate["rules"] if '$CI_PIPELINE_SOURCE == "push"' in r["if"]]
    assert len(migrate_push) == 1 and migrate_push[0]["if"] == PUSH, migrate_push
    assert_rule(migrate_push[0], when="manual", allow_failure=False)
    assert "allow_failure" not in db_migrate or db_migrate["allow_failure"] is False

    check_cnpg_runtime_verification(database)

    policy = dict(
        line.split("=", 1)
        for line in POLICY.read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    )
    assert policy == {
        "RUNTIME_RESOURCE_GROUP_KEY": "runtime-deploy",
        "RUNTIME_RESOURCE_GROUP_PROCESS_MODE": "oldest_first",
    }

    print("PRE-LIVE CI rule matrix: PASS")


if __name__ == "__main__":
    main()
