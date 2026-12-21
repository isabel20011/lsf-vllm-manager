# Controller 안정화 1차 검증

기존 CPU PoC, Router, LiteLLM 유지. 이번 변경은 만료 Job 처리, rolling 제출 제한, 상태 검증 및 timestamp 로그에 한정한다. RUN-unhealthy 강제 종료, 연속 실패 기반 backoff, 불확실 제출 자동 복원, Registry 삭제, K8s 이관은 후속 단계다. 실제 LSF 출력 형식 및 권한은 현장 검증 필요.

## 1. 준비
기존 Controller를 종료하고 동일 프로젝트 경로에서 settings.csh, desired.json, state.json을 백업한다. 기존 Job을 삭제하거나 state를 초기화하지 않는다. 최신 소스를 반영한다.
```bash
python3 -m py_compile manager/reconcile.py manager/watch.py
python3 -m unittest discover -s tests -p test_controller_stability.py -v
lsid
bjobs -u all -noheader -o "jobid stat"
```
LSF 전체 활성 Job 조회 권한 및 출력 형식 확인. 권한이 없거나 예상 형식과 다르면 자동 삭제하지 않는다.

## 2. 설정
기존 desired.json 유지 가능. max_submissions는 이제 누적 한도가 아니라 submission_window_seconds 내 제출 시도 한도이다. 기본 5회/3600초, missing_confirmations=3, retry_seconds=30. 기존 attempts는 유지하고 과거 마지막 제출 시각만 새 window에 이관한다. 운영 자원에 맞춰 한도를 승인 후 조정한다.

## 3. Dry-run 및 실행
```bash
python3 -u manager/reconcile.py --desired ./lsf-controller-test/desired.json --state ./lsf-controller-test/state.json --wrapper wrapper/run_vllm.sh
```
dry-run은 상태를 저장하지 않는다. 실제 적용:
```bash
mkdir -p logs
set -o pipefail
TZ=Asia/Seoul python3 -u manager/reconcile.py --desired ./lsf-controller-test/desired.json --state ./lsf-controller-test/state.json --wrapper wrapper/run_vllm.sh --apply --watch 2>&1 | tee -a logs/controller.log
```
Bash 기준. 로그에는 ISO 형태의 시각과 UTC offset이 표시된다. tee 파일 rotation은 별도 운영 설정 필요.

## 4. 검증
- 기존 활성 Job 유지, 중복 제출 없음.
- 종료 이력이 만료된 것으로 확인된 테스트 Job이 state에 남은 경우: bjobs 및 bhist 명시적 not-found, 독립 활성 목록에서 부재가 확인되어야 MISSING_PENDING 후 3회 연속 확인 시 STALE_REMOVED. 조회 오류가 있으면 STATUS UNKNOWN으로 보류한다. 실제 LSF 메시지가 다르면 원문을 기록하고 패턴을 검토한다. 임의 Job ID를 state에 추가하지 않는다.
- enabled=false에서도 종료 Job 정리, 신규 제출 없음.
- 누적 attempts가 5 이상이어도 최근 window 예산이 남으면 scale-out 가능. 최근 한도 도달 시 rolling_submission_limit 로그, 시간 경과 후 자동 해제.
- 잘못된 desired JSON은 cycle 중단 및 오류 로그, 정상 파일 복원 후 재개.
- Controller 재시작 후 동일 state 사용, 중복 실행 방지.
- 기존 Router/LiteLLM 추론 재검증.

## 5. Discovery 로그
기존 ConfigMap 생성 방식을 유지하여 watch.py를 반영하고 test namespace Router Deployment를 재시작한다. ConfigMap에 다른 키가 있다면 보존한다. 단일 Router 재시작 중 일시 서비스 중단 가능.
```bash
kubectl logs -n test deploy/lsf-vllm-router -c manager --timestamps
```
Controller와 Discovery 로그의 timezone은 실행 환경에 따르며, TZ 설정으로 통일 가능.

## 6. 제한 및 롤백
불확실 제출은 계속 수동 확인 필요. Job ID 재사용 및 legacy state의 소유권은 완전히 검증하지 못한다. 상태 파일 유실 시 자동 복원하지 않는다. 기존 state를 백업하고 이전 버전으로 되돌릴 때 신규 제출 Job ID가 누락되지 않도록 현재 state를 보존한다. 실제 환경 테스트 전 운영 GPU에 적용하지 않는다.
