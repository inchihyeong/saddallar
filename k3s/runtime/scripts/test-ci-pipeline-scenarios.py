#!/usr/bin/env python3
"""Pipeline scenario contract: which jobs each pipeline type creates.

The GitLab CI Lint API cannot simulate MR, web or schedule pipelines or take
variables, so these scenarios are evaluated offline with ci_pipeline_sim.py.
Its push result was cross-checked against the Lint API dry-run (Phase 1).
"""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True

from ci_pipeline_sim import (  # noqa: E402
    evaluate_if,
    evaluate_rules,
    jobs,
    load_config,
    scenario,
    simulate,
    stage_of,
)

CONFIG = load_config()
BE = "BE/src/main/java/App.java"
CNPG = "k3s/database/cloudnative-pg/environments/dev/kustomization.yaml"
MIGRATION = "database/migrations/V99__example.sql"
MUTATION_STAGES = {"build", "migrate", "deploy"}
# Every job that mutates a cluster records a deployment in exactly this
# environment. Read-only jobs (validate, guard, cnpg-verify) have none: an
# environment would put them in the deployer's impersonation groups once the
# agent uses access_as: ci_job.
EXPECTED_ENVIRONMENTS = {
    "cnpg-deploy": "dev/database-topology",
    "database-migrate": "dev/database-schema",
    "backend-deploy": "dev/backend",
    "backend-config-deploy": "dev/backend",
    "redis-deploy": "dev/redis",
    "agent-deploy": "dev/agent-server",
    "mcp-deploy": "dev/mcp-server",
    "kafka-deploy": "ci-infra/kafka",
}
READ_ONLY_IN_DEPLOY_STAGE = {"cnpg-verify", "db-schema-check", "schema-verify"}
OPS_TASK_JOBS = {"cnpg-verify": "cnpg-verify", "schema-verify": "schema-verify",
                 "cnpg-switchover": "cnpg-switchover", "cnpg-hibernate": "cnpg-hibernate",
                 "cnpg-resume": "cnpg-resume"}
# Mutating operator actions: their own deployment history, separate from the
# topology/schema deploys, and never subject to the desired-state guard (they
# act on the live cluster, not on a Git revision).
OPS_MUTATION_JOBS = {"cnpg-switchover", "cnpg-hibernate", "cnpg-resume"}
OPS_ENVIRONMENT = {"name": "dev/ops/database", "deployment_tier": "development"}
RECONCILE = {
    "backend": ({"backend-test", "database-verify", "runtime-validate", "backend-build", "db-schema-check"},
                "backend-deploy"),
    "redis": ({"runtime-validate"}, "redis-deploy"),
    "agent-server": ({"agent-test", "agent-build"}, "agent-deploy"),
    "mcp-server": ({"mcp-test", "mcp-build", "db-schema-check"}, "mcp-deploy"),
    "flyway": ({"database-verify", "flyway-build"}, "database-migrate"),
    "cnpg": ({"cnpg-validate"}, "cnpg-deploy"),
    "kafka": ({"kafka-validate"}, "kafka-deploy"),
}
REPO_ROOT = Path(__file__).resolve().parents[3]
GUARD_PATHS_FILE = REPO_ROOT / ".gitlab" / "paths" / "desired-state-paths.txt"
COMPONENTS = __import__("yaml").safe_load((REPO_ROOT / ".gitlab" / "paths" / "components.yml").read_text())
CI_SHARED = list(COMPONENTS["ci-shared"])
GUARD_SCRIPT = 'bash "$CI_PROJECT_DIR/k3s/runtime/scripts/require-latest-desired-state.sh" {job}'
# Paths that change the deployed result beyond rules:changes (image sources,
# shared contracts, deploy scripts). Each must be in the job's guard section.
REQUIRED_GUARD_PATHS = {
    "backend-deploy": {"BE/**/*", "k3s/backend/base/**/*", "k3s/runtime/overlays/**/*",
                       "k3s/runtime/scripts/deploy-backend-runtime.sh", "k3s/redis/base/**/*"},
    "backend-config-deploy": {"k3s/backend/base/**/*", "k3s/runtime/overlays/**/*", "k3s/redis/base/**/*"},
    "agent-deploy": {"AI/agent-server/**/*", "AI/contracts/**/*", "k3s/runtime/scripts/deploy-ai-runtime.sh"},
    "mcp-deploy": {"AI/mcp-server/**/*", "AI/contracts/**/*", "k3s/runtime/scripts/deploy-ai-runtime.sh"},
    "database-migrate": {"database/migrations/**/*", "database/Dockerfile", "k3s/database/flyway/**/*",
                         "k3s/database/cloudnative-pg/scripts/**/*"},
    "cnpg-deploy": {"k3s/database/cloudnative-pg/base/**/*", "k3s/database/cloudnative-pg/overlays/**/*",
                    "k3s/database/cloudnative-pg/environments/**/*"},
    "redis-deploy": {"k3s/redis/base/**/*"},
    "kafka-deploy": {"k3s/infra/kafka/workload/**/*"},
}

