#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="${CI_PROJECT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)}"
CNPG_DIR="${ROOT_DIR}/k3s/database/cloudnative-pg"
TMP_DIR="$(mktemp -d)"

cleanup() {
  rm -rf -- "${TMP_DIR}"
}
trap cleanup EXIT INT TERM

command -v kubectl >/dev/null || {
  echo "kubectl with Kustomize support is required." >&2
  exit 1
}
command -v python3 >/dev/null || {
  echo "python3 is required for semantic validation." >&2
  exit 1
}
bash -n "${CNPG_DIR}/scripts/deploy-cnpg.sh"
grep -Fq 'can_i get clusters.postgresql.cnpg.io' "${CNPG_DIR}/scripts/deploy-cnpg.sh" || {
  echo "CNPG update-only deploy must preflight Cluster get permission." >&2
  exit 1
}
grep -Fq 'can_i patch clusters.postgresql.cnpg.io' "${CNPG_DIR}/scripts/deploy-cnpg.sh" || {
  echo "CNPG update-only deploy must preflight Cluster patch permission." >&2
  exit 1
}
if grep -Fq 'can_i create clusters.postgresql.cnpg.io' "${CNPG_DIR}/scripts/deploy-cnpg.sh"; then
  echo "CNPG update-only deploy must not require Cluster create permission." >&2
  exit 1
fi
PYTHONDONTWRITEBYTECODE=1 python3 "${CNPG_DIR}/scripts/test_cnpg_preflight.py"
for script in verify-cnpg-runtime.sh db-change-guard.sh test-cnpg-deploy-verify.sh test-db-change-guard.sh \
    cnpg-runtime-wait.sh ops-common.sh ops-cnpg-switchover.sh ops-cnpg-hibernation.sh install-kubectl-cnpg.sh test-cnpg-ops.sh; do
  bash -n "${CNPG_DIR}/scripts/${script}"
done
# Runtime verifier: verdict unit tests, static read-only contract, and fake
# kubectl behaviour tests of the verifier and the deploy converge loop.
PYTHONDONTWRITEBYTECODE=1 python3 "${CNPG_DIR}/scripts/test_cnpg_runtime_verify.py"
PYTHONDONTWRITEBYTECODE=1 python3 "${CNPG_DIR}/scripts/test_cnpg_runtime_verify_scripts.py"
PYTHONDONTWRITEBYTECODE=1 bash "${CNPG_DIR}/scripts/test-cnpg-deploy-verify.sh"
# Ops tasks (switchover, hibernate/resume): refusals before the single
# mutating call, no automatic revert.
PYTHONDONTWRITEBYTECODE=1 bash "${CNPG_DIR}/scripts/test-cnpg-ops.sh"
bash "${CNPG_DIR}/scripts/test-db-change-guard.sh"
# The selected DB profile must fit k3s/ACTIVE_PROFILE (Phase 6 D9).
python3 "${ROOT_DIR}/k3s/runtime/scripts/check-profile-combo.py" --root "${ROOT_DIR}"

render() {
  local name="$1"
  local path="$2"
  kubectl kustomize "${CNPG_DIR}/${path}" > "${TMP_DIR}/${name}.yaml"
}

render base base
render single overlays/single
render ha-async overlays/ha-async
render ha-sync overlays/ha-sync
render environments-dev environments/dev
render root .

python3 - \
  "${TMP_DIR}/base.yaml" \
  "${TMP_DIR}/single.yaml" \
  "${TMP_DIR}/ha-async.yaml" \
  "${TMP_DIR}/ha-sync.yaml" \
  "${TMP_DIR}/environments-dev.yaml" \
  "${TMP_DIR}/root.yaml" \
  "${CNPG_DIR}/environments/dev/kustomization.yaml" \
  "${ROOT_DIR}/.gitlab/cnpg.yml" \
  "${ROOT_DIR}/.gitlab-ci.yml" <<'PY'
