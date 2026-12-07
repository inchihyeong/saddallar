# 설계: GitLab Agent `access_as: ci_job` 전환 (미구현)

상태: 설계와 영향 분석만. 구현은 별도 승인 후 진행한다.

## 왜 필요한가

`runtime-dev` agent 설정(`.gitlab/agents/runtime-dev/config.yaml`)은 `ci_access`만 있고 `access_as`가 없다. 그래서 이 agent를 쓰는 모든 CI job이 **agentk ServiceAccount 권한**으로 Kubernetes API를 호출한다. read-only여야 하는 `cnpg-verify`도 deploy job과 같은 권한을 가지며, read-only 성질은 코드(kubectl 동사 허용 목록)와 계약 테스트로만 강제된다.

## 전제 사실

- **agent 설정이 읽히는 브랜치:** agent 설정 파일은 agent 설정 프로젝트의 **default branch**에 있어야 한다(GitLab agent 설치 문서). 이 프로젝트의 default branch는 **`main`**이다(Dev가 아님). 따라서 `access_as` 변경은 **`main`에 반영돼야 적용된다.** 현재 `main`과 `Dev`의 agent 설정은 같다.
- **impersonation 신원** (`access_as: { ci_job: {} }`):
  - user: `gitlab:ci_job:<job id>`
  - groups: `gitlab:ci_job`, `gitlab:group:<group id>`(프로젝트가 속한 그룹마다), `gitlab:project:1446548`, 그리고 job에 environment가 있을 때 `gitlab:project_env:1446548:<env slug>`와 `gitlab:project_env_tier:1446548:<tier>`(그룹 tier도 함께).
- **environment slug**(GitLab `Gitlab::Slug::Environment`, 이름에 `/`가 있으면 17자 + SHA-256 기반 6자 suffix로 결정적):

  | environment | slug |
  | --- | --- |
  | `dev/database-topology` | `dev-database-topo-166tlf` |
  | `dev/database-schema` | `dev-database-sche-q00g1a` |
  | `dev/ops/database` | `dev-ops-database-o7523l` |
  | `dev/backend` | `dev-backend-33ak8l` |
  | `dev/redis` | `dev-redis-gqog8k` |
  | `dev/agent-server` | `dev-agent-server-pe58da` |
  | `dev/mcp-server` | `dev-mcp-server-rg6ceb` |

  오프라인 계산값이다. 적용 전에 GitLab UI나 API, 또는 job의 `CI_ENVIRONMENT_SLUG`로 확인한다.
- **tier는 구분에 쓸 수 없다:** 모든 runtime environment의 tier가 `development`이므로 environment 구분에는 쓸 수 없다. 권한은 반드시 `project_env` 그룹에 묶는다.
- **verify job은 environment를 두지 않는다:** `action: verify`여도 environment가 있는 job은 그 environment의 그룹을 받는다. 그래서 `cnpg-verify`는 environment를 두지 않는다(Phase 2). 계약 테스트가 이를 강제한다.

## 권한 설계 (namespace `saddallar`, runtime cluster)

| 바인딩 대상 그룹 | Role | 권한 | 사용하는 job |
| --- | --- | --- | --- |
| `gitlab:project:1446548` | `ci-read` (+ ClusterRole `ci-read-nodes`) | clusters/failoverquorums/pods/pvc/events/services/deployments get·list·watch, pods/log get; nodes get·list(cluster) | 모든 agent job의 공통 기반(preflight, `can-i`, 진단) |
| `gitlab:project:1446548` | `ci-runtime-collector` | jobs create/get/delete, `saddallar-db-monitor` Secret get(존재 확인) | `cnpg-verify`, `database-migrate` preflight, `cnpg-deploy` 사후 검증 |
| `…:project_env:1446548:dev-database-topo-166tlf` | `ci-cnpg-deploy` | `clusters.postgresql.cnpg.io` get/patch (`resourceNames: [saddallar-db]`) | `cnpg-deploy` |
| `…:project_env:1446548:dev-ops-database-o7523l` | `ci-cnpg-ops` | `clusters.postgresql.cnpg.io` get/patch, `clusters/status` patch (`resourceNames: [saddallar-db]`), pods/pvc list, nodes get(cluster) | `cnpg-switchover`, `cnpg-hibernate`, `cnpg-resume` (Phase 6) |
| `…:project_env:1446548:dev-database-sche-q00g1a` | `ci-flyway-migrate` | `saddallar-db-rw` Service get, `saddallar-db-app` Secret get, jobs create/get/delete, pods/log get | `database-migrate` |
| `…:project_env:1446548:dev-backend-33ak8l` | `ci-backend-deploy` | deployments/services/ingresses/servicemonitors get·create·patch, configmaps/secrets get·list·create·patch·**delete**(prune) | `backend-deploy`, `backend-config-deploy` |
| `…:project_env:1446548:dev-redis-gqog8k` | `ci-redis-deploy` | redis deployment/service get·create·patch, secrets get·list·create·patch | `redis-deploy` |
| `…:project_env:1446548:dev-agent-server-pe58da` / `…dev-mcp-server-rg6ceb` | `ci-ai-deploy` | deployments/services/configmaps/secrets get·list·create·patch | `agent-deploy`, `mcp-deploy` |

