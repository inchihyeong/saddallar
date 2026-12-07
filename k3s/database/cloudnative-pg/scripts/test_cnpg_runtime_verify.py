#!/usr/bin/env python3
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from cnpg_profiles import EXPECTED_SYNC, ProfileError, classify_profile, is_sync_demotion
from cnpg_runtime_verify import (
    SyncConfig,
    build_report,
    evaluate,
    parse_sync_standby_names,
    render_table,
    resolve_expected_profile,
)

SCRIPT_DIR = Path(__file__).resolve().parent
PRIMARY, REPLICAS = "saddallar-db-1", ["saddallar-db-2", "saddallar-db-3"]
IPS = {"saddallar-db-1": "10.42.1.10", "saddallar-db-2": "10.42.2.10", "saddallar-db-3": "10.42.3.10"}
NODES = {"saddallar-db-1": "app-01", "saddallar-db-2": "app-02", "saddallar-db-3": "app-03"}
SSN = 'ANY 1 ("saddallar-db-2","saddallar-db-3","saddallar-db-1")'
METADATA = json.dumps({"method": "ANY", "number": 1, "standbyNames": REPLICAS + [PRIMARY]})


def cluster_spec(profile):
    affinity = {"nodeSelector": {"database": "postgres"}}
    spec = {"instances": 3, "affinity": affinity}
    if profile == "single":
        spec["instances"] = 1
        affinity["nodeSelector"]["database-single"] = "primary"
    else:
        affinity.update(enablePodAntiAffinity=True, topologyKey="kubernetes.io/hostname",
                        podAntiAffinityType="required")
    if profile == "ha-sync":
        spec["postgresql"] = {"synchronous": dict(EXPECTED_SYNC)}
    return spec


def pod(name, role):
    return {
        "metadata": {"name": name, "labels": {
            "cnpg.io/cluster": "saddallar-db", "cnpg.io/podRole": "instance", "cnpg.io/instanceRole": role}},
        "spec": {"nodeName": NODES[name], "volumes": [{"persistentVolumeClaim": {"claimName": name}}]},
        "status": {"phase": "Running", "podIP": IPS[name], "conditions": [{"type": "Ready", "status": "True"}]},
    }


def healthy(profile):
    """A snapshot that must PASS for the given profile."""
    replicas = [] if profile == "single" else REPLICAS
    names = [PRIMARY] + replicas
    sync = profile == "ha-sync"
    snapshot = {
        "cluster": {
            "kind": "Cluster",
            "spec": cluster_spec(profile),
            "status": {
                "phase": "Cluster in healthy state",
                "readyInstances": len(names),
                "currentPrimary": PRIMARY,
                "targetPrimary": PRIMARY,
                "conditions": [{"type": "Ready", "status": "True"}],
            },
        },
        "pods": {"items": [pod(PRIMARY, "primary")] + [pod(name, "replica") for name in replicas]},
        "pvcs": {"items": [{"metadata": {"name": name}, "status": {"phase": "Bound"}} for name in names]},
        "nodes": {"items": [
            {"metadata": {"name": NODES[name], "labels": {
                "database": "postgres", **({"database-single": "primary"} if name == PRIMARY else {})}}}
            for name in names]},
        "failover_quorum": None,
        "pg": {
            "in_recovery": False,
            "server_addr": IPS[PRIMARY],
            "conf_load_time": "2026-09-24 10:00:00+00",
            "synchronous_standby_names": SSN if sync else "",
            "sync_metadata": METADATA if sync else None,
            "settings": [{"name": "synchronous_standby_names", "setting": SSN if sync else "",
                          "source": "configuration file" if sync else "default", "pending_restart": False}],
            "pending_restart": [],
            "replication": [{"application_name": name, "state": "streaming",
                             "sync_state": "quorum" if sync else "async"} for name in replicas],
        },
    }
    if sync:
        snapshot["failover_quorum"] = {"status": {
            "method": "ANY", "primary": PRIMARY, "standbyNames": list(REPLICAS), "standbyNumber": 1}}
    return snapshot