# Change matrix (Dev push). Every set is exact. Phase 4: Flyway builds and
# migrates only for its own paths; database-verify still validates Backend
# entities; db-schema-check gates the deploys that read the app schema.
BACKEND_FILE = "BE/src/main/java/App.java"
CNPG_FILE = "k3s/database/cloudnative-pg/overlays/ha-sync/patch-cluster.yaml"
KAFKA_FILE = "k3s/infra/kafka/workload/kafka-1-statefulset.yaml"
REDIS_FILE = "k3s/redis/base/deployment.yaml"
AGENT_FILE = "AI/agent-server/app/main.py"
MCP_FILE = "AI/mcp-server/app/main.py"
BACKEND_JOBS = {"backend-test", "database-verify", "runtime-validate", "backend-build", "db-schema-check",
                "backend-deploy"}
# Every FLYWAY_JOBS scenario changes a migration file, so the notice appears.
FLYWAY_JOBS = {"database-verify", "db-change-guard", "flyway-build", "database-migrate", "migration-pending-notice"}
# Phase 7 deploy policy: exactly these deploy automatically on Dev push
# (manual while DEPLOY_FREEZE=true); every other mutation is manual.
AUTO_DEPLOYS = {"backend-deploy", "agent-deploy", "mcp-deploy"}
CHANGE_MATRIX = {
    "Backend only": ([BACKEND_FILE], BACKEND_JOBS),
    "CNPG manifest only": ([CNPG_FILE], {"cnpg-validate", "db-change-guard", "cnpg-deploy"}),
    "Kafka manifest only": ([KAFKA_FILE], {"kafka-validate", "kafka-deploy"}),
    "Kafka bootstrap only": (["k3s/infra/kafka/bootstrap/rolebinding.yaml"], {"kafka-validate"}),
    "Redis manifest only": ([REDIS_FILE], {"runtime-validate", "redis-deploy"}),
    "Flyway migration only": ([MIGRATION], FLYWAY_JOBS),
    "Backend + Flyway": ([BACKEND_FILE, MIGRATION], BACKEND_JOBS | FLYWAY_JOBS),
    "Agent only": ([AGENT_FILE], {"agent-test", "agent-build", "agent-deploy"}),
    "MCP only": ([MCP_FILE], {"mcp-test", "mcp-build", "db-schema-check", "mcp-deploy"}),
    "MCP + Flyway": ([MCP_FILE, MIGRATION], {"mcp-test", "mcp-build", "db-schema-check", "mcp-deploy"} | FLYWAY_JOBS),
    "AI deploy script only": (["k3s/runtime/scripts/deploy-ai-runtime.sh"], {
        "agent-test", "agent-build", "agent-deploy", "mcp-test", "mcp-build", "db-schema-check", "mcp-deploy"}),
    ".gitlab/common.yml only": ([".gitlab/common.yml"], {
        "backend-test", "runtime-validate", "agent-test", "mcp-test", "database-verify",
        "cnpg-validate", "kafka-validate"}),
    ".gitlab-ci.yml only": ([".gitlab-ci.yml"], {
        "backend-test", "runtime-validate", "agent-test", "mcp-test", "database-verify",
        "cnpg-validate", "kafka-validate"}),
    ".gitlab/cnpg.yml only": ([".gitlab/cnpg.yml"], {"cnpg-validate", "cnpg-deploy"}),
    "CNPG scripts only": (["k3s/database/cloudnative-pg/scripts/verify-cnpg-runtime.sh"], {"cnpg-validate", "cnpg-deploy"}),
    # db-change-guard compares only DB-state paths (CNPG manifests, migration
    # files). Shapes of the Phase 3/4 CI refactor commits: no guard job, or a
    # guard that passes; database-migrate is still created for the migration.
    "Phase 3 commit shape": ([".gitlab/cnpg.yml", "k3s/database/cloudnative-pg/scripts/db-change-guard.sh",
                              "k3s/database/cloudnative-pg/scripts/validate-cnpg.sh", ".gitlab/database.yml"],
                             {"cnpg-validate", "cnpg-deploy", "database-verify", "flyway-build", "database-migrate"}),
    "Phase 4 commit shape": (["k3s/database/cloudnative-pg/scripts/pg-collector.sh", ".gitlab/database.yml",
                              "database/migrations/V202609251200__grant_monitor_read_flyway_history.sql"],
                             {"cnpg-validate", "cnpg-deploy"} | FLYWAY_JOBS),
    "CNPG environments/dev + migration": ([CNPG_FILE.replace("overlays/ha-sync/patch-cluster.yaml",
                                                            "environments/dev/kustomization.yaml"), MIGRATION],
                                          {"cnpg-validate", "cnpg-deploy"} | FLYWAY_JOBS),
    "CNPG README only": (["k3s/database/cloudnative-pg/README.md"], set()),
    "docs only": (["docs/ci-cd-refactor.md"], set()),
    "several components": ([CNPG_FILE, KAFKA_FILE, BACKEND_FILE], {
        "cnpg-validate", "db-change-guard", "cnpg-deploy", "kafka-validate", "kafka-deploy"} | BACKEND_JOBS),
}


