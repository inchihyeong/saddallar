# Backend Kubernetes 런타임 설정

AWS/k3s runtime의 non-secret desired state는 Git의
`k3s/backend/env/prod.config.env`로 관리한다. 실제 Backend Secret은 GitLab File
Variable로만 CI job에 전달된다. 이 디렉터리의 example과 validator는 AWS/k3s 통합
runtime의 `prod` Spring profile 계약을 정의한다.

## Profile과 replica policy

```text
Spring profile
local = 개발자 PC
prod  = AWS/k3s 통합 runtime

Kubernetes capacity profile
low-cost = Backend / Agent / MCP 각각 1 replica
ha       = Backend / Agent / MCP 각각 3 replicas
```

`low-cost`와 `ha`는 replica/topology 선택일 뿐 Spring profile이 아니다. 두 overlay
모두 `SPRING_PROFILES_ACTIVE=prod`를 사용한다. Git의 `Dev` branch 역시 Spring의
`dev` profile을 뜻하지 않는다.

## Runtime resource ownership

```text
saddallar-backend-config (ConfigMap)
├─ non-secret Backend application configuration
└─ SPRING_PROFILES_ACTIVE=prod

saddallar-backend-secret (Secret)
├─ Backend secrets
└─ versioned credential-encryption keys

saddallar-db-app (CloudNativePG Secret)
├─ username
└─ password

saddallar-redis-secret (Redis Secret)
└─ password
```

Deployment는 `saddallar-backend-config`와 `saddallar-backend-secret`을 `envFrom`으로
가져온다. DB username/password만 CloudNativePG가 소유하는 `saddallar-db-app`에서
명시적으로 주입한다. Redis password는 `saddallar-redis-secret/password`에서
`SPRING_DATA_REDIS_PASSWORD`로 직접 주입한다. DB/Redis credential을 Backend Secret에
중복 저장하지 않는다.

`OUTBOX_RELAY_INSTANCE_ID`는 ConfigMap에 두지 않는다. Deployment가 Downward API의
`metadata.name`을 각 Pod에 주입하므로 low-cost와 HA 모두 claim owner가 고유하다.

## Runtime contract

ConfigMap key:

```text
SPRING_PROFILES_ACTIVE
SECURE
SPRING_DATASOURCE_URL
KAFKA_BOOTSTRAP_SERVERS
SPRING_DATA_REDIS_HOST
SPRING_DATA_REDIS_PORT
SPRING_DATA_REDIS_USERNAME
APP_CORS_ALLOWED_ORIGINS
GOOGLE_CLIENT_ID
GOOGLE_REDIRECT_URI
KIS_URL
APPKEY_ENC_CURRENT_KEY_ID
AI_OUTBOX_RELAY_ENABLED
AI_CHAT_EVENTS_CONSUMER_ENABLED
AI_NOTIFICATIONS_ENABLED
AI_JOB_WATCHDOG_ENABLED
```

Backend Secret key:

```text
JWT_SECRET
GOOGLE_CLIENT_SECRET
APPKEY_ENC_KEY_V<n>
```

`APPKEY_ENC_CURRENT_KEY_ID` is a lowercase `v<positive-integer>` such as `v2`.
The Secret must contain its uppercase counterpart, for example
`APPKEY_ENC_KEY_V2`. Older `APPKEY_ENC_KEY_V<n>` keys may coexist during key
rotation while encrypted data still references them. Every encryption key must
be canonical standard Base64 and decode to exactly 32 bytes.

The common Spring configuration provides tuning defaults such as retry/backoff,
watchdog batch size, and Redis notification channel. Do not add those values to
the runtime env files unless an operator intentionally needs an override.

## Normal CI runtime configuration path

The normal deployment path is GitLab CI, not control-plane SSH.

```text
Git: k3s/backend/env/prod.config.env
GitLab File Variable: BACKEND_PROD_SECRET_ENV
GitLab File Variable: REDIS_PROD_SECRET_ENV
        ↓
runtime-validate
        ↓
G-4/G-5 generated Kustomize deployment
```

Configure these project variables in GitLab:

```text
BACKEND_PROD_SECRET_ENV  Type: File
REDIS_PROD_SECRET_ENV    Type: File
```

