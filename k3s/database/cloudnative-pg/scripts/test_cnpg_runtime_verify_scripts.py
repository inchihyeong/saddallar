#!/usr/bin/env python3
"""Static contract for the read-only verifier and its use in deploy-cnpg.sh."""

import re
import unittest
from pathlib import Path

import yaml

SCRIPT_DIR = Path(__file__).resolve().parent
VERIFY = (SCRIPT_DIR / "verify-cnpg-runtime.sh").read_text(encoding="utf-8")
DEPLOY = (SCRIPT_DIR / "deploy-cnpg.sh").read_text(encoding="utf-8")
COLLECTOR = (SCRIPT_DIR / "pg-collector.sh").read_text(encoding="utf-8")
REPO_ROOT = SCRIPT_DIR.parents[3]
SCHEMA_CHECK = (REPO_ROOT / "k3s" / "database" / "flyway" / "scripts" / "verify-schema-version.sh").read_text(
    encoding="utf-8")
# Every read-only script that talks to the cluster.
READERS = {"verify-cnpg-runtime.sh": VERIFY, "pg-collector.sh": COLLECTOR, "verify-schema-version.sh": SCHEMA_CHECK}
JOB = yaml.safe_load((SCRIPT_DIR / "pg-collector-job.yaml").read_text(encoding="utf-8"))
CNPG_SQL = SCRIPT_DIR / "sql" / "cnpg-runtime.sql"
FLYWAY_SQL = REPO_ROOT / "k3s" / "database" / "flyway" / "sql" / "flyway-history.sql"


def sql_body(path):
    return "\n".join(line for line in path.read_text(encoding="utf-8").splitlines()
                     if not line.strip().startswith("--")).strip()

ALLOWED_KUBE_VERBS = {"auth", "get", "logs", "create", "delete"}
FORBIDDEN_KUBECTL_VERBS = {
    "apply", "patch", "edit", "exec", "annotate", "label", "scale", "rollout", "replace",
    "cordon", "uncordon", "drain", "taint", "set", "cp", "port-forward", "attach", "run", "debug",
}
FORBIDDEN_SQL = re.compile(
    r"(?i)\b(pg_reload_conf|pg_promote|pg_cancel_backend|pg_terminate_backend|pg_logical_emit_message|"
    r"alter|set|insert|update|delete|create|drop|grant|revoke|truncate|copy|call|do)\b"
)
FORBIDDEN_CORRECTIVE = re.compile(r"(?i)pg_reload_conf|pg_promote|ALTER SYSTEM|kubectl[^\n]*\bexec\b|\bpromote\b")


def code_lines(text):
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            yield stripped


def kube_verbs(text):
    verbs = []
    for line in code_lines(text):
        for match in re.finditer(r'(?:^|[\s(|$])kube\s+(.*)', line):
            args = match.group(1).split()
            while args and args[0] in ("-n",):
                args = args[2:]
            if args:
                verbs.append((args[0], line))
    return verbs


class VerifierAllowlistTest(unittest.TestCase):
    def test_every_kube_call_uses_an_allowed_verb(self):
        creates = deletes = 0
        for name, text in READERS.items():
            for verb, line in kube_verbs(text):
                self.assertIn(verb, ALLOWED_KUBE_VERBS, (name, line))
                if verb == "create":
                    creates += 1
                    self.assertEqual("pg-collector.sh", name, line)
                    self.assertIn('create -f "${manifest}"', line)
                if verb == "delete":
                    deletes += 1
                    self.assertEqual("pg-collector.sh", name, line)
                    self.assertRegex(line, r'delete job "\$\{PG_COLLECTOR_JOB\}"')
        self.assertEqual((1, 1), (creates, deletes))

    def test_direct_kubectl_is_limited_to_context_kustomize_and_the_wrapper(self):
        for name, text in READERS.items():
            for line in code_lines(text):
                # kubectl in command position (line start, $(, pipe, &&, ;, if/!).
                for match in re.finditer(r"(?:^|\$\(|\|\s*|&&\s*|;\s*|\bif\s+|!\s+)kubectl\s+(\S+)", line):
                    self.assertIn(match.group(1), {'--context', 'config', 'kustomize'}, (name, line))
                self.assertNotRegex(line, r"\bkubectl\s+--context\s+\S+\s+(?!\"\$@\")", line)

    def test_no_mutating_or_corrective_operations(self):
        for name, text in READERS.items():
            for line in code_lines(text):
                for verb in FORBIDDEN_KUBECTL_VERBS:
                    self.assertNotRegex(line, rf"\bkube(ctl)?\b[^|;]*\s{re.escape(verb)}\s", (name, line))
                self.assertNotRegex(line, FORBIDDEN_CORRECTIVE, (name, line))
        for line in code_lines(DEPLOY):
            self.assertNotRegex(line, FORBIDDEN_CORRECTIVE, line)

    def test_readers_use_the_shared_collector(self):
        for text in (VERIFY, SCHEMA_CHECK):
            self.assertIn("pg-collector.sh", text)
            self.assertIn("pg_collector_preflight", text)
            self.assertNotIn("PG_COLLECT_JSON_BEGIN", text)  # parsing lives in the library only


