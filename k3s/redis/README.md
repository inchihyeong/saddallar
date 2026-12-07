# Redis Kubernetes Runtime

## Current topology

`v0.1` is one authenticated Redis instance.

```text
Deployment: redis
Service: saddallar-redis:6379
Replicas: 1
Persistence: none
```

It supports KIS token/cache data and AI notification Pub/Sub. PostgreSQL remains
the business source of truth. This manifest deliberately has no PVC, AOF, or RDB
persistence; Redis data can be lost when the Pod is replaced.

## Authentication and ownership

Redis uses the default ACL user with `requirepass`. The password is never stored
in this repository.

```text
Secret: saddallar-redis-secret
Key: password
```

The Redis Deployment reads that Secret as `REDIS_PASSWORD`. Backend Pods read the
same Secret directly as `SPRING_DATA_REDIS_PASSWORD`; it is not duplicated in
`saddallar-backend-secret`.

The normal source for this Secret is the GitLab File variable
`REDIS_PROD_SECRET_ENV`, not a control-plane SSH session. It contains exactly a
single `password` key and is validated by CI before
`saddallar-redis-secret` is reconciled. The actual value is never committed.
`k3s/redis/env/prod.secret.env` remains ignored for approved break-glass/manual
recovery only.

The internal endpoint is `saddallar-redis:6379`. Applications must use the
Service DNS name, not a ClusterIP address.

## Runtime behavior

The container runs with:

```text
bind 0.0.0.0
protected-mode yes
requirepass from REDIS_PASSWORD
appendonly no
```

Readiness and liveness both perform an authenticated `redis-cli ping` using the
environment-injected password and `--no-auth-warning`.

## Generated runtime deployment (G-4)

The normal Redis deployment path uses the full runtime Kustomize graph selected
by the `saddallar.io/runtime-component=redis` label. It materializes the GitLab
File Variables into a temporary runtime overlay, generates a hashed
`saddallar-redis-secret-<HASH>`, applies only the Redis Secret, Deployment, and
Service, and then waits for `Deployment/redis` rollout. Backend resources are
rendered by the same graph but are not selected by the Redis job.

The Deployment uses `strategy: Recreate`. A password rotation therefore stops
the old Pod before starting a Pod with the new generated Secret. The compatible
Backend generator rollout from G-5 must complete afterwards; do not perform a
live password rotation while Backend still uses the transitional stable Secret.

The legacy `saddallar-redis-secret` is intentionally retained during this
transition, and old generated Secret generations are not pruned until a later
lifecycle task. The stable-name `apply-prod-env.sh` /
`sync-runtime-config.sh` path is break-glass/manual recovery only and is not the
normal generated deployment path.

## HA and persistence are deferred

Three Redis replicas by themselves are not Redis HA. Replication, Sentinel,
failover policy, and persistence require a separate design and are intentionally
out of scope for this single-instance manifest.

## CI deployment

Normal runtime deployment is ordered as follows:

```text
runtime-validate
→ G-4 generated Redis Kustomize deployment
→ Deployment/redis rollout status
```

The G-4 refactor is transitional: Backend generator deployment (G-5),
config-only rollout (G-6), generated-resource pruning (G-7), and final
break-glass design remain deferred. Do not enable this state for a live
deployment until the compatible follow-up work is complete. The CI rollout
relies on the authenticated readiness probe and does not print or pass the
Redis password to `redis-cli` in CI logs.
