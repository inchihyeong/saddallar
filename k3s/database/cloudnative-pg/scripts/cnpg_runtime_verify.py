#!/usr/bin/env python3
"""Read-only CNPG runtime verdict.

Input is a snapshot collected by verify-cnpg-runtime.sh: Kubernetes objects
(Cluster, instance Pods, PVCs, Nodes, FailoverQuorum) plus the PostgreSQL
runtime facts the collector Job read from the primary as saddallar_monitor.
This module only judges; it never talks to Kubernetes or PostgreSQL.

Every check except the pending_restart advisory is a hard gate. There is no
option that turns a hard failure into a warning.
"""

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from cnpg_profiles import (
    PROFILE_RUNTIME,
    RESUME_HINT,
    ProfileError,
    classify_profile,
    is_hibernated,
    load_rendered_cluster_spec,
)

CLUSTER_NAME = "saddallar-db"

# pending_restart on these parameters changes replication semantics, so it
# fails verification. pending_restart on anything else is reported only.
FAIL_ON_PENDING_RESTART = frozenset(
    {
        "synchronous_standby_names",
        "wal_level",
        "max_wal_senders",
        "max_replication_slots",
        "hot_standby",
    }
)


# Gates that say whether the runtime replication mode (sync vs async) matches
# the expected profile. Reported together so an operator can see at a glance
# whether a sync demotion took effect, even when topology gates fail (e.g. a
# DB node is down). This grouping is for reporting only; every gate still
# counts toward the overall verdict.
REPLICATION_MODE_GATES = (
    "pg.synchronous_standby_names",
    "pg.synchronous_standby_names_source",
    "pg.sync_state",
    "pg.sync_metadata",
    "failover_quorum.status",
)


@dataclass(frozen=True)
class SyncConfig:
    method: str
    number: int
    names: frozenset

    def describe(self):
        return f"{self.method} {self.number} ({','.join(sorted(self.names))})"


@dataclass
class Check:
    name: str
    status: str  # PASS, FAIL or WARN (WARN only for the pending_restart advisory)
    detail: str


class SyncParseError(ValueError):
    pass


def _split_standby_names(body):
    names, current, in_quotes, quoted, index = [], [], False, False, 0
    while index < len(body):
        char = body[index]
        if in_quotes:
            if char == '"':
                if index + 1 < len(body) and body[index + 1] == '"':
                    current.append('"')
                    index += 1
                else:
                    in_quotes = False
            else:
                current.append(char)
        elif char == '"':
            in_quotes, quoted = True, True
        elif char == ",":
            names.append(("".join(current), quoted))
            current, quoted = [], False
        else:
            current.append(char)
        index += 1
    if in_quotes:
        raise SyncParseError("unterminated quoted standby name")
    names.append(("".join(current), quoted))
    result = set()
    for raw, was_quoted in names:
        name = raw if was_quoted else raw.strip()
        if not name.strip():
            raise SyncParseError("empty standby name")
        # PostgreSQL compares standby names case-insensitively, quoted or not.
        result.add(name.strip().lower())
    return frozenset(result)


def parse_sync_standby_names(value):
    """Canonical form of synchronous_standby_names, or None when empty."""
    if value is None:
        raise SyncParseError("synchronous_standby_names is missing")
    text = value.strip()
    if not text:
        return None
    match = re.fullmatch(r"(?i)(ANY|FIRST)\s+(\d+)\s*\((.*)\)", text, re.S)
    if match:
        method, number, body = match.group(1).upper(), int(match.group(2)), match.group(3)
    else:
        match = re.fullmatch(r"(\d+)\s*\((.*)\)", text, re.S)
        if match:
            method, number, body = "FIRST", int(match.group(1)), match.group(2)
        else:
            method, number, body = "FIRST", 1, text
    return SyncConfig(method, number, _split_standby_names(body))


def parse_sync_metadata(value):
    """Canonical form of cnpg.synchronous_standby_names_metadata JSON."""
    data = json.loads(value)
    names = data.get("standbyNames") or []
    return SyncConfig(
        str(data.get("method", "")).upper(),
        int(data.get("number", 0)),
        frozenset(str(name).lower() for name in names),
    )


def _is_ready(obj):
    return any(
        condition.get("type") == "Ready" and condition.get("status") == "True"
        for condition in obj.get("status", {}).get("conditions", []) or []
    )


