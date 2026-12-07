# GitLab Runner (CI cluster) 자원 설정

CI node `4dollar-cicd-01`(4 CPU / 16 GiB)는 runner 3개(`k3s-ci`, `k3s-build`, `k3s-cd`), Kafka broker 3개, 관측 스택이 함께 쓴다. runner는 Helm chart `gitlab/gitlab-runner` **0.92.1**(runner 19.3.1)로 설치돼 있다. values에는 runner token이 들어 있으므로 **이 저장소에는 values 파일을 두지 않는다.** 여기에는 확정한 값과 절차만 둔다.

## 현재 상태 (2026-09-25)

| runner | namespace | concurrent | job 요청 / 제한 |
| --- | --- | --- | --- |
| k3s-ci (`gitlab-ci`) | `gitlab-ci` | 2 | 250m, 256Mi / 2 CPU, 4Gi |
| k3s-build (`gitlab-build`) | `gitlab-build` | 1 | 250m, 256Mi / 3 CPU, 6Gi (rootless securityContext). memory limit 6Gi는 유지 |
| k3s-cd (`gitlab-cd`) | - | 1 | 100m, 128Mi / 1 CPU, 1Gi |

- node 사용량: CPU 384m(9%), memory 6.2Gi(39%). requests 합 810m/2494Mi, limits 합 3/4778Mi.
- Kafka broker 각각 request 200m/768Mi, limit 1 CPU/1536Mi, 실사용 약 20m/530–630Mi(Burstable, 사용량 < request).
- 관측 스택은 BestEffort. LimitRange, ResourceQuota 없음. PriorityClass는 `system-*`뿐. `[runners.cache]` 없음.
- 대기 시간 중앙값(Dev push 10개): backend-test 162초, agent-test 181초, mcp-test 228초. `k3s-ci` 자리 2개를 먼저 시작한 job이 차지하기 때문이다.

## 메모리 실측 (Grafana, 2026-09-25 02:00–18:00 KST, `container_memory_working_set_bytes`)

| 대상 | 최대값 |
| --- | --- |
| backend-test `build` 컨테이너 (5회) | 1.51–1.71e9 bytes (최대 ≈ 1.60GiB) |
| backend-test / database-verify pod 동시 합계 | 최대 ≈ 1.61GiB / 1.1–1.5e9 bytes |
| helper 컨테이너 | 약 15–18MB |
| `gitlab-ci` 상위 20개 `build` 컨테이너 | 대부분 1.4–1.75e9 bytes (job별 구분은 아래 쿼리) |

job별 `build` 컨테이너 최대값 (그래프 기준 대략치):

| runner | job | 최대 |
| --- | --- | --- |
| k3s-ci | backend-test / database-verify | ≈1.72e9 / ≈1.44e9 |
| k3s-ci | agent-test / ci-policy-check | ≈0.22e9 / ≈0.16e9 |
| k3s-ci | cnpg-validate, kafka-validate, runtime-validate, mcp-test, db-change-guard, freeze-notice | < 0.1e9 |
| k3s-build | backend-build | ≈1.07e9 |
| k3s-build | agent-build / mcp-build / flyway-build | ≈0.22e9 / ≈0.21e9 / ≈0.08e9 |

JVM이 아니면서 1.4e9를 넘는 job은 없다.

CPU는 limit 합으로 이미 포화 상태다. concurrent를 늘리는 효과는 주로 가벼운 job의 대기 해소다. **실제 위험은 메모리다.** request 256Mi가 실사용(약 1.6GiB)보다 훨씬 작아서 scheduler가 node에 과하게 배치한다.

### job별 최대값 조회 (Grafana Explore, Instant, 위 시간 범위)

job 로그의 `Running on <pod> via …` 줄로 pod와 job을 짝지었다(2026-09-25 윈도우의 `k3s-ci` 81개, `k3s-build` 14개 job). 쿼리 원문은 이 변경의 MR 설명에 붙인다. 결과는 `ci_job` label별 한 줄이다. 다음에 다시 측정할 때는 같은 방식으로 새 pod 목록을 만든다.

**기준**: 5회 이상 관측한 최대값 × 1.2를 올림한 값을 `KUBERNETES_MEMORY_REQUEST`로 한다. JVM job이 아니어도 1.4e9 bytes 이상 쓰는 job은 같은 기준으로 올린다.

## 확정값