class CollectorJobTest(unittest.TestCase):
    def container(self):
        return JOB["spec"]["template"]["spec"]["containers"][0]

    def test_collector_sql_files_are_single_selects(self):
        for path in (CNPG_SQL, FLYWAY_SQL):
            sql = sql_body(path)
            self.assertTrue(sql.upper().startswith("SELECT JSON_BUILD_OBJECT("), path)
            self.assertNotIn(";", sql, path)
            self.assertIsNone(FORBIDDEN_SQL.search(sql.replace("current_setting", "")), (path, sql))
            self.assertNotIn("pg_file_settings", sql)
        cnpg = sql_body(CNPG_SQL)
        self.assertIn("current_setting('cnpg.synchronous_standby_names_metadata', true)", cnpg)
        self.assertIn("pg_is_in_recovery()", cnpg)
        self.assertIn("inet_server_addr()", cnpg)
        self.assertIn("FROM pg_stat_replication", cnpg)
        flyway = sql_body(FLYWAY_SQL)
        self.assertIn("FROM flyway_schema_history", flyway)
        self.assertIn("pg_is_in_recovery()", flyway)

    def test_template_is_filled_only_by_the_collector(self):
        env = {e["name"]: e.get("value") for e in self.container()["env"]}
        self.assertEqual("__COLLECT_SQL__", env["COLLECT_SQL"])
        self.assertEqual("__DATABASE__", env["PGDATABASE"])
        self.assertEqual("__JOB_NAME__", JOB["metadata"]["name"])
        self.assertIn('pg_collect cnpg-verify postgres "${SCRIPTS_DIR}/sql/cnpg-runtime.sql"', VERIFY)
        self.assertIn('pg_collect flyway-schema "${DATABASE}"', SCHEMA_CHECK)
        self.assertIn('DATABASE="saddallar"', SCHEMA_CHECK)

    def test_job_is_pinned_bounded_and_uses_only_the_monitor_secret(self):
        spec, pod = JOB["spec"], JOB["spec"]["template"]["spec"]
        self.assertRegex(self.container()["image"], r"^ghcr\.io/cloudnative-pg/postgresql@sha256:[0-9a-f]{64}$")
        self.assertEqual(0, spec["backoffLimit"])
        self.assertGreater(spec["ttlSecondsAfterFinished"], 0)
        self.assertGreater(spec["activeDeadlineSeconds"], 0)
        self.assertIs(False, pod["automountServiceAccountToken"])
        self.assertIs(True, pod["securityContext"]["runAsNonRoot"])
        secret_refs = {
            (e["valueFrom"]["secretKeyRef"]["name"], e["valueFrom"]["secretKeyRef"]["key"])
            for e in self.container()["env"] if "valueFrom" in e
        }
        self.assertEqual({("saddallar-db-monitor", "username"), ("saddallar-db-monitor", "password")}, secret_refs)
        self.assertEqual("require", next(e["value"] for e in self.container()["env"] if e["name"] == "PGSSLMODE"))


