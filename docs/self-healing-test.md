# LSF Self-healing MVP 검증 절차

## 범위
기존 Router/Manager 및 LiteLLM YAML 유지. 별도 이미지 빌드 없음.
첫 검증은 이미 bsub가 성공한 LSF 제출 호스트에서 동일 계정으로 실행한다.
Kubernetes 내부 bsub 권한/UID/인증은 별도 검증 후 Controller Pod로 이전한다.
Controller는 자신이 제출한 Job만 관리하며 수동 Job을 인수하거나 종료하지 않는다.
RUN 상태이나 HTTP unhealthy인 Job의 강제 교체, 자동 scale-in, HA는 미구현.
아래 명령은 Bash 기준이며 LSF 환경을 먼저 source한다.

## STEP 1 — 준비
기존 settings.csh를 백업하고 최신 소스를 동일 공유 경로에 반영한다.
기존 Router Deployment 및 LiteLLM Pod는 test namespace에서 유지한다.

```bash
lsid
bjobs
which csh
python3 --version
csh -n wrapper/run_vllm.sh
python3 -m py_compile manager/reconcile.py
kubectl get pods -n test
```

## STEP 2 — submit-only 검증
```bash
csh wrapper/run_vllm.sh cpu qwen2.5-0.5b-cpu --submit-only
```
실제 profile 이름 사용. SUBMITTED_JOB_ID=숫자 출력 후 종료되어야 한다.
bjobs -l JOBID, bpeek -f JOBID, logs/JOBID.log 확인.
Router 및 LiteLLM 추론 확인 후 이 수동 테스트 Job만 bkill JOBID.
기존 운영 Job은 종료하지 않는다.

## STEP 3 — Desired State 준비 및 dry-run
```bash
mkdir -p "$HOME/lsf-controller-test"
chmod 700 "$HOME/lsf-controller-test"
cp manager/desired.example.json "$HOME/lsf-controller-test/desired.json"
vi "$HOME/lsf-controller-test/desired.json"
```
profile 실제 값, enabled true, replicas 1. max_submissions는 초기 제출 포함
누적 제출 예산이며 retry_seconds는 제출 간 최소 간격이다.
기존 수동 Job은 계산하지 않으므로 테스트 자원 여유 확인.

```bash
python3 manager/reconcile.py --desired "$HOME/lsf-controller-test/desired.json" --state "$HOME/lsf-controller-test/state.json" --wrapper wrapper/run_vllm.sh
```
WOULD SUBMIT 출력, 실제 Job 생성 없음.

## STEP 4 — 자동 제출
```bash
python3 -u manager/reconcile.py --desired "$HOME/lsf-controller-test/desired.json" --state "$HOME/lsf-controller-test/state.json" --wrapper wrapper/run_vllm.sh --apply --watch
```
별도 터미널에서 bjobs 및 state.json 확인. SUBMITTED 로그와 Job ID 일치.
PEND 중에도 active=1, 중복 제출 없음. RUN 이후 Router 등록 확인.
```bash
kubectl logs -n test deploy/lsf-vllm-router -c manager
kubectl exec -n test deploy/lsf-vllm-router -c manager -- cat /config/backends.json
```
LiteLLM Pod 내부에서 기존 인증 키를 사용:
```bash
curl -i http://localhost:4000/v1/chat/completions -H "Authorization: Bearer $TEST_KEY" -H 'Content-Type: application/json' -d '{"model":"lsf-qwen-test","messages":[{"role":"user","content":"What is 1+1?"}],"max_tokens":32}'
```

## STEP 5 — 장애 복구
state.json의 controller 소유 테스트 Job ID만 bkill JOBID.
bjobs -a -noheader -o stat JOBID가 EXIT 또는 DONE인지 확인.
Controller가 새 ID 제출, PEND 중 중복 없음, RUN 및 Router health 통과 후
동일 LiteLLM alias 추론 성공. LiteLLM rollout restart 불필요.
단일 Replica에서는 복구 중 서비스 중단이 발생한다.
종료 이력이 사라지거나 bjobs 실패 시 안전하게 제출을 보류한다.

## STEP 6 — Replica 증가 및 재시작
desired.json replicas를 2로 수정 (가능하면 임시 파일 작성 후 mv).
추가 Job 하나만 제출되는지 확인. 누적 예산 충분해야 한다.
Controller Ctrl+C 후 동일 state 경로로 STEP 4 재실행.
기존 Job ID 유지 및 중복 제출 없음 확인.
두 번째 Controller는 동일 lock 경로에서 실행 실패해야 한다.
서로 다른 호스트/경로에서 동시 실행하지 않는다.

## STEP 7 — 의도적 중지 및 실패 안전성
enabled=false 저장, DISABLED 로그 확인 후 controller 소유 Job만 bkill.
새 Job 미생성 확인. replicas 감소만으로 기존 Job을 종료하지 않는다.
max_submissions 도달 시 추가 제출 없음. 예산은 자동 초기화되지 않는다.
SUBMISSION BLOCKED 또는 uncertain=true이면 Controller를 중지하고 bjobs,
bhist, 로그로 실제 제출 여부 확인. 실제 Job이 있다면 state의 jobs에 ID를
정확히 반영하고, 제출되지 않았음이 확인된 경우에만 uncertain=false로
수정한다. 상태 파일 백업 필수. 확인 없이 state 삭제 금지.
상태 조회 오류 시 STATUS UNKNOWN 및 신규 제출 없음 확인.

## STEP 8 — 정리 및 다음 단계
enabled=false, Controller 종료, 소유 테스트 Job만 종료.
state/desired 파일은 감사 및 재시작용으로 보존한다.
기존 Router/LiteLLM 설정은 유지한다.
검증 결과: submit-only, PEND 중복 방지, EXIT 복구, 추론 복구,
replicas 증가, 재시작, 중지, 실패 안전성 각각 기록.
다음 단계: K3s Pod에서 동일 LSF 계정/UID로 bsub 및 파일 쓰기 검증,
지속 상태 볼륨, 단일 writer 보장, RUN-unhealthy 정책, GPU 검증.