| 대상 | 값 | 근거 |
| --- | --- | --- |
| `backend-test`, `database-verify` | `KUBERNETES_MEMORY_REQUEST: "2Gi"`(`.gitlab/backend.yml`, `.gitlab/database.yml`), limit 4Gi 유지 | 1.61GiB × 1.2 ≈ 1.93GiB |
| k3s-ci concurrent | 2 → **3** | 아래 메모리 예산 |
| k3s-ci 기본 `memory_request` | 256Mi → **512Mi** | JVM이 아닌 job의 기본값. job별 조회 결과로 1.4e9 이상인 job은 위 기준으로 올린다 |
| k3s-ci `memory_request_overwrite_max_allowed` | **2Gi** | job이 올릴 수 있는 상한. 지금 필요한 최대값과 같게 둔다 |
| k3s-ci `priority_class_name` | **`ci-job-low`** | 아래 PriorityClass |
| `backend-build` | `KUBERNETES_MEMORY_REQUEST: "1.5Gi"`(`.gitlab/backend.yml`) | 1.07e9 × 1.2 ≈ 1.2GiB, 올림 |
| k3s-build concurrent | 1 → **2** | build 예산: backend-build 1.07e9 + AI build 0.22e9 |
| k3s-build `cpu_limit` | 3 → **2** | 동시 2개가 CPU 4개를 넘지 않게 |
| k3s-build 기본 `memory_request` | 256Mi → **512Mi** | agent/mcp/flyway build (≤ 0.22e9) |
| k3s-build `memory_request_overwrite_max_allowed` | **1.5Gi** | backend-build 값과 같게 |
| k3s-build `priority_class_name` | **`ci-job-low`** | |
| k3s-cd | **변경 없음** | deploy/ops job은 기본 우선순위를 유지해 apply 도중 선점되지 않게 한다 |

**메모리 예산**: 상주 약 6.2Gi + k3s-ci 3 × 1.7Gi + k3s-build (1.07 + 0.22)Gi ≈ **12.7Gi / 16Gi**. 계약 테스트(`test-ci-pipeline-scenarios.py`의 `MEMORY_REQUESTS`)는 request를 올리는 job을 backend-test, database-verify(k3s-ci, 2Gi), backend-build(k3s-build, 1.5Gi)로 고정하고, 각 값이 그 runner의 상한을 넘지 않게 한다.

`KUBERNETES_MEMORY_REQUEST`는 runner의 `memory_request_overwrite_max_allowed`가 설정되기 전까지 **쓰이지 않는다**(runner 문서: "If the maximum overwrite has not been set for a resource, the variable is not used"). 그래서 CI YAML을 먼저 merge해도 runner upgrade 전에는 아무 영향이 없다.

### PriorityClass

[`priorityclass-ci-job.yaml`](priorityclass-ci-job.yaml): `ci-job-low`, value −100, `preemptionPolicy: Never`.
- node가 가득 찼을 때 Kafka와 관측 스택(우선순위 0)이 먼저 배치되고, 필요하면 CI pod를 선점한다.
- CI pod는 아무것도 축출하지 않고 Pending으로 기다린다.

**Kafka는 지금 QoS로 충분하다고 판단한다.** memory pressure 때 kubelet은 request를 넘겨 쓰는 pod부터 축출한다. Kafka는 사용량(약 600Mi)이 request(768Mi)보다 작으므로, BestEffort 관측 스택과 request를 넘긴 CI pod보다 뒤에 축출된다. 사용량이 request에 가까워지면 Guaranteed(request = limit)를 다시 검토한다.

## 적용 절차: PriorityClass → k3s-ci → 확인 → k3s-build → 확인 (운영자)

**순서가 중요하다.** 존재하지 않는 PriorityClass를 참조하는 pod는 admission에서 거부되고 job이 실패한다. 반드시 PriorityClass를 먼저 만든다.