def mr(*files, target="Dev"):
    return scenario("merge_request_event", mr_target=target, changed_files=files)


def push(*files, branch="Dev"):
    return scenario("push", branch=branch, changed_files=files)


def web(**variables):
    return scenario("web", branch="Dev", variables=variables)


def run(scen):
    return simulate(CONFIG, scen)


def representative_files():
    patterns = set()
    for job in jobs(CONFIG).values():
        for rule in job.get("rules", []):
            if isinstance(rule.get("changes"), list):
                patterns.update(rule["changes"])
    return sorted({pattern.replace("**/*", "sim/file.txt") for pattern in patterns})


def workflow_admits(scen):
    scen = dict(scen, variables={**{k: str(v) for k, v in CONFIG["variables"].items()}, **scen["variables"]})
    return evaluate_rules(CONFIG["workflow"]["rules"], scen) is not None


def check_workflow_itself():
    # D1: a web/schedule pipeline without a known task is refused by
    # workflow:rules itself, not merely left without jobs.
    assert not workflow_admits(web())
    assert not workflow_admits(web(OPS_TASK="reconcile"))
    assert not workflow_admits(web(OPS_TASK="cnpg-verify", RUNTIME_CONFIG_ONLY="true"))
    assert not workflow_admits(scenario("schedule", branch="Dev"))
    assert not workflow_admits(push(BE, branch="Dev_infra"))
    assert not workflow_admits(mr(BE, target="Dev_BE"))
    assert workflow_admits(web(OPS_TASK="cnpg-verify"))
    assert workflow_admits(web(RUNTIME_CONFIG_ONLY="true"))
    assert workflow_admits(push("README.md"))
    assert workflow_admits(mr("README.md"))
    # A Dev push is never suppressed by an open MR (no $CI_OPEN_MERGE_REQUESTS rule).
    assert workflow_admits(scenario("push", branch="Dev", variables={"CI_OPEN_MERGE_REQUESTS": "g/p!1"}))
    assert "CI_OPEN_MERGE_REQUESTS" not in str(CONFIG["workflow"])


def check_expression_semantics():
    variables = {"A": "x", "EMPTY": ""}
    assert evaluate_if('$A == "x" || $B == "y" && $C == "z"', variables)  # && binds tighter
    assert not evaluate_if('($A == "y" || $A == "x") && $B', variables)
    assert not evaluate_if("$EMPTY", variables) and not evaluate_if("$MISSING", variables)
    assert evaluate_if('$MISSING != "x"', variables)
    assert evaluate_if("$A =~ /^(x|y)$/", variables) and not evaluate_if("$MISSING =~ /x/", variables)


def check_requested_scenarios():
    # Phase 3 change matrix: exact job sets for Dev push, and MR pipelines only
    # ever validate.
    for label, (files, expected) in CHANGE_MATRIX.items():
        created = set(run(push(*files)) or {})
        assert created == expected | {"ci-policy-check"}, (label, created ^ (expected | {"ci-policy-check"}))
        mr_created = set(run(mr(*files)) or {})
        assert mr_created == {job for job in expected if stage_of(CONFIG, job) == "test"
                              and job not in {"runtime-validate", "db-change-guard",
                                              "migration-pending-notice"}} | {"ci-policy-check"}, (
            label, mr_created)
    # The original incident: a CNPG-only change exposes no other mutation.
    mutations = {j for j in run(push(CNPG_FILE)) if stage_of(CONFIG, j) in {"migrate", "deploy"}}
    assert mutations == {"cnpg-deploy"}, mutations
    # Phase 7: app deploys are automatic, stateful ones manual.
    assert run(push(BACKEND_FILE))["backend-deploy"] == "on_success"
    assert run(push(CNPG_FILE))["cnpg-deploy"] == "manual"
    # A documentation-only MR still gets a pipeline (ci-policy-check only), so
    # "Pipelines must succeed" never blocks it for lack of a pipeline.
    assert run(mr("docs/ci-cd-refactor.md")) == {"ci-policy-check": "on_success"}
    # CNPG + migration in one push: the guard is in the same pipeline and both
    # DB mutation jobs depend on it (it fails at runtime, so neither runs).
    both = run(push(CNPG, MIGRATION))
    assert {"db-change-guard", "cnpg-deploy", "database-migrate"} <= set(both)
    all_jobs = jobs(CONFIG)
    for name in ("cnpg-deploy", "database-migrate"):
        assert {"job": "db-change-guard", "optional": True} in all_jobs[name]["needs"], name
    # Dev web without variables: no pipeline at all.
    assert run(web()) is None
    # Config-only web flow keeps working and nothing else appears.
    assert run(web(RUNTIME_CONFIG_ONLY="true")) == {
        "runtime-validate": "on_success",
        "backend-config-deploy": "on_success",
    }
    assert run(web(RUNTIME_CONFIG_ONLY="true", REDIS_CONFIG_ONLY="true")) == {
        "runtime-validate": "on_success",
        "backend-config-deploy": "on_success",
        "redis-deploy": "on_success",
    }