`BACKEND_PROD_SECRET_ENV` follows `prod.secret.env.example` and contains only
`JWT_SECRET`, `GOOGLE_CLIENT_SECRET`, and one or more `APPKEY_ENC_KEY_V<n>`
entries. `REDIS_PROD_SECRET_ENV` contains exactly the `password` entry for
`saddallar-redis-secret`. File variable values are temporary filesystem paths
inside the CI job; the scripts use them as paths and never source or print them.
The `runtime-validate` job validates first, materializes generator inputs only
inside its own workspace, verifies their presence, then removes them before the
job exits. It does not create Kubernetes resources and never passes generated
inputs through artifacts or cache.

Use Protected variables only when the deployment branch is protected; GitLab
does not expose a Protected variable to an unprotected branch. Real values must
not be committed, copied into pipeline logs, or added to examples.

`prod.config.env` must contain no passwords, tokens, or private keys. Its
example documents the required keys. The checked-in Kafka placeholder is
intentionally rejected by the validator until a real Kafka endpoint is decided;
the first runtime validation must fail rather than deploy a dummy or localhost
broker.

The CI validator rejects unknown/duplicate/missing keys, empty values,
placeholders, shell expressions, invalid UTF-8/LF format, non-prod profile
values, invalid booleans, an invalid PostgreSQL JDBC URL, invalid Redis port,
short JWT secret, and an encryption current-key/key-set mismatch. The Redis
validator accepts only one `password` key, rejects placeholders and shell syntax,
and enforces a compatibility minimum of 16 UTF-8 bytes; use 32 or more random
bytes for newly generated passwords.

## Shared runtime deployment lock

Every CI job that mutates the shared `saddallar` runtime cluster must use the
common GitLab `resource_group: runtime-deploy` unless concurrent mutation has
been explicitly proven safe. Currently this serializes `redis-deploy`,
`backend-deploy`, and `backend-config-deploy`. The
`runtime-validate` gate does not mutate Kubernetes and does not need this lock;
database migration keeps its separate PostgreSQL lock.

The Redis generation consistency check in `backend-deploy` remains necessary in
addition to this mutual exclusion. A stale pipeline must fail before Backend
apply if its rendered Redis Secret generation differs from the live Redis
Deployment generation. GitLab scheduling order is not treated as a correctness
guarantee.

The desired process policy for this shared lock is tracked at
`k3s/runtime/gitlab/resource-group-policy.env`:

```text
RUNTIME_RESOURCE_GROUP_KEY=runtime-deploy
RUNTIME_RESOURCE_GROUP_PROCESS_MODE=oldest_first
```

`oldest_first` drains queued runtime mutations by oldest pipeline ID. The shared
lock prevents concurrent mutation, while the Redis generation check still
rejects a stale Backend render immediately before apply; all three layers are
required. The current jobs are ordinary jobs in the same top-level pipeline;
this repository has no child pipeline that holds `runtime-deploy`, so there is
no parent/child resource-group deadlock path to configure here.

An operator can reconcile and verify the GitLab Resource Group API setting
without touching Kubernetes:

```bash
export CI_API_V4_URL='<GitLab API base URL>'
export CI_PROJECT_ID='<numeric project ID or raw project path>'
export GITLAB_RESOURCE_GROUP_TOKEN='<masked operator/API token>'
./k3s/runtime/scripts/configure-gitlab-resource-group.py
```

The token must be supplied as a protected/masked environment or GitLab
variable; its value is never printed or committed. The helper performs GET,
conditional PUT, and final GET verification, and fails closed when the
`runtime-deploy` group does not exist. It is intentionally not a CI job yet;
promotion to an administrative manual job remains a later operational
decision after runtime rules and trigger alignment are reviewed.

## Unified Backend generator deployment

Normal code deployment and explicit config/Secret-only deployment use the same
implementation: `k3s/runtime/scripts/deploy-backend-runtime.sh`.

```text
Normal code path:
backend-build + database-migrate + runtime-validate + redis-deploy
        ↓
backend-deploy
        ↓
new CI_COMMIT_SHA Backend image + generated runtime references

Config/Secret-only path:
RUNTIME_CONFIG_ONLY=true web pipeline
        ↓
runtime-validate → redis-deploy → backend-config-deploy
        ↓
current live Backend image + generated runtime references
```