def node_down(sync_released=True):
    """After ha-sync -> ha-async with app-03 (replica saddallar-db-3) down."""
    snapshot = healthy("ha-async")
    status = snapshot["cluster"]["status"]
    status.update(readyInstances=2, phase="Waiting for the instances to become active")
    status["conditions"][0]["status"] = "False"
    down = next(p for p in snapshot["pods"]["items"] if p["metadata"]["name"] == "saddallar-db-3")
    down["status"]["conditions"][0]["status"] = "False"
    snapshot["pg"]["replication"] = [
        row for row in snapshot["pg"]["replication"] if row["application_name"] != "saddallar-db-3"]
    if not sync_released:
        # Same shape as the reload incident: file changed, runtime still sync.
        snapshot["pg"]["synchronous_standby_names"] = SSN
        snapshot["pg"]["settings"][0].update(setting=SSN, source="configuration file")
        snapshot["pg"]["replication"][0]["sync_state"] = "quorum"
    return snapshot


def failed(snapshot, profile):
    return {check.name for check in evaluate(snapshot, profile) if check.status == "FAIL"}


class SyncStandbyNamesParsingTest(unittest.TestCase):
    def test_equivalent_forms_normalize_to_the_same_value(self):
        expected = SyncConfig("ANY", 1, frozenset({"saddallar-db-2", "saddallar-db-3", "saddallar-db-1"}))
        for value in (
            SSN,
            'ANY 1 ("saddallar-db-3", "saddallar-db-1","saddallar-db-2")',
            'any 1 (  "saddallar-db-2" , saddallar-db-3,"SADDALLAR-DB-1"  )',
            '  ANY   1("saddallar-db-1","saddallar-db-2","saddallar-db-3")  ',
        ):
            self.assertEqual(expected, parse_sync_standby_names(value), value)

    def test_empty_and_legacy_forms(self):
        self.assertIsNone(parse_sync_standby_names(""))
        self.assertIsNone(parse_sync_standby_names("   "))
        self.assertEqual(SyncConfig("FIRST", 1, frozenset({"a", "b"})), parse_sync_standby_names("a, b"))
        self.assertEqual(SyncConfig("FIRST", 2, frozenset({"a", "b"})), parse_sync_standby_names("2 (a, b)"))
        self.assertEqual(frozenset({'we"ird'}), parse_sync_standby_names('ANY 1 ("we""ird")').names)


class ProfileSharingTest(unittest.TestCase):
    def test_classifier_matches_checked_in_overlays(self):
        from cnpg_profiles import load_rendered_cluster_spec
        root = SCRIPT_DIR.parent
        for profile in ("single", "ha-async", "ha-sync"):
            rendered = subprocess.run(
                ["kubectl", "kustomize", str(root / "overlays" / profile)],
                check=True, capture_output=True, text=True).stdout
            with tempfile.NamedTemporaryFile("w", suffix=".yaml") as handle:
                handle.write(rendered)
                handle.flush()
                self.assertEqual(profile, classify_profile(load_rendered_cluster_spec(handle.name)))

    def test_unknown_spec_is_rejected(self):
        spec = cluster_spec("ha-sync")
        spec["postgresql"]["synchronous"]["number"] = 2
        with self.assertRaisesRegex(ProfileError, "unknown"):
            classify_profile(spec)
        with self.assertRaises(ProfileError):
            classify_profile({"instances": 2, "affinity": {"nodeSelector": {"database": "postgres"}}})


class HealthyProfilesTest(unittest.TestCase):
    def test_each_profile_passes_when_runtime_matches(self):
        for profile in ("single", "ha-async", "ha-sync"):
            self.assertEqual(set(), failed(healthy(profile), profile), profile)

    def test_ha_sync_passes_with_reordered_quoted_spaced_names(self):
        snapshot = healthy("ha-sync")
        snapshot["pg"]["synchronous_standby_names"] = 'any 1 ( saddallar-db-1, "saddallar-db-3" ,"saddallar-db-2")'
        self.assertEqual(set(), failed(snapshot, "ha-sync"))