def representative(pattern):
    return pattern.replace("**/*", "sim/file.txt")


def depends_on(created, job, target):
    """True if `job` transitively needs `target` within this pipeline."""
    all_jobs, seen, stack = jobs(CONFIG), set(), [job]
    while stack:
        current = stack.pop()
        for need in all_jobs[current].get("needs", []) or []:
            name = need if isinstance(need, str) else need["job"]
            if name in created and name not in seen:
                if name == target:
                    return True
                seen.add(name)
                stack.append(name)
    return False


def check_flyway_separation():
    all_jobs = jobs(CONFIG)
    # App changes never build or migrate Flyway, and app deploys only wait for
    # database-migrate when the same pipeline has it.
    for files in ([BACKEND_FILE], [AGENT_FILE], [MCP_FILE]):
        assert not {"flyway-build", "database-migrate"} & set(run(push(*files))), files
    for name in ("backend-deploy", "agent-deploy", "mcp-deploy"):
        assert {"job": "database-migrate", "optional": True} in all_jobs[name]["needs"], name
    for name in ("agent-build", "mcp-build"):
        assert {"job": "database-verify", "optional": True} in all_jobs[name]["needs"], name
    assert "database-verify" in all_jobs["backend-build"]["needs"]  # BE always runs the schema smoke test
    migrate_needs = [n if isinstance(n, str) else n["job"] for n in all_jobs["database-migrate"]["needs"]]
    assert not {"backend-build", "agent-build", "mcp-build", "runtime-validate"} & set(migrate_needs)
    # Schema gate before the deploys that read the application schema.
    for name in ("backend-deploy", "mcp-deploy"):
        assert "db-schema-check" in all_jobs[name]["needs"], name
    assert "db-schema-check" not in str(all_jobs["agent-deploy"]["needs"])
    # Backend/MCP + Flyway: migrate -> schema check -> deploy is enforced by needs.
    for app_file, deploy in ((BACKEND_FILE, "backend-deploy"), (MCP_FILE, "mcp-deploy")):
        created = run(push(app_file, MIGRATION))
        assert depends_on(created, "db-schema-check", "database-migrate")
        assert depends_on(created, deploy, "db-schema-check")
        assert depends_on(created, deploy, "database-migrate")
    # Without migration changes the gate still runs, with nothing to wait for.
    created = run(push(BACKEND_FILE))
    assert "db-schema-check" in created and not depends_on(created, "backend-deploy", "database-migrate")