class DeployUsesVerifierTest(unittest.TestCase):
    def test_deploy_polls_git_expectation_and_requires_three_passes(self):
        wait = (SCRIPT_DIR / "cnpg-runtime-wait.sh").read_text(encoding="utf-8")
        self.assertIn('VERIFY_SCRIPT="${CNPG_DIR}/scripts/verify-cnpg-runtime.sh"', DEPLOY)
        self.assertIn('source "${CNPG_DIR}/scripts/cnpg-runtime-wait.sh"', DEPLOY)
        self.assertIn('cnpg_wait_for_runtime git "${SEMANTIC_SECONDS}"', DEPLOY)
        self.assertNotIn("--expect-from=live", DEPLOY)
        # The shared loop: 3 consecutive passes, any failure resets the streak.
        self.assertIn("CNPG_REQUIRED_CONSECUTIVE_PASSES=3\n", wait)
        self.assertIn("      streak=0\n", wait)
        self.assertIn('--expect-from="${expect_from}" --no-diagnostics', wait)
        self.assertNotIn("|| true", wait.split("cnpg_wait_for_runtime() {", 1)[1])
        # The verifier path is not overridable from the environment.
        self.assertNotRegex(DEPLOY, r"VERIFY_SCRIPT=\"\$\{[A-Z_]+:-")

    def test_deploy_keeps_existing_safety_checks(self):
        for fragment in (
            'fail "Refusing deployment outside runtime-dev Agent context."',
            'kubectl config current-context)" == "${KUBE_CONTEXT}"',
            "apply --dry-run=server -k",
            "Unsafe direct transition single -> ha-sync",
            "Unsafe direct transition ha-sync -> single",
            "cnpg_preflight.py\" ha-nodes",
            "cnpg_preflight.py\" single-primary",
            "can_i patch clusters.postgresql.cnpg.io",
        ):
            self.assertIn(fragment, DEPLOY)
        self.assertLess(DEPLOY.index("apply --dry-run=server -k"), DEPLOY.index('apply -k "${ENV_DIR}"\nRESULT_APPLY="OK"'))

    def test_job_timeout_budget_is_checked_before_any_mutation(self):
        self.assertNotIn("MAX_WAIT_BUDGET", DEPLOY)
        budget = DEPLOY.index('fail_budget "Job timeout budget too small')
        self.assertLess(budget, DEPLOY.index("apply --dry-run=server -k"))
        self.assertIn('RESULT_PREFLIGHT="FAIL(job-timeout-budget)"', DEPLOY)
        self.assertIn('[[ "${CI_JOB_TIMEOUT:-}" =~ ^[1-9][0-9]*$ ]]', DEPLOY)
        self.assertIn('"${CI_JOB_STARTED_AT:-}"', DEPLOY)
        self.assertIn("must not be set in CI", DEPLOY)

        def constant(text, name):
            return int(re.search(rf"^{name}=(\d+)$", text, re.M).group(1))

        # One verify round may start just before the semantic deadline and run
        # for the full collector timeout; the budget must cover it.
        self.assertGreaterEqual(
            constant(DEPLOY, "ROUND_OVERRUN_SECONDS"), constant(COLLECTOR, "PG_COLLECTOR_TIMEOUT_SECONDS") + 30
        )

    def test_sync_demotion_exemption_is_shared_and_preflight_only(self):
        self.assertIn('cnpg_profiles.py" demotion', DEPLOY)
        self.assertIn('cnpg_preflight.py" primary-ready', DEPLOY)
        self.assertIn('cnpg_preflight.py" ha-nodes', DEPLOY)
        # The rule itself is not re-implemented in the shell script.
        self.assertNotRegex(DEPLOY, r'==\s*"ha-sync"')
        self.assertNotRegex(DEPLOY, r'==\s*"ha-async"')
        # The exemption only affects preflight; nothing after dry-run reads it.
        dry_run = DEPLOY.index("apply --dry-run=server -k")
        self.assertTrue(all(m.start() < dry_run for m in re.finditer(r"SYNC_DEMOTION", DEPLOY)))
        self.assertTrue(all(m.start() < dry_run for m in re.finditer(r"DEMOTION_PRIMARY", DEPLOY)))

    def test_profile_classification_is_shared(self):
        self.assertIn('cnpg_profiles.py" rendered', DEPLOY)
        self.assertIn('cnpg_profiles.py" live', DEPLOY)
        self.assertNotIn("expected_sync = {", DEPLOY)



OPS_COMMON = (SCRIPT_DIR / "ops-common.sh").read_text(encoding="utf-8")
OPS_SWITCHOVER = (SCRIPT_DIR / "ops-cnpg-switchover.sh").read_text(encoding="utf-8")
OPS_HIBERNATION = (SCRIPT_DIR / "ops-cnpg-hibernation.sh").read_text(encoding="utf-8")
INSTALL_PLUGIN = (SCRIPT_DIR / "install-kubectl-cnpg.sh").read_text(encoding="utf-8")
RUNTIME_WAIT = (SCRIPT_DIR / "cnpg-runtime-wait.sh").read_text(encoding="utf-8")