class IncidentReproductionTest(unittest.TestCase):
    """ha-async -> ha-sync: CR correct, PostgreSQL still async (no reload)."""

    def incident(self):
        snapshot = healthy("ha-sync")
        snapshot["pg"].update(
            synchronous_standby_names="",
            sync_metadata=None,
            settings=[{"name": "synchronous_standby_names", "setting": "", "source": "default",
                       "pending_restart": False}],
        )
        for row in snapshot["pg"]["replication"]:
            row["sync_state"] = "async"
        snapshot["failover_quorum"] = {"status": {}}
        return snapshot

    def test_incident_fails_every_runtime_gate(self):
        self.assertEqual(
            {
                "pg.synchronous_standby_names",
                "pg.synchronous_standby_names_source",
                "pg.sync_state",
                "pg.sync_metadata",
                "failover_quorum.status",
            },
            failed(self.incident(), "ha-sync"),
        )

    def test_default_source_alone_fails(self):
        snapshot = healthy("ha-sync")
        snapshot["pg"]["settings"][0]["source"] = "default"
        self.assertEqual({"pg.synchronous_standby_names_source"}, failed(snapshot, "ha-sync"))

    def test_file_has_any_but_runtime_is_empty_fails(self):
        # pg_file_settings is not readable by pg_monitor; the runtime value and
        # its source are what the verifier sees in this state.
        snapshot = healthy("ha-sync")
        snapshot["pg"]["synchronous_standby_names"] = ""
        snapshot["pg"]["settings"][0].update(setting="", source="default")
        self.assertTrue({"pg.synchronous_standby_names", "pg.synchronous_standby_names_source"}
                        <= failed(snapshot, "ha-sync"))

    def test_stale_ready_true_does_not_hide_semantic_mismatch(self):
        snapshot = self.incident()
        self.assertEqual("True", snapshot["cluster"]["status"]["conditions"][0]["status"])
        self.assertEqual("Cluster in healthy state", snapshot["cluster"]["status"]["phase"])
        result = failed(snapshot, "ha-sync")
        self.assertNotIn("cluster.ready_condition", result)
        self.assertIn("pg.synchronous_standby_names", result)

    def test_empty_failover_quorum_status_fails(self):
        snapshot = healthy("ha-sync")
        snapshot["failover_quorum"] = {"status": {}}
        self.assertEqual({"failover_quorum.status"}, failed(snapshot, "ha-sync"))
        snapshot["failover_quorum"] = None
        self.assertEqual({"failover_quorum.status"}, failed(snapshot, "ha-sync"))