def check_ops_flows():
    # OPS_TARGET=<component>: reconcile exactly that component to HEAD; the
    # deploy is the only manual job, validation/build run automatically.
    for target, (automatic, deploy) in RECONCILE.items():
        created = run(web(OPS_TARGET=target))
        expected = {job: "on_success" for job in automatic} | {deploy: "manual"}
        assert created == expected, (target, created)
    assert run(web(OPS_TARGET="postgres")) is None  # unknown target: no pipeline
    assert run(web(OPS_TARGET="backend", OPS_TASK="cnpg-verify")) is None
    assert run(web(OPS_TARGET="backend", RUNTIME_CONFIG_ONLY="true")) is None
    assert run(scenario("schedule", branch="Dev", variables={"OPS_TARGET": "backend"})) is None
    assert run(scenario("web", branch="Dev_infra", variables={"OPS_TARGET": "backend"})) is None
    # The workflow allow list == the targets the job rules reconcile.
    import re
    workflow_text = str(CONFIG["workflow"])
    allowed = set(re.search(r"\$OPS_TARGET =~ /\^\(([^)]*)\)\$/", workflow_text).group(1).split("|"))
    ruled = set()
    for job in jobs(CONFIG).values():
        for rule in job.get("rules", []):
            match = re.search(r"\$OPS_TARGET =~ /\^\(([^)]*)\)\$/", rule.get("if", ""))
            if match:
                ruled |= set(match.group(1).split("|"))
    assert allowed == ruled == set(RECONCILE), (allowed, ruled)
    # OPS_TASK=<task>: only that task's job.
    for task, job in OPS_TASK_JOBS.items():
        assert run(web(OPS_TASK=task)) == {job: "manual"}, task
    assert "$OPS_TASK =~ /^(cnpg-verify|schema-verify)$/" in workflow_text
    assert "$OPS_TASK =~ /^(cnpg-switchover|cnpg-hibernate|cnpg-resume)$/" in workflow_text
    workflow_tasks = set()
    for match in re.finditer(r"\$OPS_TASK =~ /\^\(([^)]*)\)\$/", workflow_text):
        workflow_tasks |= set(match.group(1).split("|"))
    assert workflow_tasks == set(OPS_TASK_JOBS), workflow_tasks ^ set(OPS_TASK_JOBS)
    # Read-only tasks may be scheduled; mutating tasks need a person (web).
    # A scheduled mutating task would only yield an empty pipeline in the
    # simulator, so the workflow rule itself is checked too.
    for rule in CONFIG["workflow"]["rules"]:
        condition = rule.get("if", "")
        if any(task in condition for task in OPS_MUTATION_JOBS):
            assert '$CI_PIPELINE_SOURCE == "web"' in condition and "schedule" not in condition, condition
    for task in OPS_MUTATION_JOBS:
        assert run(scenario("schedule", branch="Dev", variables={"OPS_TASK": task})) is None, task
        assert run(scenario("web", branch="Dev_infra", variables={"OPS_TASK": task})) is None, task
        assert run(web(OPS_TASK=task, OPS_TARGET="cnpg")) is None, task
        assert set(run(web(OPS_TASK=task, DEPLOY_FREEZE="true"))) == {task, "freeze-notice"}, task
    # Ops-only jobs never exist in push or MR pipelines.
    ops_only = set(OPS_TASK_JOBS.values()) | {"backend-config-deploy"}
    for path in representative_files() + ["README.md"]:
        for scen in (push(path), mr(path)):
            assert not ops_only & set(run(scen) or {}), (path, run(scen))
    # Read-only ops jobs carry no environment; they share the DB lock.
    for job in OPS_TASK_JOBS.values():
        definition = jobs(CONFIG)[job]
        if job in OPS_MUTATION_JOBS:
            assert definition.get("environment") == OPS_ENVIRONMENT, job
            assert definition.get("allow_failure") is False, job
            assert not any("require-latest-desired-state.sh" in line for line in definition["script"]), job
        else:
            assert "environment" not in definition, job
        assert definition["resource_group"] == "saddallar-db-migration", job
        assert definition.get("needs") == [], job
        # One web rule for its task, then never.
        assert definition["rules"] == [
            {"if": f'$CI_COMMIT_BRANCH == "Dev" && $CI_PIPELINE_SOURCE == "web" && $OPS_TASK == "{job}"',
             "when": "manual", "allow_failure": False},
            {"when": "never"},
        ], (job, definition["rules"])
    # Only the switchover installs the (pinned) kubectl-cnpg plugin.
    for job in OPS_MUTATION_JOBS:
        installs = any("install-kubectl-cnpg.sh" in line for line in jobs(CONFIG)[job]["script"])
        assert installs == (job == "cnpg-switchover"), job