from pathlib import Path
import sys

import yaml

base_path, single_path, async_path, sync_path, env_path, root_path, dev_kustomization, cnpg_ci_path, root_ci_path = map(Path, sys.argv[1:])


def load_cluster(path):
    documents = [item for item in yaml.safe_load_all(path.read_text()) if item]
    if len(documents) != 1:
        raise AssertionError(f"{path.name}: expected exactly one rendered resource")
    cluster = documents[0]
    if cluster.get("apiVersion") != "postgresql.cnpg.io/v1" or cluster.get("kind") != "Cluster":
        raise AssertionError(f"{path.name}: expected a CloudNativePG Cluster")
    if cluster.get("metadata", {}).get("name") != "saddallar-db":
        raise AssertionError(f"{path.name}: Cluster name changed")
    if cluster.get("metadata", {}).get("namespace") != "saddallar":
        raise AssertionError(f"{path.name}: Cluster namespace changed")
    return cluster


base, single, async_profile, sync_profile, dev, root = map(
    load_cluster, (base_path, single_path, async_path, sync_path, env_path, root_path)
)

base_spec = base["spec"]
for name, cluster in (("single", single), ("ha-async", async_profile), ("ha-sync", sync_profile)):
    spec = cluster["spec"]
    for key in ("imageName", "bootstrap", "managed", "resources", "storage"):
        if spec.get(key) != base_spec.get(key):
            raise AssertionError(f"{name}: common spec.{key} differs from base")
    if spec.get("affinity", {}).get("nodeSelector", {}).get("database") != "postgres":
        raise AssertionError(f"{name}: database=postgres node selector is missing")

if base_spec.get("imageName") != "ghcr.io/cloudnative-pg/postgresql:16-minimal-trixie":
    raise AssertionError("PostgreSQL image changed")
initdb = base_spec.get("bootstrap", {}).get("initdb", {})
if (initdb.get("database"), initdb.get("owner"), initdb.get("secret", {}).get("name")) != (
    "saddallar", "saddallar_app", "saddallar-db-app"
):
    raise AssertionError("Bootstrap database, owner, or Secret reference changed")
expected_monitor_role = {
    "name": "saddallar_monitor",
    "ensure": "present",
    "comment": "CNPG runtime verifier (read-only)",
    "login": True,
    "inRoles": ["pg_monitor"],
    "superuser": False,
    "createdb": False,
    "createrole": False,
    "replication": False,
    "bypassrls": False,
    "connectionLimit": 3,
    "passwordSecret": {"name": "saddallar-db-monitor"},
}
if base_spec.get("managed") != {"roles": [expected_monitor_role]}:
    raise AssertionError("managed roles must be exactly the read-only saddallar_monitor role")
if base_spec.get("storage", {}).get("size") != "10Gi" or base_spec.get("storage", {}).get("storageClass") != "local-path":
    raise AssertionError("Storage size or StorageClass changed")

single_spec = single["spec"]
if single_spec.get("instances") != 1:
    raise AssertionError("single profile must have instances=1")
if single_spec.get("affinity", {}).get("nodeSelector", {}).get("database-single") != "primary":
    raise AssertionError("single profile must select database-single=primary")
if single_spec.get("postgresql", {}).get("synchronous") is not None:
    raise AssertionError("single profile must not configure synchronous replication")

async_spec = async_profile["spec"]
if async_spec.get("instances") != 3:
    raise AssertionError("ha-async profile must have instances=3")
async_affinity = async_spec.get("affinity", {})
if (async_affinity.get("enablePodAntiAffinity"), async_affinity.get("topologyKey"), async_affinity.get("podAntiAffinityType")) != (
    True, "kubernetes.io/hostname", "required"
):
    raise AssertionError("ha-async required hostname anti-affinity is missing")
if async_spec.get("postgresql", {}).get("synchronous") is not None:
    raise AssertionError("ha-async profile must not configure synchronous replication")

