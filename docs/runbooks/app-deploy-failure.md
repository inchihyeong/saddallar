# Runbook: 앱 자동 배포 실패와 되돌리기 (backend / agent / mcp)

Phase 7부터 Dev push에서 `backend-deploy`, `agent-deploy`, `mcp-deploy`가 자동으로 실행된다(`DEPLOY_FREEZE=true`면 manual). 자동화는 실패를 감지하고 멈출 뿐이며 **자동 rollback은 없다.** 되돌리기의 기본 경로는 Git revert MR이다.

## 1. 배포 job이 "성공"하는 조건

`deploy-backend-runtime.sh` / `deploy-ai-runtime.sh` → `verify-app-rollout.sh`(읽기 전용):

1. apply 전: RBAC preflight(`get pods/proxy` 포함). 검증할 수 없는 배포는 시작하지 않는다.
2. `kubectl rollout status` (180초).
3. Deployment가 최신 generation을 관찰했고, 모든 replica가 updated/ready/available이며 이전 ReplicaSet의 Pod가 남아 있지 않다.
4. 현재 ReplicaSet의 모든 Pod가 Running/Ready이고, **container status의 이미지**가 이 pipeline의 이미지(`…:${CI_COMMIT_SHA}`)이며, `restartCount == 0`이다.
5. API server Pod proxy로 HTTP 2xx를 받는다(exec, port-forward, 추가 Pod 없음):
   - backend: `/actuator/health/readiness`, `/actuator/health/deploydb`, `/actuator/health/deployredis` (management 포트)
   - agent-server, agent-worker, mcp-server: `/health`

`deploydb`/`deployredis`는 배포 확인 전용 health group이다(`k3s/backend/base/deployment.yaml`의 env). `show-details: never`에서는 `/actuator/health/db` 같은 component 경로가 404를 반환하므로(Spring Boot 4.1.1 `HealthEndpointSupport`: component 미노출이면 root가 아닌 경로는 null), group 경로를 쓴다. group은 세부 정보 없이 UP/DOWN만 반환한다. **readiness group에는 넣지 않는다**: DB 장애 때 모든 Backend Pod가 Service에서 빠지는 것을 막기 위해서다(HA 실험 원칙).

## 2. 실패했을 때 cluster 상태

- **새 Pod가 Ready가 되지 못한 경우**(이미지 pull 실패, 기동 실패, readiness 실패): strategy가 기본 RollingUpdate이고, replicas 1(low-cost)이나 3(ha)에서 `maxUnavailable`이 0으로 내림되고 `maxSurge`가 1이다. 그래서 **이전 Pod가 계속 서비스한다.** job은 180초 뒤 실패한다. Deployment는 새 이미지를 가리킨 채 남고, controller는 `progressDeadlineSeconds`(기본 600초)까지 계속 시도한 뒤 `ProgressDeadlineExceeded`로 표시한다. 서비스 영향은 없지만 desired state와 실제가 어긋난 상태다.
- **새 Pod가 Ready가 된 뒤 문제가 드러난 경우**(재시작, DB/Redis group DOWN, health 실패): rollout은 이미 끝났으므로 **이전 Pod는 없다.** 새 버전이 서비스 중이다. job 실패는 "검증하지 못했다"는 뜻이다. 서비스 영향을 바로 확인한다.
- **superseded(주황 경고, exit 3)**: 더 새로운 Dev 커밋이 이 component의 desired state를 바꿨으므로 이 job은 아무것도 배포하지 않았다. 새 pipeline의 배포를 확인하면 된다. 실패가 아니다.

## 3. 판단 순서

1. job 로그의 `App rollout verification:` 줄과 진단(Pod, ReplicaSet, events, 현재/이전 로그)을 확인한다.
2. 서비스 상태를 확인한다(읽기 전용):

   ```bash
   kubectl -n saddallar rollout status deployment/<name> --timeout=5s
   kubectl -n saddallar get deploy,rs,pods -l app=<name> -o wide
   kubectl -n saddallar get events --sort-by=.lastTimestamp | tail -30
   ```

3. 원인이 일시적이면(노드, 이미지 pull, DB/Redis 순간 장애) **같은 pipeline의 job을 retry**한다. 그 사이 더 새로운 배포나 desired state 변경이 없었다면 outdated 방지와 guard를 통과한다(있었다면 새 pipeline의 결과를 따른다).
4. 코드나 설정 문제면 4절의 revert를 한다.

## 4. 되돌리기: Git revert MR (기본 경로)

1. 문제 커밋을 revert하는 브랜치를 만들고 Dev로 MR을 연다.

   ```bash
   git switch -c revert/<short-sha> origin/Dev
   git revert <bad-commit-sha>
   git push origin revert/<short-sha>
   ```

2. MR pipeline(검증)이 통과하면 merge한다.
3. Dev push pipeline이 build → 자동 배포한다. 새 커밋이므로 guard와 outdated 방지에 걸리지 않는다.
4. 배포 job의 `App rollout verified:` 줄을 확인한다.

**소요 시간(추정)**: 최근 Dev push pipeline 30개의 실행 시간은 약 5–9분(최대 약 11.5분)이다. MR pipeline, 리뷰·merge, Dev pipeline을 합쳐 **대략 15–20분**이 걸린다. migration이 포함된 커밋은 되돌리지 않는다(Flyway는 forward-only). 앱 코드만 revert하고, 스키마는 새 forward migration으로 맞춘다.

## 5. 쓰지 않는 경로와 이유

- **Environment 페이지의 Rollback / Re-deploy 버튼**: 이전 배포 job을 retry하는 기능이다. 이 프로젝트는 "Allow job retries for rollback deployments"를 껐으므로 쓸 수 없다. 켜더라도 이전 SHA의 job은 latest desired-state guard에서 superseded(exit 3)로 끝나 아무것도 배포하지 않는다.
- **이전 pipeline의 deploy job 재실행**: "Prevent outdated deployment jobs"와 guard가 막는다.
- **`kubectl rollout undo` / `kubectl set image`**: Git 밖의 변경이다. 다음 배포 때 덮어써지고, 어떤 job이 무엇을 바꿨는지 추적이 끊긴다. 사용하지 않는다.

## 6. 긴급 대안 (제안만, 미구현)

revert MR의 15–20분도 길다면 후보는 다음과 같다.

- `OPS_TASK=app-image-pin`(가칭): `OPS_TARGET_COMPONENT`와 `OPS_IMAGE_SHA`를 받아, **현재 HEAD의 manifest**에 이전 SHA 이미지만 넣어 배포한다. 조건:
  - 이미지가 ECR에 남아 있어야 한다. 먼저 lifecycle 정책을 확인한다(읽기 전용: `aws ecr get-lifecycle-policy --repository-name 4dollar/backend`).
  - `OPS_CONFIRM` 필수.
  - 같은 environment에 기록해 이력이 남게 한다.
  - Git과 어긋난 상태이므로 revert MR이 반영될 때까지만 쓰는 임시 조치다.
- 구현 여부는 팀이 정한다. 그 전에는 4절이 유일한 경로다.