def check_deploy_policy():
    """Phase 7 requested scenarios: fixed per-job policy, no global mode."""
    frozen = {"DEPLOY_FREEZE": "true"}
    # Backend / Agent / MCP only: the deploy is automatic.
    for files, deploy in (([BACKEND_FILE], "backend-deploy"), ([AGENT_FILE], "agent-deploy"),
                          ([MCP_FILE], "mcp-deploy")):
        created = run(push(*files))
        assert created[deploy] == "on_success", (deploy, created)
        assert {j for j, w in created.items() if w == "manual"} == set(), (deploy, created)
        # DEPLOY_FREEZE=true: the same deploy waits for a click, with the notice.
        created = run(scenario("push", branch="Dev", variables=frozen, changed_files=files))
        assert created[deploy] == "manual" and created["freeze-notice"] == "on_success", (deploy, created)
    # Freeze with all three at once: all three manual.
    created = run(scenario("push", branch="Dev", variables=frozen, changed_files=[BACKEND_FILE, AGENT_FILE, MCP_FILE]))
    assert {job: created[job] for job in AUTO_DEPLOYS} == dict.fromkeys(AUTO_DEPLOYS, "manual"), created
    # Backend + Flyway: migrate is manual; backend-deploy is automatic but after it.
    created = run(push(BACKEND_FILE, MIGRATION))
    assert created["database-migrate"] == "manual" and created["backend-deploy"] == "on_success", created
    assert depends_on(created, "backend-deploy", "database-migrate")
    assert created["migration-pending-notice"] == "on_success"
    assert "migration-pending-notice" not in run(push(BACKEND_FILE))
    assert not any("migration-pending-notice" in str(job.get("needs")) for job in jobs(CONFIG).values())
    # CNPG / Kafka / Redis / Flyway only: still manual, also under a freeze.
    for files, deploy in (([CNPG_FILE], "cnpg-deploy"), ([KAFKA_FILE], "kafka-deploy"),
                          ([REDIS_FILE], "redis-deploy"), ([MIGRATION], "database-migrate")):
        assert run(push(*files))[deploy] == "manual", deploy
        assert run(scenario("push", branch="Dev", variables=frozen, changed_files=files))[deploy] == "manual", deploy
    # MR: no deploy at all.
    for files in ([BACKEND_FILE], [AGENT_FILE], [MCP_FILE], [BACKEND_FILE, MIGRATION], [CNPG_FILE, KAFKA_FILE, REDIS_FILE]):
        assert not {j for j in run(mr(*files)) or {} if stage_of(CONFIG, j) in MUTATION_STAGES}, files
    # A stale RUNTIME_DEPLOY_MODE project variable no longer changes anything.
    for value in ("manual", "auto"):
        assert run(scenario("push", branch="Dev", variables={"RUNTIME_DEPLOY_MODE": value},
                            changed_files=[BACKEND_FILE, MIGRATION, REDIS_FILE])) == run(
            push(BACKEND_FILE, MIGRATION, REDIS_FILE)), value
    # Contract: across every push rule, exactly AUTO_DEPLOYS can be automatic.
    automatic = set()
    for name, job in jobs(CONFIG).items():
        if stage_of(CONFIG, name) not in {"migrate", "deploy"} or name in READ_ONLY_IN_DEPLOY_STAGE:
            continue
        for index, rule in enumerate(job.get("rules", [])):
            if '$CI_PIPELINE_SOURCE == "push"' in rule.get("if", "") and rule.get("when", "on_success") != "manual":
                automatic.add(name)
                freeze = [r for r in job["rules"][:index] if 'DEPLOY_FREEZE == "true"' in r.get("if", "")]
                assert len(freeze) == 1 and freeze[0]["when"] == "manual", (name, freeze)
                assert freeze[0]["changes"] == rule["changes"], name
    assert automatic == AUTO_DEPLOYS, automatic
    # Superseded (guard exit 3) is a warning only where the deploy is automatic.
    for name, job in jobs(CONFIG).items():
        if name in AUTO_DEPLOYS:
            assert job["allow_failure"] == {"exit_codes": [3]}, name
            for rule in job["rules"]:
                if rule.get("when") == "manual":
                    assert rule.get("allow_failure") is False, (name, rule)  # clears exit codes
                else:
                    assert "allow_failure" not in rule, (name, rule)
        elif stage_of(CONFIG, name) in {"migrate", "deploy"}:
            assert job.get("allow_failure") in (None, False), (name, job.get("allow_failure"))


def check_deploy_freeze():
    # Always-manual deploys stay manual either way; no freeze notice without a freeze.
    assert run(push(CNPG_FILE))["cnpg-deploy"] == "manual"
    assert "freeze-notice" not in run(push(BACKEND_FILE))
    # A freeze never blocks ops or reconcile pipelines.
    assert run(web(OPS_TARGET="backend", DEPLOY_FREEZE="true"))["backend-deploy"] == "manual"
    assert set(run(web(OPS_TASK="cnpg-verify", DEPLOY_FREEZE="true"))) == {"cnpg-verify", "freeze-notice"}
    notice = jobs(CONFIG)["freeze-notice"]
    assert notice["rules"][0] == {"if": '$DEPLOY_FREEZE == "true"', "allow_failure": True}
    assert not any("freeze-notice" in str(job.get("needs")) for job in jobs(CONFIG).values())
    # Freeze rules exist only where they matter (the automatic deploys).
    frozen_jobs = {name for name, job in jobs(CONFIG).items()
                   if any('DEPLOY_FREEZE == "true"' in r.get("if", "") for r in job.get("rules", []))}
    assert frozen_jobs == AUTO_DEPLOYS | {"freeze-notice"}, frozen_jobs


# Measured per-job memory requests (k3s/infra/gitlab-runner/README.md): job ->
# (runner tag, request). Each request must stay within that runner's
# memory_request_overwrite_max_allowed.
MEMORY_REQUESTS = {
    "backend-test": ("k3s-ci", "2Gi"),
    "database-verify": ("k3s-ci", "2Gi"),
    "backend-build": ("k3s-build", "1.5Gi"),
}
MEMORY_REQUEST_CAPS = {"k3s-ci": "2Gi", "k3s-build": "1.5Gi"}


def gibibytes(value):
    number, unit = re.fullmatch(r"([0-9.]+)(Gi|Mi)", value).groups()
    return float(number) / (1024 if unit == "Mi" else 1)


def check_memory_requests():
    """KUBERNETES_MEMORY_REQUEST only where measured, never above the runner cap."""
    raised = {}
    for name, job in jobs(CONFIG).items():
        value = (job.get("variables") or {}).get("KUBERNETES_MEMORY_REQUEST")
        if value is not None:
            tags = job.get("tags") or []
            assert len(tags) == 1, (name, tags)  # one runner decides the cap
            raised[name] = (tags[0], value)
    assert raised == MEMORY_REQUESTS, raised
    for name, (tag, value) in raised.items():
        assert gibibytes(value) <= gibibytes(MEMORY_REQUEST_CAPS[tag]), (name, value, MEMORY_REQUEST_CAPS[tag])