class ClusterGateTest(unittest.TestCase):
    def test_current_primary_must_match_primary_pod(self):
        snapshot = healthy("ha-sync")
        snapshot["cluster"]["status"].update(currentPrimary="saddallar-db-2", targetPrimary="saddallar-db-2")
        self.assertIn("cluster.primary_consistent", failed(snapshot, "ha-sync"))

    def test_current_primary_must_equal_target_primary(self):
        snapshot = healthy("ha-async")
        snapshot["cluster"]["status"]["targetPrimary"] = "saddallar-db-2"
        self.assertEqual({"cluster.primary_consistent"}, failed(snapshot, "ha-async"))

    def test_ready_condition_and_ready_instances(self):
        snapshot = healthy("ha-async")
        snapshot["cluster"]["status"]["conditions"][0]["status"] = "False"
        snapshot["cluster"]["status"]["readyInstances"] = 2
        self.assertEqual({"cluster.ready_condition", "cluster.ready_instances"}, failed(snapshot, "ha-async"))

    def test_hibernation_fails_closed(self):
        snapshot = healthy("ha-sync")
        snapshot["cluster"].setdefault("metadata", {}).setdefault("annotations", {})["cnpg.io/hibernation"] = "on"
        self.assertIn("cluster.not_hibernated", failed(snapshot, "ha-sync"))
        # Condition still True after the annotation was removed: still hibernated.
        snapshot = healthy("ha-sync")
        snapshot["cluster"]["status"].setdefault("conditions", []).append(
            {"type": "cnpg.io/hibernation", "status": "True"})
        self.assertIn("cluster.not_hibernated", failed(snapshot, "ha-sync"))
        # "off" and a False condition are not hibernated.
        snapshot = healthy("ha-sync")
        snapshot["cluster"].setdefault("metadata", {}).setdefault("annotations", {})["cnpg.io/hibernation"] = "off"
        snapshot["cluster"]["status"].setdefault("conditions", []).append(
            {"type": "cnpg.io/hibernation", "status": "False"})
        self.assertNotIn("cluster.not_hibernated", failed(snapshot, "ha-sync"))

    def test_phase_is_not_a_gate(self):
        snapshot = healthy("ha-async")
        snapshot["cluster"]["status"]["phase"] = "Waiting for the instances to become active"
        self.assertEqual(set(), failed(snapshot, "ha-async"))

    def test_topology_same_node_unbound_pvc_and_labels(self):
        snapshot = healthy("ha-async")
        snapshot["pods"]["items"][2]["spec"]["nodeName"] = "app-02"
        snapshot["pvcs"]["items"][1]["status"]["phase"] = "Pending"
        self.assertTrue({"pods.topology", "pods.pvc_bound"} <= failed(snapshot, "ha-async"))

    def test_single_primary_must_be_on_designated_node(self):
        snapshot = healthy("single")
        del snapshot["nodes"]["items"][0]["metadata"]["labels"]["database-single"]
        self.assertEqual({"pods.single_designated_node"}, failed(snapshot, "single"))

    def test_git_target_not_applied_fails_spec_profile(self):
        # expect-from=git: Git says ha-sync but live spec is still ha-async.
        snapshot = healthy("ha-async")
        self.assertIn("cluster.spec_profile", failed(snapshot, "ha-sync"))


class PostgresGateTest(unittest.TestCase):
    def test_replica_set_must_equal_pg_stat_replication(self):
        snapshot = healthy("ha-async")
        snapshot["pg"]["replication"].pop()
        self.assertEqual({"pg.replication_set"}, failed(snapshot, "ha-async"))
        snapshot = healthy("ha-sync")
        snapshot["pg"]["replication"].append(
            {"application_name": "pg_basebackup", "state": "streaming", "sync_state": "async"})
        self.assertIn("pg.replication_set", failed(snapshot, "ha-sync"))

    def test_replication_must_be_streaming(self):
        snapshot = healthy("ha-async")
        snapshot["pg"]["replication"][0]["state"] = "catchup"
        self.assertEqual({"pg.replication_set"}, failed(snapshot, "ha-async"))

    def test_must_be_connected_to_the_primary(self):
        snapshot = healthy("ha-async")
        snapshot["pg"]["in_recovery"] = True
        self.assertEqual({"pg.connected_to_primary"}, failed(snapshot, "ha-async"))
        snapshot = healthy("ha-async")
        snapshot["pg"]["server_addr"] = IPS["saddallar-db-2"]
        self.assertEqual({"pg.connected_to_primary"}, failed(snapshot, "ha-async"))

    def test_async_profiles_reject_sync_configuration(self):
        snapshot = healthy("ha-async")
        snapshot["pg"]["synchronous_standby_names"] = SSN
        snapshot["pg"]["replication"][0]["sync_state"] = "quorum"
        self.assertEqual({"pg.synchronous_standby_names", "pg.sync_state"}, failed(snapshot, "ha-async"))
        snapshot = healthy("single")
        snapshot["pg"]["synchronous_standby_names"] = 'ANY 1 ("saddallar-db-placeholder")'
        self.assertEqual({"pg.synchronous_standby_names"}, failed(snapshot, "single"))

    def test_ha_sync_list_must_contain_every_replica_and_use_any_1(self):
        snapshot = healthy("ha-sync")
        snapshot["pg"]["synchronous_standby_names"] = 'ANY 1 ("saddallar-db-2","saddallar-db-1")'
        self.assertIn("pg.synchronous_standby_names", failed(snapshot, "ha-sync"))
        snapshot = healthy("ha-sync")
        snapshot["pg"]["synchronous_standby_names"] = SSN.replace("ANY", "FIRST")
        self.assertIn("pg.synchronous_standby_names", failed(snapshot, "ha-sync"))

    def test_ha_sync_requires_quorum_state(self):
        snapshot = healthy("ha-sync")
        snapshot["pg"]["replication"][1]["sync_state"] = "potential"
        self.assertEqual({"pg.sync_state"}, failed(snapshot, "ha-sync"))

    def test_metadata_must_match_runtime_value(self):
        snapshot = healthy("ha-sync")
        snapshot["pg"]["sync_metadata"] = json.dumps({"method": "ANY", "number": 1, "standbyNames": REPLICAS})
        self.assertEqual({"pg.sync_metadata"}, failed(snapshot, "ha-sync"))

    def test_collector_failure_fails(self):
        snapshot = healthy("ha-async")
        snapshot["pg"] = {"collect_error": "collector Job failed"}
        self.assertEqual({"pg.collect"}, failed(snapshot, "ha-async"))

    def test_pending_restart_list_gates_only_listed_parameters(self):
        snapshot = healthy("ha-async")
        snapshot["pg"]["pending_restart"] = ["shared_buffers"]
        checks = evaluate(snapshot, "ha-async")
        self.assertEqual(set(), {c.name for c in checks if c.status == "FAIL"})
        self.assertIn("pg.pending_restart_other", {c.name for c in checks if c.status == "WARN"})
        snapshot["pg"]["pending_restart"] = ["max_wal_senders"]
        self.assertEqual({"pg.pending_restart"}, failed(snapshot, "ha-async"))


