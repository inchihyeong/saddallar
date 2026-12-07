#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
KAFKA_DIR="${1:-$(cd -- "$SCRIPT_DIR/../workload" && pwd)}"

if ! command -v kubectl >/dev/null 2>&1; then
  echo "kubectl is required for offline kustomize rendering." >&2
  exit 1
fi
if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 is required for rendered manifest assertions." >&2
  exit 1
fi

RENDERED="$(mktemp)"
cleanup() {
  rm -f -- "$RENDERED"
}
trap cleanup EXIT INT TERM

kubectl kustomize "$KAFKA_DIR" >"$RENDERED"
RENDERED_FILE="$RENDERED" python3 - <<'PY'
import base64
import os
import re
import sys

try:
    import yaml
except ImportError:
    print("PyYAML is required for rendered manifest assertions.", file=sys.stderr)
    raise SystemExit(1)

rendered_path = os.environ["RENDERED_FILE"]
with open(rendered_path, "r", encoding="utf-8") as rendered_stream:
    rendered_text = rendered_stream.read()

if "emptyDir:" in rendered_text:
    raise AssertionError("Kafka data must not use emptyDir")
if "docker" in rendered_text.lower():
    raise AssertionError("Docker-specific configuration is not allowed")
for forbidden in ("CHANGE_ME", "TODO", "localhost", "127.0.0.1"):
    if forbidden in rendered_text:
        raise AssertionError(f"forbidden placeholder or local endpoint: {forbidden}")

documents = [doc for doc in yaml.safe_load_all(rendered_text) if doc]
resources = {(doc.get("kind"), doc.get("metadata", {}).get("name")): doc for doc in documents}

allowed_kinds = {"Service", "StatefulSet"}
unexpected_kinds = {doc.get("kind") for doc in documents} - allowed_kinds
assert not unexpected_kinds, f"workload render contains unexpected kinds: {unexpected_kinds}"

namespaced_kinds = {"Service", "StatefulSet"}
for doc in documents:
    if doc.get("kind") in namespaced_kinds:
        assert doc.get("metadata", {}).get("namespace") == "kafka", (
            f"{doc['kind']}/{doc['metadata']['name']} is not in namespace kafka"
        )

headless = resources.get(("Service", "kafka-headless"))
assert headless is not None, "kafka-headless is missing"
assert headless["spec"].get("clusterIP") == "None"
assert headless["spec"].get("selector") == {"app": "kafka"}
headless_ports = {(port["name"], port["port"], port["targetPort"]) for port in headless["spec"]["ports"]}
assert headless_ports == {
    ("internal", 9092, "internal"),
    ("controller", 9093, "controller"),
}

external_services = {
    "kafka-1-external": ("1", 31092),
    "kafka-2-external": ("2", 31093),
    "kafka-3-external": ("3", 31094),
}
for service_name, (node_id, node_port) in external_services.items():
    service = resources.get(("Service", service_name))
    assert service is not None, f"Service/{service_name} is missing"
    assert service["spec"].get("type") == "NodePort"
    assert service["spec"].get("selector") == {"app": "kafka", "kafka-node-id": node_id}
    ports = service["spec"].get("ports", [])
    assert len(ports) == 1
    port = ports[0]
    assert port == {
        "name": "external",
        "port": 9094,
        "targetPort": 9094,
        "nodePort": node_port,
    }