sync_spec = sync_profile["spec"]
if sync_spec.get("instances") != 3:
    raise AssertionError("ha-sync profile must have instances=3")
sync_affinity = sync_spec.get("affinity", {})
if (sync_affinity.get("enablePodAntiAffinity"), sync_affinity.get("topologyKey"), sync_affinity.get("podAntiAffinityType")) != (
    True, "kubernetes.io/hostname", "required"
):
    raise AssertionError("ha-sync required hostname anti-affinity is missing")
synchronous = sync_spec.get("postgresql", {}).get("synchronous", {})
if synchronous != {
    "method": "any",
    "number": 1,
    "dataDurability": "required",
    "failoverQuorum": True,
}:
    raise AssertionError("ha-sync profile does not render the expected CNPG synchronous contract")

dev_config = yaml.safe_load(dev_kustomization.read_text())
resources = dev_config.get("resources", [])
if len(resources) != 1:
    raise AssertionError("environments/dev must select exactly one profile")
profile_path = (dev_kustomization.parent / resources[0]).resolve()
profile_names = {
    (dev_kustomization.parent / "../../overlays/single").resolve(): "single",
    (dev_kustomization.parent / "../../overlays/ha-async").resolve(): "ha-async",
    (dev_kustomization.parent / "../../overlays/ha-sync").resolve(): "ha-sync",
}
active_profile = profile_names.get(profile_path)
if active_profile is None:
    raise AssertionError("environments/dev must select one checked-in overlay directly")
selected = {"single": single, "ha-async": async_profile, "ha-sync": sync_profile}[active_profile]
if dev.get("spec") != selected.get("spec"):
    raise AssertionError("environments/dev render differs from its selected profile")
if root.get("spec") != dev.get("spec"):
    raise AssertionError("root kustomization must remain an alias for environments/dev")

cnpg_ci = yaml.safe_load(cnpg_ci_path.read_text())
# Phase 3 trigger policy: every CNPG manifest and CNPG CI path triggers both
# validation and the manual deploy; shared CI files trigger validation only.
cnpg_paths = {
    "k3s/database/cloudnative-pg/kustomization.yaml",
    "k3s/database/cloudnative-pg/base/**/*",
    "k3s/database/cloudnative-pg/overlays/**/*",
    "k3s/database/cloudnative-pg/environments/**/*",
    ".gitlab/cnpg.yml",
    "k3s/database/cloudnative-pg/scripts/**/*",
}
shared_ci_paths = {".gitlab-ci.yml", ".gitlab/common.yml"}
change_rules = [rule for rule in cnpg_ci[".cnpg-change-rules"]["rules"] if "changes" in rule]
if len(change_rules) != 2:
    raise AssertionError("CNPG validation must have exactly the MR and Dev push change rules")
for rule in change_rules:
    if not (cnpg_paths | shared_ci_paths).issubset(set(rule.get("changes", []))):
        raise AssertionError("CNPG validation changes must include all CNPG paths and the shared CI files")
deploy_rule = next(rule for rule in cnpg_ci["cnpg-deploy"]["rules"] if "changes" in rule)
if deploy_rule.get("when") != "manual" or not cnpg_paths.issubset(set(deploy_rule.get("changes", []))):
    raise AssertionError("CNPG deploy must remain manual and include all CNPG paths")
if shared_ci_paths & set(deploy_rule.get("changes", [])):
    raise AssertionError("Shared CI files must not expose the CNPG deploy")
root_ci = yaml.safe_load(root_ci_path.read_text())
if not any(item.get("local") == ".gitlab/cnpg.yml" for item in root_ci.get("include", []) if isinstance(item, dict)):
    raise AssertionError("Root GitLab CI must include .gitlab/cnpg.yml")

print(f"CloudNativePG Kustomize validation passed; environments/dev active profile: {active_profile}")
PY