class SyncDemotionTest(unittest.TestCase):
    def test_only_ha_sync_to_ha_async_is_a_demotion(self):
        for live, desired, expected in (
            ("ha-sync", "ha-async", True),
            ("ha-async", "ha-async", False),
            ("ha-async", "ha-sync", False),
            ("ha-sync", "ha-sync", False),
            ("single", "ha-async", False),
            ("ha-async", "single", False),
        ):
            self.assertIs(expected, is_sync_demotion(cluster_spec(live), cluster_spec(desired)), (live, desired))

    def test_unknown_live_spec_is_not_a_demotion(self):
        live = cluster_spec("ha-sync")
        live["postgresql"]["synchronous"]["number"] = 2
        self.assertFalse(is_sync_demotion(live, cluster_spec("ha-async")))
        live = cluster_spec("ha-sync")
        live["affinity"]["podAntiAffinityType"] = "preferred"
        self.assertFalse(is_sync_demotion(live, cluster_spec("ha-async")))


class ReplicationModeReportTest(unittest.TestCase):
    def report(self, snapshot, profile):
        return build_report(evaluate(snapshot, profile), profile, "git", snapshot)

    def test_node_down_after_demotion_fails_overall_but_sync_release_passes(self):
        snapshot = node_down(sync_released=True)
        self.assertEqual(
            {"cluster.ready_condition", "cluster.ready_instances", "pods.topology", "pg.replication_set"},
            failed(snapshot, "ha-async"),
        )
        report = self.report(snapshot, "ha-async")
        self.assertEqual("FAIL", report["result"])
        self.assertEqual("PASS", report["replication_mode"]["result"])
        self.assertEqual("async", report["replication_mode"]["expected"])
        self.assertEqual({"pg.synchronous_standby_names": "PASS", "pg.sync_state": "PASS"},
                         report["replication_mode"]["gates"])
        self.assertEqual("default", report["replication_mode"]["synchronous_standby_names_source"])
        table = render_table(report)
        self.assertIn("REPLICATION-MODE: PASS(async)", table)
        self.assertTrue(table.endswith("SUMMARY: FAIL(cluster.ready_condition,cluster.ready_instances,"
                                       "pods.topology,pg.replication_set)"))

    def test_node_down_with_sync_still_active_reports_replication_mode_fail(self):
        snapshot = node_down(sync_released=False)
        report = self.report(snapshot, "ha-async")
        self.assertEqual("FAIL", report["replication_mode"]["result"])
        self.assertIn("pg.synchronous_standby_names", report["replication_mode"]["detail"])
        self.assertIn("pg.sync_state", report["replication_mode"]["detail"])
        self.assertIn("REPLICATION-MODE: FAIL(async: not applied at runtime", render_table(report))

    def test_async_source_is_report_only(self):
        snapshot = healthy("ha-async")
        snapshot["pg"]["settings"][0]["source"] = "configuration file"
        self.assertEqual(set(), failed(snapshot, "ha-async"))
        self.assertEqual("PASS", self.report(snapshot, "ha-async")["replication_mode"]["result"])

    def test_sync_profile_groups_all_sync_gates(self):
        report = self.report(IncidentReproductionTest().incident(), "ha-sync")
        self.assertEqual("FAIL", report["replication_mode"]["result"])
        self.assertEqual(
            {"pg.synchronous_standby_names", "pg.synchronous_standby_names_source", "pg.sync_state",
             "pg.sync_metadata", "failover_quorum.status"},
            set(report["replication_mode"]["gates"]))
        self.assertEqual("PASS", self.report(healthy("ha-sync"), "ha-sync")["replication_mode"]["result"])

    def test_no_runtime_data_is_not_a_pass(self):
        snapshot = healthy("ha-async")
        snapshot["pg"] = {"collect_error": "collector Job failed"}
        self.assertEqual("FAIL", self.report(snapshot, "ha-async")["replication_mode"]["result"])