The config-only job reads the live Backend image under the shared
`runtime-deploy` lock and accepts it only when it belongs to the configured
Backend image repository. It does not run Backend build or database migration,
and it never uses imperative `kubectl rollout restart`; changed generator
references cause the normal Deployment rollout mechanism. If config and image
are unchanged, `kubectl apply` may leave the existing ReplicaSet in place while
rollout status still verifies readiness.

Both paths materialize their own temporary runtime inputs and invoke the same
selector, Redis-generation consistency, image/reference verification, and
sensitive cleanup logic. Generated inputs are not passed between jobs as
artifacts or cache. The legacy `backend-runtime-rollout` job has been removed.

## Generated runtime generation retention

`k3s/runtime/pruning/policy.env` sets
`RUNTIME_GENERATION_HISTORY=2`. After all Backend apply, rollout, and runtime
contract checks succeed, `deploy-backend-runtime.sh` invokes
`prune-runtime-generations.sh --apply` while the same `runtime-deploy` lock is
held. The policy is applied independently to each generated family:

```text
current Backend ConfigMap + 2 historical generations
current Backend Secret     + 2 historical generations
current Redis Secret       + 2 historical generations
```

The current references are read from the live Backend/Redis Deployments and are
always protected, even when their creation timestamp is older than another
generation. Candidates must also match the expected Kind, runtime-component
label, and hashed family prefix. Stable names such as
`saddallar-backend-config`, `saddallar-backend-secret`, and
`saddallar-redis-secret` are never candidates. Deletion uses exact resource
names only; `kubectl apply --prune` and broad label deletion are not used.

The pruning helper defaults to a safe `--dry-run` and accepts explicit
`--apply` for the deploy integration. It validates the full plan before the
first delete. A validation or delete failure fails the CI job without deleting
the current generation; a partial delete is not rolled back. Because pruning is
post-deployment, the new Backend may already be live if the job fails during
pruning. The retained history is an immediate rollback convenience only;
rolling back to an older revision whose generated resources were pruned
requires checking out the corresponding Git revision and running a normal
generator deployment.

## Break-glass/manual recovery only

`apply-prod-env.sh` is retained for approved emergency recovery, not routine
deployment. It requires ignored local secret files:

```bash
cp k3s/backend/env/prod.secret.env.example \
   k3s/backend/env/prod.secret.env
cp k3s/redis/env/prod.secret.env.example \
   k3s/redis/env/prod.secret.env

chmod 600 k3s/backend/env/prod.secret.env k3s/redis/env/prod.secret.env
export KUBE_CONTEXT='<target runtime kubeconfig context>'
./k3s/backend/scripts/apply-prod-env.sh
```

The script delegates to the shared validator and then performs the legacy
stable-name ConfigMap/Secret reconcile. This mutation path is intentionally
different from normal CI and must be used only for approved break-glass
recovery. It does not restart, scale, or wait for a Deployment. Existing Pods
keep their old environment values; use an approved rollout only after
compatible application code is available.

After G-5, normal Backend Pods use generated hashed ConfigMap/Secret names.
Consequently this stable-name break-glass path is legacy and must not be relied
on for normal or emergency configuration changes until generator-based
break-glass finalization is completed.

## Controlled release order

1. Prepare Backend code compatible with the `prod` runtime contract.
2. Configure the two GitLab File variables above (or rotate them in GitLab UI).
3. Run CI test/build and DB migration when the release requires one.
4. Let `runtime-validate` validate File Variables and materialize/clean
   generator inputs without Kubernetes access.
5. Deploy generated Redis and Backend Kustomize resources.
6. Check rollout status.
7. Run readiness and API smoke checks.

G-6 config-only generator deployment is now available, while G-7
generated-resource pruning and generator-based break-glass finalization remain
deferred. Before the first live runtime deployment, an operator must run
`configure-gitlab-resource-group.py` and verify the GitLab
`runtime-deploy=oldest_first` policy. Do not update ConfigMap/Secret and force
a rollout of an incompatible legacy Backend image. Do not record real Secret
files, Secret values, or `kubectl get secret -o yaml` output in Git, CI logs, or
documentation.