def check_script_items_are_strings():
    for name, job in jobs(CONFIG).items():
        for key in ("before_script", "script", "after_script"):
            for item in job.get(key, []) or []:
                assert isinstance(item, str), (name, key, item)


def check_ci_shared_never_mutates():
    # Any shared CI file alone: validation only, never build/migrate/deploy.
    for pattern in CI_SHARED:
        path = representative(pattern)
        for scen in (push(path), mr(path)):
            created = run(scen) or {}
            assert "ci-policy-check" in created, (path, created)
            assert not {j for j in created if stage_of(CONFIG, j) in MUTATION_STAGES}, (path, created)
    everything = run(push(*[representative(p) for p in CI_SHARED]))
    assert not {j for j in everything if stage_of(CONFIG, j) in MUTATION_STAGES}, everything


def check_ci_policy_check():
    all_jobs = jobs(CONFIG)
    policy = all_jobs["ci-policy-check"]
    assert all("changes" not in rule for rule in policy["rules"]), policy["rules"]
    assert policy["image"]["name"].startswith("alpine:3.20@sha256:"), policy["image"]
    assert policy["tags"] == ["k3s-ci"] and "environment" not in policy
    script = "\n".join(policy["script"])
    for fragment in ("ci_paths.py check", "test-ci-pipeline-scenarios.py", "test-pre-live-ci-policy.py",
                     "test-require-latest-desired-state.sh"):
        assert fragment in script, fragment
    for forbidden in ("kubectl", "KUBE_CONTEXT", "SECRET", "curl", "wget", "glab"):
        assert forbidden not in script, forbidden
    # Never a precondition of a mutation: policy failures are stopped at MR time.
    for name, job in all_jobs.items():
        needs = [need if isinstance(need, str) else need["job"] for need in job.get("needs", []) or []]
        assert "ci-policy-check" not in needs, name
    # Present in every MR into Dev and every Dev push; absent from web/ops.
    for path in representative_files() + ["README.md", "docs/x.md"]:
        assert "ci-policy-check" in (run(mr(path)) or {}), path
        assert "ci-policy-check" in (run(push(path)) or {}), path
    assert "ci-policy-check" not in run(web(OPS_TASK="cnpg-verify"))
    assert "ci-policy-check" not in run(web(RUNTIME_CONFIG_ONLY="true"))


def check_ops_and_filtered_pipelines():
    # web + OPS_TASK=cnpg-verify creates cnpg-verify and nothing else.
    assert run(web(OPS_TASK="cnpg-verify")) == {"cnpg-verify": "manual"}
    # Ops and config-only flows are never mixed; unknown tasks are refused.
    assert run(web(OPS_TASK="cnpg-verify", RUNTIME_CONFIG_ONLY="true")) is None
    assert run(web(OPS_TASK="reconcile")) is None
    # Schedules are admitted only for known tasks; no job runs on schedule yet.
    assert run(scenario("schedule", branch="Dev")) is None
    assert run(scenario("schedule", branch="Dev", variables={"OPS_TASK": "cnpg-verify"})) is None
    # Feature branch pushes, MRs into other branches, and web on other branches.
    assert run(push(BE, branch="Dev_infra")) is None
    assert run(mr(BE, target="Dev_BE")) is None
    assert run(scenario("web", branch="Dev_infra", variables={"OPS_TASK": "cnpg-verify"})) is None
    # A Dev push that touches no component path runs only the policy check.
    assert run(push("README.md")) == {"ci-policy-check": "on_success"}


def check_invariants_for_every_path():
    files = representative_files()
    assert len(files) > 20, files
    for path in files + ["README.md"]:
        mr_jobs = run(mr(path)) or {}
        # MR pipelines never build, migrate or deploy.
        assert not {job for job in mr_jobs if stage_of(CONFIG, job) in MUTATION_STAGES}, (path, mr_jobs)
        # runtime-validate reads protected secrets: never in MR pipelines.
        assert "runtime-validate" not in mr_jobs, path
        # Push pipelines: every job's needs are satisfiable (simulate raises otherwise).
        push_jobs = run(push(path)) or {}
        # Only the three app deploys are automatic; every other mutation is manual.
        for job, when in push_jobs.items():
            if stage_of(CONFIG, job) in {"migrate", "deploy"} and job not in READ_ONLY_IN_DEPLOY_STAGE:
                assert when == ("on_success" if job in AUTO_DEPLOYS else "manual"), (path, job, when)
    # Everything at once (the Lint dry-run equivalent) is also consistent.
    everything = run(push(*files))
    assert "cnpg-verify" not in everything and "backend-config-deploy" not in everything