quorum = (
    "1@kafka-1-0.kafka-headless.kafka.svc.cluster.local:9093,"
    "2@kafka-2-0.kafka-headless.kafka.svc.cluster.local:9093,"
    "3@kafka-3-0.kafka-headless.kafka.svc.cluster.local:9093"
)
cluster_ids = set()
for node_id in ("1", "2", "3"):
    statefulset = resources.get(("StatefulSet", f"kafka-{node_id}"))
    assert statefulset is not None, f"StatefulSet/kafka-{node_id} is missing"
    spec = statefulset["spec"]
    assert spec.get("replicas") == 1
    assert spec.get("serviceName") == "kafka-headless"
    assert spec["selector"]["matchLabels"] == {"app": "kafka", "kafka-node-id": node_id}

    template = spec["template"]
    assert template["metadata"]["labels"] == {"app": "kafka", "kafka-node-id": node_id}
    pod_spec = template["spec"]
    assert pod_spec.get("nodeSelector") == {"kubernetes.io/hostname": "4dollar-cicd-01"}
    assert pod_spec.get("securityContext", {}).get("fsGroup") == 1000
    assert "volumes" not in pod_spec or all("emptyDir" not in volume for volume in pod_spec["volumes"])
    containers = pod_spec.get("containers", [])
    assert len(containers) == 1
    container = containers[0]
    assert container["name"] == "kafka"
    assert container["image"] == "apache/kafka:4.3.1"
    assert "command" not in container and "args" not in container
    assert {
        (port["name"], port["containerPort"])
        for port in container["ports"]
    } == {
        ("internal", 9092),
        ("controller", 9093),
        ("external", 9094),
    }

    env = {entry["name"]: entry["value"] for entry in container["env"]}
    expected_env = {
        "KAFKA_NODE_ID": node_id,
        "KAFKA_PROCESS_ROLES": "broker,controller",
        "KAFKA_CONTROLLER_QUORUM_VOTERS": quorum,
        "KAFKA_LISTENERS": "INTERNAL://:9092,CONTROLLER://:9093,EXTERNAL://:9094",
        "KAFKA_LISTENER_SECURITY_PROTOCOL_MAP": "INTERNAL:PLAINTEXT,CONTROLLER:PLAINTEXT,EXTERNAL:PLAINTEXT",
        "KAFKA_INTER_BROKER_LISTENER_NAME": "INTERNAL",
        "KAFKA_CONTROLLER_LISTENER_NAMES": "CONTROLLER",
        "KAFKA_LOG_DIRS": "/var/lib/kafka/data",
        "KAFKA_HEAP_OPTS": "-Xms512m -Xmx512m",
        "KAFKA_OFFSETS_TOPIC_REPLICATION_FACTOR": "3",
        "KAFKA_TRANSACTION_STATE_LOG_REPLICATION_FACTOR": "3",
        "KAFKA_TRANSACTION_STATE_LOG_MIN_ISR": "2",
        "KAFKA_DEFAULT_REPLICATION_FACTOR": "3",
        "KAFKA_MIN_INSYNC_REPLICAS": "2",
        "KAFKA_AUTO_CREATE_TOPICS_ENABLE": "true",
    }
    for key, value in expected_env.items():
        assert env.get(key) == value, f"{key} mismatch on kafka-{node_id}"

    advertised = env.get("KAFKA_ADVERTISED_LISTENERS", "")
    expected_advertised = (
        f"INTERNAL://kafka-{node_id}-0.kafka-headless.kafka.svc.cluster.local:9092,"
        f"EXTERNAL://100.76.119.79:{31091 + int(node_id)}"
    )
    assert advertised == expected_advertised
    cluster_ids.add(env.get("CLUSTER_ID"))

    cluster_id = env.get("CLUSTER_ID", "")
    assert re.fullmatch(r"[A-Za-z0-9_-]{22}", cluster_id), "invalid Kafka cluster id format"
    try:
        assert len(base64.urlsafe_b64decode(cluster_id + "==")) == 16
    except Exception as exc:
        raise AssertionError("Kafka cluster id is not a 16-byte base64url id") from exc

    mounts = pod_spec.get("containers", [])[0].get("volumeMounts", [])
    assert {mount["name"]: mount["mountPath"] for mount in mounts}.get("data") == "/var/lib/kafka/data"
    claims = spec.get("volumeClaimTemplates", [])
    assert len(claims) == 1
    claim_spec = claims[0]["spec"]
    assert claims[0]["metadata"]["name"] == "data"
    assert claim_spec.get("storageClassName") == "local-path"
    assert claim_spec["resources"]["requests"]["storage"] == "20Gi"
    assert claim_spec.get("accessModes") == ["ReadWriteOnce"]

    resources_cfg = container["resources"]
    assert resources_cfg["requests"] == {"cpu": "200m", "memory": "768Mi"}
    assert resources_cfg["limits"] == {"cpu": "1", "memory": "1536Mi"}

assert cluster_ids and len(cluster_ids) == 1, "all brokers must use one cluster id"
assert len([doc for doc in documents if doc.get("kind") == "Namespace"]) == 0
assert len([doc for doc in documents if doc.get("kind") == "Role"]) == 0
assert len([doc for doc in documents if doc.get("kind") == "RoleBinding"]) == 0
assert len([doc for doc in documents if doc.get("kind") == "StatefulSet"]) == 3
assert len([doc for doc in documents if doc.get("kind") == "Service"]) == 4
print("Kafka render verification passed: 3 KRaft brokers, listeners, NodePorts, PVCs, and policies are consistent.")
PY