def _instance_pods(pods_document):
    pods = []
    for pod in (pods_document or {}).get("items", []) or []:
        labels = pod.get("metadata", {}).get("labels", {}) or {}
        if labels.get("cnpg.io/cluster") == CLUSTER_NAME and labels.get("cnpg.io/podRole") == "instance":
            pods.append(pod)
    return pods


def _pod_name(pod):
    return pod.get("metadata", {}).get("name", "")


def _pod_role(pod):
    return (pod.get("metadata", {}).get("labels", {}) or {}).get("cnpg.io/instanceRole", "")


def resolve_expected_profile(expect_from, snapshot, rendered_path=None):
    """Return (profile, source description). Raises ProfileError when unknown."""
    if expect_from == "git":
        if not rendered_path:
            raise ProfileError("--expect-from=git requires the rendered Git target")
        return classify_profile(load_rendered_cluster_spec(rendered_path)), "git"
    if expect_from == "live":
        return classify_profile((snapshot.get("cluster") or {}).get("spec")), "live"
    raise ProfileError(f"unsupported expect-from: {expect_from}")


def evaluate(snapshot, expected_profile):
    checks = []

    def add(name, ok, detail):
        checks.append(Check(name, "PASS" if ok else "FAIL", detail))

    expectation = PROFILE_RUNTIME[expected_profile]
    cluster = snapshot.get("cluster") or {}
    spec = cluster.get("spec") or {}
    status = cluster.get("status") or {}

    # (1) Kubernetes / Cluster gates
    add("cluster.not_hibernated", not is_hibernated(cluster),
        "not hibernated" if not is_hibernated(cluster) else f"Cluster is hibernated; {RESUME_HINT}")
    try:
        live_profile = classify_profile(spec)
        add("cluster.spec_profile", live_profile == expected_profile,
            f"live spec={live_profile}, expected={expected_profile}")
    except ProfileError as exc:
        add("cluster.spec_profile", False, f"live spec unknown: {exc}")

    add("cluster.ready_condition", _is_ready(cluster),
        "status.conditions[type=Ready].status must be True")

    ready_instances = status.get("readyInstances")
    add("cluster.ready_instances",
        ready_instances == spec.get("instances") == expectation.instances,
        f"readyInstances={ready_instances}, spec.instances={spec.get('instances')}, "
        f"expected={expectation.instances}")

    pods = _instance_pods(snapshot.get("pods"))
    primaries = [pod for pod in pods if _pod_role(pod) == "primary"]
    replicas = [pod for pod in pods if _pod_role(pod) == "replica"]
    replica_names = {_pod_name(pod) for pod in replicas}
    primary_pod = primaries[0] if len(primaries) == 1 else None
    primary_name = _pod_name(primary_pod) if primary_pod else None

    current, target = status.get("currentPrimary"), status.get("targetPrimary")
    add("cluster.primary_consistent",
        primary_name is not None and current == target == primary_name,
        f"currentPrimary={current}, targetPrimary={target}, primary pod={primary_name}")

    nodes_used = [pod.get("spec", {}).get("nodeName") for pod in pods]
    all_running_ready = all(
        pod.get("status", {}).get("phase") == "Running" and _is_ready(pod) and pod.get("spec", {}).get("nodeName")
        for pod in pods
    )
    add("pods.topology",
        len(pods) == expectation.instances
        and len(primaries) == 1
        and len(replicas) == expectation.instances - 1
        and all_running_ready
        and len(set(nodes_used)) == len(pods),
        f"pods={len(pods)}, primary={len(primaries)}, replica={len(replicas)}, "
        f"distinct nodes={len(set(filter(None, nodes_used)))}, all Running/Ready={all_running_ready}")

    pvc_phase = {
        item.get("metadata", {}).get("name"): item.get("status", {}).get("phase")
        for item in (snapshot.get("pvcs") or {}).get("items", []) or []
    }
    unbound = []
    for pod in pods:
        claims = [
            volume["persistentVolumeClaim"]["claimName"]
            for volume in pod.get("spec", {}).get("volumes", []) or []
            if (volume.get("persistentVolumeClaim") or {}).get("claimName")
        ]
        if not claims:
            unbound.append(f"{_pod_name(pod)}:<no PVC>")
        unbound.extend(f"{_pod_name(pod)}:{claim}" for claim in claims if pvc_phase.get(claim) != "Bound")
    add("pods.pvc_bound", bool(pods) and not unbound,
        "all active instance PVCs Bound" if not unbound else f"not Bound: {', '.join(unbound)}")

    node_labels = {
        item.get("metadata", {}).get("name"): item.get("metadata", {}).get("labels", {}) or {}
        for item in (snapshot.get("nodes") or {}).get("items", []) or []
    }
    bad_nodes = [node for node in nodes_used if node_labels.get(node, {}).get("database") != "postgres"]
    add("pods.node_database_label", bool(pods) and not bad_nodes,
        "all instance nodes have database=postgres" if not bad_nodes else f"missing label: {bad_nodes}")
    if expectation.single_node_label:
        primary_node = primary_pod.get("spec", {}).get("nodeName") if primary_pod else None
        add("pods.single_designated_node",
            primary_node is not None and node_labels.get(primary_node, {}).get("database-single") == "primary",
            f"primary node={primary_node} must have database-single=primary")

    # (2) PostgreSQL gates, from the collector Job connected to the -rw Service
    pg = snapshot.get("pg") or {}
    if pg.get("collect_error") or "in_recovery" not in pg:
        add("pg.collect", False, f"runtime collection failed: {pg.get('collect_error', 'no data')}")
    else:
        add("pg.collect", True, "collector Job returned PostgreSQL runtime facts")
        primary_ip = primary_pod.get("status", {}).get("podIP") if primary_pod else None
        add("pg.connected_to_primary",
            pg.get("in_recovery") is False and primary_ip is not None and pg.get("server_addr") == primary_ip,
            f"pg_is_in_recovery={pg.get('in_recovery')}, server_addr={pg.get('server_addr')}, primary podIP={primary_ip}")

        replication = pg.get("replication") or []
        streamed = {str(row.get("application_name", "")).lower(): row for row in replication}
        expected_replicas = {name.lower() for name in replica_names}
        not_streaming = [name for name, row in streamed.items() if row.get("state") != "streaming"]
        add("pg.replication_set",
            set(streamed) == expected_replicas and not not_streaming,
            f"pg_stat_replication={sorted(streamed)}, replica pods={sorted(expected_replicas)}, "
            f"not streaming={not_streaming}")

        ssn_raw = pg.get("synchronous_standby_names")
        try:
            ssn = parse_sync_standby_names(ssn_raw)
            ssn_error = None
        except SyncParseError as exc:
            ssn, ssn_error = None, str(exc)
        settings = {row.get("name"): row for row in pg.get("settings") or []}
        sync_states = {name: row.get("sync_state") for name, row in streamed.items()}

        if expectation.synchronous:
            add("pg.synchronous_standby_names",
                ssn_error is None
                and ssn is not None
                and ssn.method == expectation.sync_method
                and ssn.number == expectation.sync_number
                and expected_replicas <= ssn.names,
                f"runtime={ssn_raw!r}, expected {expectation.sync_method} {expectation.sync_number} "
                f"(...) containing {sorted(expected_replicas)}" + (f", parse error: {ssn_error}" if ssn_error else ""))
            source = (settings.get("synchronous_standby_names") or {}).get("source")
            add("pg.synchronous_standby_names_source", source not in (None, "default"),
                f"pg_settings.source={source!r} (default means the CNPG file value is not loaded)")
            add("pg.sync_state",
                bool(sync_states) and all(state == "quorum" for state in sync_states.values()),
                f"sync_state={sync_states}, expected quorum for every replica")
            metadata_raw = pg.get("sync_metadata")
            if metadata_raw is None:
                add("pg.sync_metadata", False,
                    "SHOW cnpg.synchronous_standby_names_metadata failed (unrecognized parameter, SQLSTATE 42704)")
            else:
                try:
                    metadata = parse_sync_metadata(metadata_raw)
                    add("pg.sync_metadata", ssn is not None and metadata == ssn,
                        f"metadata={metadata.describe()}, runtime={ssn.describe() if ssn else None}")
                except (ValueError, TypeError) as exc:
                    add("pg.sync_metadata", False, f"metadata is not valid JSON: {exc}")
        else:
            add("pg.synchronous_standby_names", ssn_error is None and ssn is None,
                f"runtime={ssn_raw!r}, expected empty")
            add("pg.sync_state",
                all(state == "async" for state in sync_states.values()),
                f"sync_state={sync_states}, expected async for every replica")

        pending = sorted(set(pg.get("pending_restart") or []))
        blocking = [name for name in pending if name in FAIL_ON_PENDING_RESTART]
        add("pg.pending_restart", not blocking,
            f"pending_restart on replication parameters: {blocking}" if blocking else "no blocking pending_restart")
        advisory = [name for name in pending if name not in FAIL_ON_PENDING_RESTART]
        if advisory:
            checks.append(Check("pg.pending_restart_other", "WARN", f"pending_restart (not gating): {advisory}"))

    # (3) FailoverQuorum gate
    if expectation.failover_quorum:
        quorum = snapshot.get("failover_quorum")
        quorum_status = (quorum or {}).get("status") or {}
        add("failover_quorum.status",
            bool(quorum_status)
            and quorum_status.get("primary") == primary_name
            and {str(n).lower() for n in quorum_status.get("standbyNames") or []}
            == {name.lower() for name in replica_names}
            and quorum_status.get("standbyNumber") == expectation.sync_number
            and str(quorum_status.get("method", "")).upper() == expectation.sync_method,
            f"status={quorum_status or 'empty'}, primary={primary_name}, replicas={sorted(replica_names)}")

    return checks