def check_mutations_only_in_push_or_explicit_web():
    web_flows = {
        "backend-config-deploy": "RUNTIME_CONFIG_ONLY",
        "redis-deploy": "REDIS_CONFIG_ONLY",
    }
    for name, job in jobs(CONFIG).items():
        if stage_of(CONFIG, name) not in {"migrate", "deploy"} or name in READ_ONLY_IN_DEPLOY_STAGE:
            continue
        for rule in job["rules"]:
            condition = rule.get("if", "")
            if rule.get("when") == "never":
                continue
            assert condition, (name, rule)
            if '$CI_PIPELINE_SOURCE == "push"' in condition:
                continue
            if name in OPS_MUTATION_JOBS:
                # Operator actions: web + their OPS_TASK only.
                assert f'$OPS_TASK == "{name}"' in condition and '"web"' in condition, (name, condition)
                assert "changes" not in rule, (name, rule)
                continue
            if "$OPS_TARGET" in condition:
                # Phase 6 reconcile: web only, one explicit click, no changes.
                assert rule.get("when") == "manual" and "changes" not in rule, (name, rule)
                continue
            assert name in web_flows and web_flows[name] in condition, (name, condition)
            assert "changes" not in rule, (name, rule)


def check_environments():
    all_jobs = jobs(CONFIG)
    mutation_jobs = {
        name for name in all_jobs
        if stage_of(CONFIG, name) in {"migrate", "deploy"}
        and name not in READ_ONLY_IN_DEPLOY_STAGE | OPS_MUTATION_JOBS
    }
    assert mutation_jobs == set(EXPECTED_ENVIRONMENTS), mutation_jobs ^ set(EXPECTED_ENVIRONMENTS)
    for name, job in all_jobs.items():
        environment = job.get("environment")
        if name in OPS_MUTATION_JOBS:
            assert environment == OPS_ENVIRONMENT, (name, environment)
        elif name in EXPECTED_ENVIRONMENTS:
            # action defaults to start: the job creates a deployment and is
            # subject to "Prevent outdated deployment jobs".
            assert environment == {
                "name": EXPECTED_ENVIRONMENTS[name],
                "deployment_tier": "development",
            }, (name, environment)
        else:
            assert environment is None, (name, environment)
    # Config-only and normal Backend deploys share one deployment history so an
    # outdated normal deploy cannot undo a newer config-only deploy.
    assert all_jobs["backend-deploy"]["environment"] == all_jobs["backend-config-deploy"]["environment"]
    # database-migrate is bounded as a whole (preflight + Flyway Job).
    assert all_jobs["database-migrate"]["timeout"] == "15m"


def guard_sections():
    sections, current = {}, None
    for raw in GUARD_PATHS_FILE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            current = line[1:-1]
            assert current not in sections, f"duplicate guard section {current}"
            sections[current] = set()
            continue
        assert current, f"guard path outside a section: {line}"
        sections[current].add(line)
    return sections


def check_latest_desired_state_guard():
    all_jobs = jobs(CONFIG)
    sections = guard_sections()
    # Exactly the mutation jobs are guarded, each with its own section.
    assert set(sections) == set(EXPECTED_ENVIRONMENTS), set(sections) ^ set(EXPECTED_ENVIRONMENTS)
    for name, guarded in sections.items():
        job = all_jobs[name]
        # The guard is the first thing the job runs: nothing mutates before it.
        assert job["script"][0] == GUARD_SCRIPT.format(job=name), (name, job["script"][0])
        assert sum("require-latest-desired-state.sh" in line for line in job["script"]) == 1, name
        assert any("apk add" in line and " git" in line for line in job["before_script"]), name
        # Every trigger path is compared: rules:changes ⊆ guard paths.
        for rule in job["rules"]:
            missing = set(rule.get("changes", [])) - guarded
            assert not missing, (name, missing)
        # Image sources and deploy scripts are compared too.
        assert REQUIRED_GUARD_PATHS[name] <= guarded, (name, REQUIRED_GUARD_PATHS[name] - guarded)
        # Shared CI files are not desired state: they never block an old pipeline.
        assert not set(CI_SHARED) & guarded, (name, set(CI_SHARED) & guarded)
    assert "BE/**/*" not in sections["backend-config-deploy"]
    # Read-only jobs never run the deploy guard.
    for name, job in all_jobs.items():
        if name not in sections:
            assert '/k3s/runtime/scripts/require-latest-desired-state.sh"' not in str(job.get("script")), name


def main():
    check_expression_semantics()
    check_workflow_itself()
    check_requested_scenarios()
    check_ci_shared_never_mutates()
    check_flyway_separation()
    check_ops_flows()
    check_deploy_policy()
    check_deploy_freeze()
    check_script_items_are_strings()
    check_memory_requests()
    check_ci_policy_check()
    check_ops_and_filtered_pipelines()
    check_invariants_for_every_path()
    check_mutations_only_in_push_or_explicit_web()
    check_environments()
    check_latest_desired_state_guard()
    print("CI pipeline scenarios: PASS")


if __name__ == "__main__":
    main()
