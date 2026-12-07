# Runtime Deploy 운영 가이드

`ACTIVE_PROFILE`은 Git에 저장되는 Kubernetes desired state다. 배포 실행 정책은
Phase 7부터 job마다 고정돼 있고(`.gitlab/*.yml`), 전역 `RUNTIME_DEPLOY_MODE`는
없어졌다. 운영자가 바꾸는 것은 project CI/CD Variable `DEPLOY_FREEZE` 하나다.

| job | Dev push | `DEPLOY_FREEZE=true` |
|---|---|---|
| `backend-deploy`, `agent-deploy`, `mcp-deploy` | 자동 | manual |
| `database-migrate`, `redis-deploy`, `cnpg-deploy`, `kafka-deploy` | manual | manual |

전체 change matrix는 [ci-cd-refactor.md Phase 7](ci-cd-refactor.md#phase-7-배포-정책-확정-완료)에 있다.

## 운영 모드

| 상황 | `ACTIVE_PROFILE` | `DEPLOY_FREEZE` | Runtime EC2 | CI | Deploy |
|---|---|---|---|---|---|
| 평소 로컬 개발 (runtime OFF) | `low-cost` | `true` | OFF | test/build/ECR push 자동 | 모든 deploy가 manual로 대기 |
| 통합 테스트 | `low-cost` | 없음 | 필요한 CP/worker ON | test/build/ECR push 자동 | backend/agent/mcp 자동, migration은 수동 승인 |
| HA 테스트 | `ha` | 실험 중 `true` ([HA 실험 runbook](runbooks/ha-experiment.md)) | CP/app-01/app-02/app-03 ON | test/build/ECR push 자동 | 서비스별 3 replicas와 topology spread 적용 |
| 테스트 종료 후 비용 절감 | `low-cost` | 끄기 전에 `true` | 축소 배포 확인 후 app-02/app-03 또는 전체 runtime OFF | test/build/ECR push 자동 | 세 서비스 1 replica 적용 확인 |

**runtime이 꺼져 있는 동안에는 `DEPLOY_FREEZE=true`로 둔다.** 그렇지 않으면
app 변경 push마다 자동 배포가 cluster에 닿지 못해 실패(빨간 pipeline)한다.
DB가 hibernation 중이면 `db-schema-check`가 실패하므로 backend/mcp 배포도
진행되지 않는다.

migration이 포함된 push에서는 `database-migrate`가 manual이고, backend/mcp
자동 배포는 그 뒤에 온다. pipeline에 `migration-pending-notice` 경고가 붙는다.
migration을 승인하면 이어서 자동 배포된다.

## Profile 변경 명령

`ACTIVE_PROFILE`은 Git desired state이므로 파일을 변경한 뒤 MR을 통해 Dev에
반영한다. 허용값은 `low-cost`, `ha`뿐이다.

low-cost로 변경:

```bash
printf 'low-cost\n' > k3s/ACTIVE_PROFILE
git diff -- k3s/ACTIVE_PROFILE
git add k3s/ACTIVE_PROFILE
git commit -m "infra: switch runtime profile to low-cost"
git push origin <작업-브랜치>
```

HA로 변경:

```bash
printf 'ha\n' > k3s/ACTIVE_PROFILE
git diff -- k3s/ACTIVE_PROFILE
git add k3s/ACTIVE_PROFILE
git commit -m "infra: switch runtime profile to ha"
git push origin <작업-브랜치>
```

`ACTIVE_PROFILE` 변경은 Backend, Agent, MCP pipeline을 모두 실행한다. `ha`를
Dev에 반영하기 전에 CP와 app-01/app-02/app-03을 모두 준비한다.

## DEPLOY_FREEZE 켜기/끄기

`DEPLOY_FREEZE`는 Git에 commit하지 않고 GitLab project CI/CD Variable로
관리한다. 아래 명령은 `glab` 로그인과 project 변수 수정 권한이 필요하다.

```bash
glab variable set DEPLOY_FREEZE true      # 처음 만들 때 (이미 있으면 update)
glab variable update DEPLOY_FREEZE true   # 자동 배포 멈춤
glab variable update DEPLOY_FREEZE false  # 자동 배포 재개 (또는 glab variable delete DEPLOY_FREEZE)
glab variable get DEPLOY_FREEZE
```

변수 변경은 이후 생성되는 pipeline부터 적용된다. 이미 생성된 pipeline의 manual
job이 자동으로 바뀌지는 않는다. freeze 동안 manual로 남은 배포는 필요한 것만
`OPS_TARGET=<component>` reconcile pipeline으로 HEAD에 맞춘다.

자주 사용하는 조합:

| 전환 | 먼저 확인할 것 | 명령/변경 | 결과 |
|---|---|---|---|
| 로컬 개발 시작 (runtime OFF) | `ACTIVE_PROFILE=low-cost` 배포 완료 | `glab variable update DEPLOY_FREEZE true` | test/build 자동, 배포는 manual 대기 |
| 통합 테스트 시작 | 필요한 runtime node `Ready`, `cnpg-verify` PASS | `glab variable update DEPLOY_FREEZE false` | backend/agent/mcp 자동 배포 |
| HA 테스트 시작 | CP와 worker 3대 `Ready` | `ACTIVE_PROFILE=ha`를 MR로 반영 | 서비스별 3 replicas와 topology spread |
| HA 테스트 종료 | 세 서비스를 먼저 축소해야 함 | `ACTIVE_PROFILE=low-cost` 배포 후 freeze 켜기 | worker 종료 준비 완료 |

`RUNTIME_DEPLOY_MODE` project 변수가 남아 있다면 더 이상 쓰이지 않는다.
혼동을 막기 위해 삭제한다: `glab variable delete RUNTIME_DEPLOY_MODE`.

## Runtime 서버 재가동

1. 필요한 EC2를 시작한다. HA profile이면 CP와 app-01/app-02/app-03을 모두 시작한다.
2. `kubectl get nodes`로 필요한 node가 `Ready`인지 확인한다.
3. `k3s/ACTIVE_PROFILE`이 원하는 `low-cost` 또는 `ha`인지 확인한다.
4. DB를 hibernation했다면 `OPS_TASK=cnpg-resume`, `OPS_TASK=cnpg-verify` 순서로
   먼저 되살린다([EC2 전체 중지/시작 runbook](runbooks/ec2-stop-start.md)).
5. 꺼져 있던 동안 쌓인 변경은 서비스별 `OPS_TARGET=<component>` reconcile로
   HEAD에 맞춘다(밀린 migration이 있으면 `OPS_TARGET=flyway` 먼저).
   그 뒤 `glab variable update DEPLOY_FREEZE false`로 자동 배포를 재개한다.
6. 배포 상태를 확인한다.

```bash
kubectl get nodes
kubectl -n saddallar get deploy
kubectl -n saddallar get pods -o wide
```

## 서버 종료 전 절차

HA 테스트 후 worker를 줄일 때는 다음 순서를 지킨다.

1. `k3s/ACTIVE_PROFILE`을 `low-cost`로 변경한다.
2. 변경을 Git commit/MR/Dev merge로 반영한다.
3. 자동 또는 manual deploy를 완료한다.
4. Backend, Agent, MCP가 모두 `1/1`인지 확인한다.
5. 그 후 app-02/app-03 worker EC2를 중지한다.

Runtime 전체를 장기간 사용하지 않는다면 축소 배포 상태를 확인한 뒤 control
plane과 app-01을 포함한 runtime EC2 전체를 중지할 수 있다.
전체 중지/시작은 DB hibernation을 포함한
[EC2 전체 중지/시작 runbook](runbooks/ec2-stop-start.md)을 따른다(EC2는 terminate하지 않는다).

## 오래된 Pipeline

Runtime이 꺼져 있던 기간의 deploy job을 commit 순서대로 전부 재실행하지 않는다.
서버를 다시 켠 뒤 각 서비스에서 현재 Dev 상태에 대응하는 최신 적절한 deploy
job만 실행한다. 오래된 commit A/B/C의 deploy를 차례로 실행하면 이전 desired
state가 일시적으로 다시 적용될 수 있다.

현재 pipeline은 변경된 서비스만 해당 commit SHA image를 생성한다. 따라서 서로
다른 시점에 만들어진 Backend/Agent/MCP image를 하나의 임의 commit SHA로 묶어
배포하지 않는다.
