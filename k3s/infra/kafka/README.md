# Kafka 4.3.1 infrastructure

This directory is the declarative manifest for the external Kafka cluster on
the `4dollar-cicd-01` k3s node. It is intentionally separate from the
application runtime manifests under `k3s/runtime`.

The manifest is split by ownership:

```text
k3s/infra/kafka/bootstrap/
  Namespace/kafka, ServiceAccount gitlab-cd/kafka-deployer, and the
  namespace-scoped CI Role/RoleBinding
  operator-applied

k3s/infra/kafka/workload/
  Kafka Services and StatefulSets
  GitLab CI-managed
```

The repository root kustomization is a full operator view of both directories.
CI must render and apply `workload/` only; it must never reconcile the
bootstrap RBAC.

## Bootstrap RBAC

An operator applies `bootstrap/` after confirming that the `gitlab-cd`
namespace exists. It creates the dedicated `gitlab-cd/kafka-deployer`
ServiceAccount. The `kafka-deployer` Role is namespace-scoped to `kafka` and
grants only the StatefulSet, Service, Pod read/log, and PVC read permissions
required by the deployment job. It grants no Secret, Namespace, Node,
ClusterRole, or ClusterRoleBinding access. The RoleBinding subject is:

```text
system:serviceaccount:gitlab-cd:kafka-deployer
```

During the migration away from the shared runner identity the RoleBinding
also keeps `system:serviceaccount:gitlab-cd:default`. That subject is
transitional and is removed in a follow-up change once the steps below are
complete.

Bootstrap is deliberately outside the normal CI workload path.

### Runner identity

The `k3s-cd` runner also runs the runtime deployment jobs, so its default
build-pod ServiceAccount must not carry Kafka permissions. Only
`kafka-deploy` switches identity, through
`KUBERNETES_SERVICE_ACCOUNT_OVERWRITE: kafka-deployer`. The runner must allow
exactly that overwrite in its Helm values (`runners.config`):

```toml
[runners.kubernetes]
  # service_account stays unchanged (default)
  service_account_overwrite_allowed = "^kafka-deployer$"
```

`deploy-kafka.sh` fails closed unless `kubectl auth whoami` reports
`system:serviceaccount:gitlab-cd:kafka-deployer`.

### Migration from gitlab-cd/default

1. Apply `bootstrap/` (creates the ServiceAccount; the RoleBinding binds both
   `kafka-deployer` and `default`, so the existing job keeps working).
2. Add `service_account_overwrite_allowed = "^kafka-deployer$"` to the
   `k3s-cd` runner and upgrade the Helm release.
3. Merge the CI change that sets the overwrite and the whoami preflight, then
   run the manual `kafka-deploy` job once and confirm the preflight passes.
4. Follow-up change: remove the `default` subject, re-apply `bootstrap/`, and
   confirm
   `kubectl auth can-i patch statefulsets.apps -n kafka --as=system:serviceaccount:gitlab-cd:default`
   prints `no`.

## GitLab CI deployment

The root pipeline includes `.gitlab/kafka.yml`:

```text
MR into Dev with Kafka changes
  -> kafka-validate (test, offline render only)

push on Dev with Kafka changes
  -> kafka-validate (test, offline render only)
  -> kafka-deploy (manual, k3s-cd runner)
```

Web and schedule pipelines never create Kafka jobs. `kafka-deploy` records
deployments in the `ci-infra/kafka` environment and first runs
`require-latest-desired-state.sh kafka-deploy`: if a newer Dev commit changed
the Kafka desired state, an old pipeline's job fails before touching the
cluster.

`kafka-deploy` uses the `infra-kafka-deploy` resource group and does not use
the runtime GitLab Agent context, `KUBE_CONTEXT`, or a kubeconfig File
Variable. Its Pod runs as `system:serviceaccount:gitlab-cd:kafka-deployer`
and uses the mounted token and CA certificate to create a temporary
kubeconfig targeting the in-cluster Kubernetes API. The temporary
kubeconfig and rendered workload YAML are removed on every exit path.

The pinned `line/kubectl-kustomize:1.36.1-5.8.1` image remains unchanged.
`kafka-validate` installs only its missing verification dependencies
(`bash`, `python3`, and Alpine `py3-yaml`) and runs the validation helper with
`bash`. `kafka-deploy` installs `bash` only; it does not add a Python
dependency.

Before mutation, the job verifies its ServiceAccount identity, checks the
namespace-scoped `kafka-deployer` Role,
renders the workload graph, performs a server-side dry-run, and only then
applies the Services and StatefulSets. It verifies StatefulSet readiness,
three Ready Pods, NodePorts, and three Bound PVCs without reading Secret data.