```bash
# 0) 준비
helm repo add gitlab https://charts.gitlab.io 2>/dev/null; helm repo update gitlab
helm search repo gitlab/gitlab-runner --versions | grep -E '^gitlab/gitlab-runner\s+0\.92\.1\s'
helm list -A | grep -i runner                 # k3s-ci / k3s-build release와 namespace 확인
REL=<ci-release>; NS=<ns>                     # 1)~7)은 k3s-ci. k3s-build는 8)에서 같은 방식으로

# 1) 백업 (token 포함: 권한 600, Git과 채팅에 올리지 않음)
umask 077; B=~/runner-backup/$(date +%Y%m%d-%H%M); mkdir -p "$B"
helm get values "$REL" -n "$NS" -o yaml > "$B/values.yaml"
helm get manifest "$REL" -n "$NS"        > "$B/manifest.yaml"
helm history "$REL" -n "$NS"             > "$B/history.txt"      # 되돌릴 REVISION 기록
kubectl get priorityclass -o name        > "$B/priorityclasses.txt"

# 2) PriorityClass
kubectl apply --dry-run=server -f k3s/infra/gitlab-runner/priorityclass-ci-job.yaml
kubectl apply -f k3s/infra/gitlab-runner/priorityclass-ci-job.yaml
kubectl get priorityclass ci-job-low -o jsonpath='{.value} {.preemptionPolicy}{"\n"}'    # -100 Never

# 3) 새 values: 백업을 복사해 다음만 수정
cp "$B/values.yaml" "$B/values.new.yaml"
#   concurrent: 3
#   runners.config 안 [runners.kubernetes] (기존 키는 그대로):
#     memory_request = "512Mi"
#     memory_request_overwrite_max_allowed = "2Gi"
#     priority_class_name = "ci-job-low"
#   (cpu_request 250m, cpu_limit 2, memory_limit 4Gi, helper/service 설정은 현재값 유지)

# 4) 렌더링 비교: runner configmap(config.template.toml)과 concurrent만 달라야 한다
helm template "$REL" gitlab/gitlab-runner --version 0.92.1 -n "$NS" -f "$B/values.new.yaml" > "$B/manifest.new.yaml"
diff <(grep -v '^#' "$B/manifest.yaml") <(grep -v '^#' "$B/manifest.new.yaml")

# 5) upgrade (실행 중인 CI job이 없을 때)
helm upgrade "$REL" gitlab/gitlab-runner --version 0.92.1 -n "$NS" -f "$B/values.new.yaml" --wait --timeout 5m

# 6) 확인
kubectl -n "$NS" rollout status deploy/"$REL"-gitlab-runner
kubectl -n "$NS" logs deploy/"$REL"-gitlab-runner --tail=30        # 설정 로드, 오류 없음
#   다음 pipeline에서 job pod의 우선순위와 request:
kubectl -n gitlab-ci get pods -o custom-columns='POD:.metadata.name,PRIO:.spec.priorityClassName,PRIOVAL:.spec.priority,MEM_REQ:.spec.containers[*].resources.requests.memory,MEM_LIM:.spec.containers[*].resources.limits.memory'
#   기대: ci-job-low / -100. build 컨테이너 request는 backend-test·database-verify 2Gi, 나머지 512Mi. helper/service는 현재값.
#   GitLab UI: 한 pipeline에서 test job 3개가 동시에 running인지 확인.

# 7) 되돌리기 (문제가 있으면)
helm rollback "$REL" <1)에서 기록한 이전 REVISION> -n "$NS" --wait
#   PriorityClass는 runner를 되돌린 뒤, ci-job-low를 쓰는 pod가 없을 때만 지운다:
#   kubectl get pods -A -o jsonpath='{range .items[?(@.spec.priorityClassName=="ci-job-low")]}{.metadata.name}{"\n"}{end}'
#   kubectl delete priorityclass ci-job-low
```

```bash
# 8) k3s-build: k3s-ci 확인이 끝난 뒤 같은 방식 (1 백업, 3 values, 4 렌더링 비교, 5 upgrade, 6 확인, 7 되돌리기)
REL=<build-release>; NS=<build-ns>
#   1) 백업은 새 디렉터리로: B=~/runner-backup/$(date +%Y%m%d-%H%M)-build (k3s-ci 백업과 섞지 않는다)
#   values.new.yaml에서 바꿀 것:
#     concurrent: 2
#     runners.config 안 [runners.kubernetes] (rootless securityContext 등 기존 키는 그대로):
#       cpu_limit = "2"
#       memory_request = "512Mi"
#       memory_request_overwrite_max_allowed = "1.5Gi"
#       priority_class_name = "ci-job-low"
#   확인 (다음 전체 변경 pipeline에서):
kubectl -n gitlab-build get pods -o custom-columns='POD:.metadata.name,PRIO:.spec.priorityClassName,CPU_LIM:.spec.containers[*].resources.limits.cpu,MEM_REQ:.spec.containers[*].resources.requests.memory'
#   기대: ci-job-low. build 컨테이너 cpu limit 2, request는 backend-build 1.5Gi, 나머지 512Mi.
#   GitLab UI: agent-build와 mcp-build(또는 backend-build)가 동시에 running인지.
```

적용 후 Dev push pipeline 5개를 기준 측정(`docs/ci-cd-refactor.md` "CI 성능")과 같은 방법으로 다시 측정해 (f)만 적용했을 때와 비교한다. node 메모리 사용량(`kubectl top node`)과 Kafka pod 재시작 수도 함께 본다.

## 후속 작업

- **관측 스택 BestEffort**: request/limit이 없어 scheduler 계산에서 빠지고, memory pressure 때 가장 먼저 축출된다. 이번 범위 밖이다.
