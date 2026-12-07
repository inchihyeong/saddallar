#!/usr/bin/env python3
import unittest

from cnpg_preflight import (
    validate_ha_node_inventory,
    validate_primary_ready,
    validate_single_node_inventory,
    validate_single_primary,
)


def node(name, *, ready=True, unschedulable=False, database="postgres", single=False, hostname=None):
    labels = {"database": database, "kubernetes.io/hostname": hostname or name}
    if single:
        labels["database-single"] = "primary"
    return {
        "metadata": {"name": name, "labels": labels},
        "spec": {"unschedulable": unschedulable},
        "status": {
            "conditions": [{"type": "Ready", "status": "True" if ready else "False"}]
        },
    }


def primary_pod(name="saddallar-db-2", node_name="app-01", ready=True):
    return {
        "metadata": {
            "name": name,
            "labels": {"cnpg.io/podRole": "instance", "cnpg.io/instanceRole": "primary"},
        },
        "spec": {"nodeName": node_name},
        "status": {
            "conditions": [{"type": "Ready", "status": "True" if ready else "False"}]
        },
    }


class CnpgPreflightTest(unittest.TestCase):
    def test_single_requires_exactly_one_designated_node(self):
        with self.assertRaisesRegex(ValueError, "Label the chosen always-on DB node"):
            validate_single_node_inventory({"items": []})
        with self.assertRaisesRegex(ValueError, "exactly one"):
            validate_single_node_inventory({"items": [node("app-01", single=True), node("app-02", single=True)]})

    def test_single_node_must_be_db_ready_and_schedulable(self):
        with self.assertRaisesRegex(ValueError, "database=postgres"):
            validate_single_node_inventory({"items": [node("app-01", database="other", single=True)]})
        with self.assertRaisesRegex(ValueError, "not Ready"):
            validate_single_node_inventory({"items": [node("app-01", ready=False, single=True)]})
        with self.assertRaisesRegex(ValueError, "unschedulable"):
            validate_single_node_inventory({"items": [node("app-01", unschedulable=True, single=True)]})
        self.assertEqual(
            "app-01",
            validate_single_node_inventory({"items": [node("app-01", single=True)]}),
        )

    def test_ha_requires_three_ready_schedulable_distinct_hostnames(self):
        validate_ha_node_inventory({"items": [node("app-01"), node("app-02"), node("app-03")]})
        with self.assertRaisesRegex(ValueError, "Ready=True, schedulable"):
            validate_ha_node_inventory({"items": [node("app-01"), node("app-02", ready=False), node("app-03")]})
        with self.assertRaisesRegex(ValueError, "Ready=True, schedulable"):
            validate_ha_node_inventory({"items": [node("app-01"), node("app-02", unschedulable=True), node("app-03")]})
        with self.assertRaisesRegex(ValueError, "distinct kubernetes.io/hostname"):
            validate_ha_node_inventory({"items": [node("app-01", hostname="same"), node("app-02", hostname="same"), node("app-03", hostname="same")]})

    def test_single_transition_requires_primary_on_designated_node(self):
        pod_doc = {"items": [primary_pod()]}
        self.assertEqual(("saddallar-db-2", "app-01"), validate_single_primary(pod_doc, "app-01"))
        with self.assertRaisesRegex(ValueError, "designated single node=app-01.*current primary pod=saddallar-db-2.*current primary node=app-02.*controlled CNPG switchover"):
            validate_single_primary({"items": [primary_pod(node_name="app-02")]}, "app-01")

    def test_emergency_demotion_requires_one_running_ready_primary(self):
        running = primary_pod()
        running["status"]["phase"] = "Running"
        self.assertEqual(("saddallar-db-2", "app-01"), validate_primary_ready({"items": [running]}))
        not_ready = primary_pod(ready=False)
        not_ready["status"]["phase"] = "Running"
        with self.assertRaisesRegex(ValueError, "not Running/Ready"):
            validate_primary_ready({"items": [not_ready]})
        pending = primary_pod()
        pending["status"]["phase"] = "Pending"
        with self.assertRaisesRegex(ValueError, "not Running/Ready"):
            validate_primary_ready({"items": [pending]})
        with self.assertRaisesRegex(ValueError, "found 0"):
            validate_primary_ready({"items": []})
        with self.assertRaisesRegex(ValueError, "found 2"):
            validate_primary_ready({"items": [running, running]})


if __name__ == "__main__":
    unittest.main()
