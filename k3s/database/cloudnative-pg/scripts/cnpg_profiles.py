#!/usr/bin/env python3
"""Single source of truth for CNPG Dev profiles.

classify_profile() is shared by deploy-cnpg.sh (rendered Git target) and
verify-cnpg-runtime.sh (Git target or live Cluster spec). PROFILE_RUNTIME is
the one place that states what each profile must look like at runtime.
"""

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

EXPECTED_SYNC = {
    "method": "any",
    "number": 1,
    "dataDurability": "required",
    "failoverQuorum": True,
}


class ProfileError(ValueError):
    pass


@dataclass(frozen=True)
class RuntimeExpectation:
    instances: int
    synchronous: bool
    # Only meaningful when synchronous is true.
    sync_method: str = ""
    sync_number: int = 0
    failover_quorum: bool = False
    single_node_label: bool = False


PROFILE_RUNTIME = {
    "single": RuntimeExpectation(instances=1, synchronous=False, single_node_label=True),
    "ha-async": RuntimeExpectation(instances=3, synchronous=False),
    "ha-sync": RuntimeExpectation(
        instances=3,
        synchronous=True,
        sync_method="ANY",
        sync_number=1,
        failover_quorum=True,
    ),
}


def _has_hostname_anti_affinity(affinity):
    return (
        affinity.get("enablePodAntiAffinity") is True
        and affinity.get("topologyKey") == "kubernetes.io/hostname"
        and affinity.get("podAntiAffinityType") == "required"
    )


def classify_profile(spec):
    """Return single, ha-async or ha-sync; raise ProfileError otherwise."""
    if not isinstance(spec, dict):
        raise ProfileError("Cluster spec is missing")
    instances = spec.get("instances")
    sync = (spec.get("postgresql") or {}).get("synchronous")
    affinity = spec.get("affinity") or {}
    selector = affinity.get("nodeSelector") or {}
    if selector.get("database") != "postgres":
        raise ProfileError("Every profile must retain database=postgres node selection")
    if instances == 1 and not sync:
        if selector.get("database-single") != "primary":
            raise ProfileError("single profile must select database-single=primary")
        return "single"
    if instances == 3 and not sync:
        if not _has_hostname_anti_affinity(affinity):
            raise ProfileError("HA profiles require hostname pod anti-affinity")
        return "ha-async"
    if instances == 3 and sync == EXPECTED_SYNC:
        if not _has_hostname_anti_affinity(affinity):
            raise ProfileError("HA profiles require hostname pod anti-affinity")
        return "ha-sync"
    raise ProfileError("Unsupported Dev CNPG profile (unknown)")


HIBERNATION_ANNOTATION = "cnpg.io/hibernation"
RESUME_HINT = "run the ops pipeline OPS_TASK=cnpg-resume first"


def is_hibernated(cluster):
    """True while declarative hibernation is requested or still in effect.

    The annotation lives outside Git (kubectl apply keeps it), so every DB
    mutation path checks it and fails closed with RESUME_HINT.
    """
    annotations = (cluster.get("metadata") or {}).get("annotations") or {}
    if annotations.get(HIBERNATION_ANNOTATION) == "on":
        return True
    return any(
        condition.get("type") == HIBERNATION_ANNOTATION and condition.get("status") == "True"
        for condition in (cluster.get("status") or {}).get("conditions", []) or []
    )


def is_sync_demotion(live_spec, desired_spec):
    """True only for the emergency ha-sync -> ha-async demotion.

    Same instance count, no new Pod to schedule: only the synchronous
    replication configuration is removed. This is the single place that
    decides whether the HA node-count preflight may be skipped.
    """
    try:
        live, desired = classify_profile(live_spec), classify_profile(desired_spec)
    except ProfileError:
        return False
    return (
        live == "ha-sync"
        and desired == "ha-async"
        and live_spec.get("instances") == desired_spec.get("instances")
    )


def load_rendered_cluster_spec(path):
    import yaml

    with open(path, encoding="utf-8") as stream:
        docs = [doc for doc in yaml.safe_load_all(stream) if doc]
    if len(docs) != 1 or docs[0].get("kind") != "Cluster":
        raise ProfileError("Expected exactly one rendered CNPG Cluster")
    return docs[0].get("spec", {})


def load_live_cluster_spec(path):
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    if document.get("kind") != "Cluster":
        raise ProfileError("Expected a live CNPG Cluster object")
    return document.get("spec", {})


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("source", choices=("rendered", "live", "demotion", "hibernated"))
    parser.add_argument("path")
    parser.add_argument("rendered_path", nargs="?")
    args = parser.parse_args(argv)
    if args.source == "hibernated":
        # hibernated LIVE_CLUSTER_JSON -> prints true or false
        document = json.loads(Path(args.path).read_text(encoding="utf-8"))
        print("true" if is_hibernated(document) else "false")
        return 0
    if args.source == "demotion":
        # demotion LIVE_CLUSTER_JSON RENDERED_YAML -> prints true or false
        if not args.rendered_path:
            parser.error("demotion requires the live Cluster JSON and the rendered target")
        try:
            live_spec = load_live_cluster_spec(args.path)
            desired_spec = load_rendered_cluster_spec(args.rendered_path)
        except ProfileError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print("true" if is_sync_demotion(live_spec, desired_spec) else "false")
        return 0
    try:
        if args.source == "rendered":
            spec = load_rendered_cluster_spec(args.path)
        else:
            spec = load_live_cluster_spec(args.path)
        profile = classify_profile(spec)
    except ProfileError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(profile)
    print(spec["instances"])
    print("true" if PROFILE_RUNTIME[profile].synchronous else "false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