def replication_mode_summary(checks, expected_profile, snapshot):
    if expected_profile not in PROFILE_RUNTIME:
        return {"expected": None, "result": "FAIL", "gates": {}, "detail": "expected profile unknown"}
    expected = "sync" if PROFILE_RUNTIME[expected_profile].synchronous else "async"
    gates = {check.name: check.status for check in checks if check.name in REPLICATION_MODE_GATES}
    pg = snapshot.get("pg") or {}
    source = next(
        (row.get("source") for row in pg.get("settings") or [] if row.get("name") == "synchronous_standby_names"),
        None,
    )
    if not gates:
        result, detail = "FAIL", "no PostgreSQL runtime data"
    elif all(status == "PASS" for status in gates.values()):
        result, detail = "PASS", f"runtime replication mode is {expected}"
    else:
        result = "FAIL"
        detail = "not applied at runtime: " + ",".join(name for name, status in gates.items() if status != "PASS")
    return {
        "expected": expected,
        "result": result,
        "gates": gates,
        # Report-only for async profiles; a hard gate only for ha-sync.
        "synchronous_standby_names_source": source,
        "detail": detail,
    }


def build_report(checks, expected_profile, expect_from, snapshot):
    failed = [check.name for check in checks if check.status == "FAIL"]
    pg = snapshot.get("pg") or {}
    return {
        "replication_mode": replication_mode_summary(checks, expected_profile, snapshot),
        "expect_from": expect_from,
        "expected_profile": expected_profile,
        # phase is informational only; it is never a gate.
        "cluster_phase": ((snapshot.get("cluster") or {}).get("status") or {}).get("phase"),
        "pg_conf_load_time": pg.get("conf_load_time"),
        # Facts for ops preflights (e.g. switchover target sync_state); no secrets.
        "current_primary": ((snapshot.get("cluster") or {}).get("status") or {}).get("currentPrimary"),
        "replication": pg.get("replication"),
        "result": "FAIL" if failed else "PASS",
        "failed": failed,
        "checks": [check.__dict__ for check in checks],
    }


