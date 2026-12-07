#!/usr/bin/env python3
"""Offline-testable node guards used by deploy-cnpg.sh."""

import argparse
import json
import sys
from pathlib import Path


def load_json(path):
    return json.loads(Path(path).read_text())


def is_ready(node):
    return any(
        condition.get("type") == "Ready" and condition.get("status") == "True"
        for condition in node.get("status", {}).get("conditions", [])
    )


def validate_single_node_inventory(document):
    items = document.get("items", [])
    designated = [
        node for node in items
        if node.get("metadata", {}).get("labels", {}).get("database-single") == "primary"
    ]
    if not designated:
        raise ValueError(
            "No Kubernetes node has database-single=primary. Label the chosen always-on DB node "
            "with database-single=primary before deploying single."
        )
    if len(designated) != 1:
        raise ValueError(
            "database-single=primary must be present on exactly one Kubernetes node; "
            f"found {len(designated)}. Remove the label from all but the designated node."
        )

    node = designated[0]
    metadata = node.get("metadata", {})
    node_name = metadata.get("name")
    labels = metadata.get("labels", {})
    if labels.get("database") != "postgres":
        raise ValueError(
            f"Designated single node {node_name!r} must also have database=postgres."
        )
    if not node_name:
        raise ValueError("Designated single node has no Kubernetes node name.")
    if not is_ready(node):
        raise ValueError(f"Designated single node {node_name} is not Ready=True.")
    if node.get("spec", {}).get("unschedulable") is True:
        raise ValueError(f"Designated single node {node_name} is unschedulable (cordoned).")
    return node_name


def validate_ha_node_inventory(document):
    database_nodes = [
        node for node in document.get("items", [])
        if node.get("metadata", {}).get("labels", {}).get("database") == "postgres"
    ]
    schedulable_ready_nodes = [
        node for node in database_nodes
        if is_ready(node) and node.get("spec", {}).get("unschedulable") is not True
    ]
    if len(schedulable_ready_nodes) < 3:
        raise ValueError(
            "HA deployment requires at least 3 Ready=True, schedulable nodes labeled "
            f"database=postgres; found {len(schedulable_ready_nodes)} eligible node(s)."
        )

    hostnames = {
        node.get("metadata", {}).get("labels", {}).get("kubernetes.io/hostname")
        for node in schedulable_ready_nodes
    }
    hostnames.discard(None)
    if len(hostnames) < 3:
        raise ValueError(
            "HA deployment requires at least 3 distinct kubernetes.io/hostname values "
            f"among Ready, schedulable database nodes; found {len(hostnames)}."
        )


def validate_single_primary(document, designated_node):
    primaries = [
        pod for pod in document.get("items", [])
        if pod.get("metadata", {}).get("labels", {}).get("cnpg.io/instanceRole") == "primary"
        and pod.get("metadata", {}).get("labels", {}).get("cnpg.io/podRole") == "instance"
    ]
    if len(primaries) != 1:
        raise ValueError(
            "Expected exactly one current CNPG primary instance Pod before scaling to single; "
            f"found {len(primaries)}."
        )

    primary = primaries[0]
    pod_name = primary.get("metadata", {}).get("name") or "<unknown>"
    primary_node = primary.get("spec", {}).get("nodeName")
    if not is_ready(primary) or not primary_node:
        raise ValueError(
            f"Current primary pod {pod_name} is not Ready or has no assigned node; "
            "single transition is refused."
        )
    if primary_node != designated_node:
        raise ValueError(
            "Refusing HA-to-single transition: "
            f"designated single node={designated_node}, current primary pod={pod_name}, "
            f"current primary node={primary_node}. Perform a controlled CNPG switchover "
            "to an instance on the designated node, then retry; this deploy does not "
            "change the primary automatically."
        )
    return pod_name, primary_node


def validate_primary_ready(document):
    """Exactly one CNPG primary instance Pod, Running and Ready."""
    primaries = [
        pod for pod in document.get("items", [])
        if pod.get("metadata", {}).get("labels", {}).get("cnpg.io/instanceRole") == "primary"
        and pod.get("metadata", {}).get("labels", {}).get("cnpg.io/podRole") == "instance"
    ]
    if len(primaries) != 1:
        raise ValueError(
            f"Expected exactly one current CNPG primary instance Pod; found {len(primaries)}."
        )
    primary = primaries[0]
    pod_name = primary.get("metadata", {}).get("name") or "<unknown>"
    node_name = primary.get("spec", {}).get("nodeName")
    if primary.get("status", {}).get("phase") != "Running" or not is_ready(primary) or not node_name:
        raise ValueError(
            f"Current primary pod {pod_name} is not Running/Ready; the emergency sync demotion "
            "only applies while the primary is healthy."
        )
    return pod_name, node_name


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("single-node", "ha-nodes", "single-primary", "primary-ready"))
    parser.add_argument("json_file")
    parser.add_argument("designated_node", nargs="?")
    args = parser.parse_args(argv)
    document = load_json(args.json_file)

    try:
        if args.mode == "single-node":
            print(validate_single_node_inventory(document))
        elif args.mode == "ha-nodes":
            validate_ha_node_inventory(document)
        elif args.mode == "primary-ready":
            pod_name, node_name = validate_primary_ready(document)
            print(pod_name)
            print(node_name)
        else:
            if not args.designated_node:
                raise ValueError("single-primary mode requires the designated node name.")
            pod_name, node_name = validate_single_primary(document, args.designated_node)
            print(pod_name)
            print(node_name)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