K-4 intentionally does not create topics, produce/consume messages, or test
broker failure. Those functional checks are deferred until K-5. The Backend
`KAFKA_BOOTSTRAP_SERVERS` configuration is also unchanged until that smoke
test succeeds.

## Topology

There are three explicitly managed Kafka 4.3.1 StatefulSets in the `kafka`
namespace. Each has one combined broker/controller process and its own 20 GiB
`local-path` PVC. The three processes are process-level replicas on one
physical host; this is not host-level high availability. Required pod
anti-affinity is therefore not used.

The fixed, non-secret KRaft cluster ID is
`922E75qPTdiP9UzwKBYfJQ`. All three nodes use the same static controller
quorum:

```text
1@kafka-1-0.kafka-headless.kafka.svc.cluster.local:9093,
2@kafka-2-0.kafka-headless.kafka.svc.cluster.local:9093,
3@kafka-3-0.kafka-headless.kafka.svc.cluster.local:9093
```

The image is pinned to `apache/kafka:4.3.1`; the official image entrypoint is
used without a custom command or args.

## Listeners and bootstrap address

Each broker has three listeners:

| Listener | Purpose | Port |
| --- | --- | ---: |
| `INTERNAL` | broker-to-broker traffic | 9092 |
| `CONTROLLER` | KRaft quorum | 9093 |
| `EXTERNAL` | runtime clients over Tailscale | 9094 |

The internal advertised names are the stable per-pod DNS names. External
advertised addresses use the infra node's Tailscale IP, because runtime Pods
cannot resolve Tailscale MagicDNS:

```text
100.76.119.79:31092
100.76.119.79:31093
100.76.119.79:31094
```

The corresponding NodePort Services are `kafka-1-external`,
`kafka-2-external`, and `kafka-3-external`. A future Backend runtime config
update must use all three addresses as bootstrap servers; this K-3 change does
not modify `k3s/backend/env/prod.config.env`.

Kafka uses PLAINTEXT listeners inside the private Tailscale network for this
initial deployment. SASL/TLS hardening is deferred; the external NodePorts are
not intended for public Internet exposure.

The existing application does not provision topics in this part. Automatic
topic creation remains explicitly enabled for compatibility with the current
application smoke path; explicit `ai.chat.request` and `ai.chat.events` topic
creation/verification is a follow-up task.

## Storage and resources

Each broker mounts `/var/lib/kafka/data` from a separate 20 GiB PVC using the
`local-path` StorageClass. The pod `fsGroup` is 1000 so the official image user
can write the volume. Kafka data is not stored in `emptyDir` and AOF/RDB-style
ephemeral storage is not used.

Per broker defaults are:

```text
requests: cpu 200m, memory 768Mi
limits:   cpu 1,    memory 1536Mi
heap:     -Xms512m -Xmx512m
```

StatefulSet deletion does not delete its PVCs. Deleting a PVC directly can
irreversibly lose broker data, so PVC deletion requires an explicit operational
decision.

## Offline verification

No cluster access is required to render or verify these resources:

```bash
kubectl kustomize k3s/infra/kafka/bootstrap
kubectl kustomize k3s/infra/kafka/workload
k3s/infra/kafka/scripts/verify-render.sh
```

The verifier renders `workload/` by default and checks the image, KRaft
IDs/quorum/cluster ID, listener and advertised address contracts, NodePorts,
resources, PVC templates, and the absence of placeholders or `emptyDir`. It
also confirms that Namespace/Role/RoleBinding resources are not part of the
workload graph. It never applies resources.

## First manual apply (after review)

The first bootstrap is intentionally operator-controlled:

```bash
kubectl apply -k k3s/infra/kafka/bootstrap
```

After the bootstrap RoleBinding is in place, the workload is deployed through
the manual `kafka-deploy` GitLab job. A local operator recovery apply, if ever
needed, is limited to the namespace-scoped workload:

```bash
kubectl apply -k k3s/infra/kafka/workload
kubectl -n kafka rollout status statefulset/kafka-1 --timeout=180s
kubectl -n kafka rollout status statefulset/kafka-2 --timeout=180s
kubectl -n kafka rollout status statefulset/kafka-3 --timeout=180s
kubectl -n kafka get pods,svc,pvc
```

After the brokers are healthy, perform an external client smoke test against
the three Tailscale NodePorts. Topic creation and the Backend
`KAFKA_BOOTSTRAP_SERVERS` update are deliberately deferred until that smoke
test succeeds.