class OpsScriptContractTest(unittest.TestCase):
    """Each mutating ops task has exactly one mutating call, after its preflight."""

    def kube_calls(self, text):
        return [(verb, line) for verb, line in kube_verbs(text)]

    def test_common_and_wait_lib_are_read_only(self):
        for name, text in (("ops-common.sh", OPS_COMMON), ("cnpg-runtime-wait.sh", RUNTIME_WAIT)):
            for verb, line in self.kube_calls(text):
                self.assertIn(verb, {"auth", "get"}, (name, line))
            self.assertNotRegex(text, r"kubectl[^\n]*\b(apply|patch|annotate|delete|exec|promote)\b", name)

    def test_switchover_only_promotes_through_the_plugin(self):
        for verb, line in self.kube_calls(OPS_SWITCHOVER):
            self.assertIn(verb, {"auth", "get"}, line)
        direct = [line for line in code_lines(OPS_SWITCHOVER) if re.match(r"kubectl\s", line)]
        self.assertEqual(
            ['kubectl cnpg promote "${CLUSTER}" "${TARGET}" -n "${NAMESPACE}" --context "${KUBE_CONTEXT}"'], direct)
        for word in ("apply", "patch", "annotate", "delete", "exec", "pg_promote", "fencing", "restart"):
            self.assertNotRegex("\n".join(code_lines(OPS_SWITCHOVER)), rf"\b(kube|kubectl)\b[^\n]*\b{word}\b"
                                if word != "pg_promote" else r"pg_promote")
        # Preflight (target format, verifier PASS, replica facts) comes first.
        promote = OPS_SWITCHOVER.index('\nkubectl cnpg promote "${CLUSTER}"')
        for guard in ("OPS_TARGET_INSTANCE must name", "--expect-from=live", "is fenced",
                      "not a quorum standby", "Running, Ready replica", "hibernated"):
            self.assertLess(OPS_SWITCHOVER.index(guard), promote, guard)
        # Post-check reuses the shared streak and never promotes again.
        self.assertIn("cnpg_wait_for_runtime live", OPS_SWITCHOVER[promote:])
        self.assertEqual(1, "\n".join(code_lines(OPS_SWITCHOVER)).count("cnpg promote"))

    def test_hibernation_only_toggles_its_annotation(self):
        mutating = [(verb, line) for verb, line in self.kube_calls(OPS_HIBERNATION) if verb not in {"auth", "get"}]
        self.assertEqual(
            [("annotate", 'kube -n "${NAMESPACE}" annotate cluster "${CLUSTER}" --overwrite cnpg.io/hibernation=on'),
             ("annotate", 'kube -n "${NAMESPACE}" annotate cluster "${CLUSTER}" cnpg.io/hibernation-')],
            mutating)
        self.assertFalse([line for line in code_lines(OPS_HIBERNATION) if re.match(r"kubectl\s", line)])
        first_annotate = OPS_HIBERNATION.index(" annotate cluster")
        for guard in ("already hibernated", "is not hibernated", "--expect-from=live",
                      "cnpg_preflight.py\" single-node", "cnpg_preflight.py\" ha-nodes"):
            self.assertLess(OPS_HIBERNATION.index(guard), first_annotate, guard)
        self.assertIn("cnpg_wait_for_runtime live", OPS_HIBERNATION[first_annotate:])

    def test_ops_scripts_share_the_context_guard(self):
        for text in (OPS_SWITCHOVER, OPS_HIBERNATION):
            self.assertIn('source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/ops-common.sh"', text)
        for guard in ('[[ "${KUBE_CONTEXT}" == "${EXPECTED_CONTEXT}" ]]',
                      '[[ "$(kubectl config current-context)" == "${KUBE_CONTEXT}" ]]',
                      'kubectl --context "${KUBE_CONTEXT}" "$@"'):
            self.assertIn(guard, OPS_COMMON)

    def test_plugin_install_is_pinned_and_verified(self):
        self.assertIn('VERSION="1.30.1"', INSTALL_PLUGIN)
        self.assertRegex(INSTALL_PLUGIN, r'SHA256="[0-9a-f]{64}"')
        self.assertIn("sha256sum -c", INSTALL_PLUGIN)
        self.assertLess(INSTALL_PLUGIN.index("sha256sum -c"), INSTALL_PLUGIN.index("tar "))
        # The operator is installed outside Git; its upgrade procedure must
        # name this pin so both move together.
        readme = (SCRIPT_DIR.parent / "README.md").read_text(encoding="utf-8")
        version = re.search(r'VERSION="([0-9.]+)"', INSTALL_PLUGIN).group(1)
        self.assertIn(f"### Operator {version} maintenance procedure", readme)
        self.assertIn("install-kubectl-cnpg.sh", readme)


if __name__ == "__main__":
    unittest.main()