def render_table(report):
    lines = [
        f"CNPG runtime verification: expect-from={report['expect_from']}, "
        f"profile={report['expected_profile']}, phase(info)={report['cluster_phase']!r}",
        f"{'CHECK':<38} {'RESULT':<6} DETAIL",
    ]
    for check in report["checks"]:
        lines.append(f"{check['name']:<38} {check['status']:<6} {check['detail']}")
    mode = report["replication_mode"]
    if mode["result"] == "PASS":
        lines.append(f"REPLICATION-MODE: PASS({mode['expected']})")
    else:
        lines.append(f"REPLICATION-MODE: FAIL({mode['expected'] or 'unknown'}: {mode['detail']})")
    if report["failed"]:
        lines.append(f"SUMMARY: FAIL({','.join(report['failed'])})")
    else:
        lines.append("SUMMARY: PASS")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--expect-from", required=True, choices=("git", "live"))
    parser.add_argument("--rendered")
    parser.add_argument("--report", required=True)
    args = parser.parse_args(argv)

    snapshot = json.loads(Path(args.snapshot).read_text(encoding="utf-8"))
    try:
        profile, _ = resolve_expected_profile(args.expect_from, snapshot, args.rendered)
        checks = evaluate(snapshot, profile)
    except ProfileError as exc:
        profile = "unknown"
        checks = [Check("profile.resolve", "FAIL", f"expected profile unknown: {exc}")]
    report = build_report(checks, profile, args.expect_from, snapshot)
    Path(args.report).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(render_table(report))
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