`kafka-deploy`는 이 agent를 쓰지 않으므로(infra cluster의 in-cluster SA) 해당하지 않는다. 정확한 동사와 리소스 목록은 구현할 때 각 스크립트의 `kubectl` 호출과 렌더링된 manifest의 kind에서 다시 도출한다.

### 알려진 문제: "read-only" collector의 Job create 권한

namespace에서 Job을 만들 수 있으면 Pod spec으로 **namespace의 어떤 Secret이든 마운트해 읽을 수 있다.** runtime verifier의 collector Job 때문에 `jobs create`가 필요하므로, RBAC만으로는 verifier가 사실상 secret 접근 권한을 갖는다. 대응 방안:

- ValidatingAdmissionPolicy(Kubernetes 1.30 GA)로 `gitlab:ci_job` 그룹이 만드는 Job을 제한한다: 이미지는 collector digest만, Secret 참조는 `saddallar-db-monitor`만, 서비스계정 토큰 자동 마운트 금지, `app.kubernetes.io/name` 라벨 고정.
- Flyway Job용 정책도 같은 방식으로 분리한다(이미지 저장소 prefix, `saddallar-db-app`만).
- runtime cluster의 Kubernetes 버전을 확인한 뒤 확정한다.

## 기존 job이 깨질 지점

- 각 스크립트의 `can_i` preflight: 권한이 모자라면 **mutation 전에 실패**한다(fail-closed). 누락된 권한을 찾는 데 쓸 수 있다.
- `kubectl config use-context`: 영향 없음. context는 같고 신원만 바뀐다.
- server-side dry-run: apply와 같은 동사가 필요하다.
- `backend-config-deploy`의 live Deployment 조회, prune의 `delete`, `rollout status`(deployments watch).
- 노드 조회(cnpg preflight, verifier): ClusterRole과 ClusterRoleBinding이 필요하다.
- environment가 없는 상태에서 `access_as`를 켜면 env 그룹이 없으므로 쓰기 권한이 하나도 없다. **Phase 2(environment 도입)가 선행돼야 한다.**

## 단계적 전환 순서

1. Phase 2 environment가 Dev에 반영되고, 각 environment가 최소 한 번 생성됐는지 확인한다. slug를 확인한다.
2. Role/RoleBinding manifest를 Git에 추가하고(예: `k3s/runtime/rbac/ci-impersonation/`) 운영자가 적용한다. 아직 agentk SA로 동작하므로 **영향이 없다.**
3. job별 권한을 사전 점검한다:
   `kubectl auth can-i <verb> <resource> -n saddallar --as=gitlab:ci_job:0 --as-group=gitlab:ci_job --as-group=gitlab:project:1446548 --as-group=gitlab:project_env:1446548:<slug>`
   각 스크립트의 `can_i` 목록 전체를 이 방식으로 확인한다. read-only 기반 그룹만으로 `patch`/`delete`가 `no`인지도 확인한다.
4. (선택) ValidatingAdmissionPolicy를 `Warn`/`Audit`로 먼저 적용하고 위반 여부를 관찰한다.
5. **`main` 브랜치**의 agent 설정에 `access_as: { ci_job: {} }`를 추가한다.
6. job을 하나씩 수동 실행해 확인한다: `cnpg-verify` → `database-migrate` → `redis-deploy` → `backend-deploy` → `agent/mcp-deploy` → `cnpg-deploy`(설정만 바뀌는 재적용).
7. 롤백: `main`의 agent 설정에서 `access_as`를 제거하면 즉시 agentk SA 권한으로 돌아간다.