class ExpectFromTest(unittest.TestCase):
    def test_live_uses_live_topology_even_when_git_targets_ha_sync(self):
        # Migrate preflight: Git already says ha-sync, live is still ha-async.
        snapshot = healthy("ha-async")
        profile, source = resolve_expected_profile("live", snapshot)
        self.assertEqual(("ha-async", "live"), (profile, source))
        self.assertEqual(set(), failed(snapshot, profile))

    def test_live_unknown_spec_fails_closed(self):
        snapshot = healthy("ha-async")
        snapshot["cluster"]["spec"]["instances"] = 2
        with self.assertRaises(ProfileError):
            resolve_expected_profile("live", snapshot)

    def test_git_requires_rendered_target(self):
        with self.assertRaises(ProfileError):
            resolve_expected_profile("git", healthy("ha-sync"))

    def test_cli_exit_code_and_unknown_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            snap = Path(tmp, "snap.json")
            report = Path(tmp, "report.json")
            for snapshot, expected_rc in ((healthy("ha-async"), 0), (IncidentReproductionTest().incident(), 1)):
                snap.write_text(json.dumps(snapshot))
                rc = subprocess.run(
                    [sys.executable, str(SCRIPT_DIR / "cnpg_runtime_verify.py"), "--snapshot", str(snap),
                     "--expect-from", "live", "--report", str(report)],
                    capture_output=True, text=True).returncode
                self.assertEqual(expected_rc, rc)
            unknown = copy.deepcopy(healthy("ha-async"))
            unknown["cluster"]["spec"]["instances"] = 2
            snap.write_text(json.dumps(unknown))
            result = subprocess.run(
                [sys.executable, str(SCRIPT_DIR / "cnpg_runtime_verify.py"), "--snapshot", str(snap),
                 "--expect-from", "live", "--report", str(report)],
                capture_output=True, text=True)
            self.assertEqual(1, result.returncode)
            self.assertIn("SUMMARY: FAIL(profile.resolve)", result.stdout)
            self.assertEqual("FAIL", json.loads(report.read_text())["result"])


if __name__ == "__main__":
    unittest.main()
