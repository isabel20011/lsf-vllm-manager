# LSF vLLM Controller 잔여 안정성 테스트

## 0. 사전 준비

대상: 전용 CPU 테스트 서비스. 운영 모델에는 수행하지 않는다. 프로젝트 루트에서 csh로 실행한다. 기존 GPU/CPU 서비스 및 다른 사용자 Job은 종료하지 않는다. 각 테스트의 Job ID는 직접 확인하여 치환한다. Controller는 기존과 동일한 계정, state 경로로 실행한다. 별도 터미널에서 Controller 로그를 관찰한다.

```csh
source /path/to/lsf/conf/cshrc.lsf
ps -ef | grep '[r]econcile.py'
bjobs -u all -w
kubectl get pods -n test
kubectl get deployment lsf-vllm-router -n test
cp ./lsf-controller-test/desired.yaml ./lsf-controller-test/desired.yaml.pretest
```

Controller 실행 명령 (기존 프로세스를 종료한 경우에만 실행):

```csh
python3 -u manager/reconcile.py \
  --desired ./lsf-controller-test/desired.yaml \
  --state ./lsf-controller-test/state.json \
  --wrapper wrapper/run_vllm.sh \
  --registry-dir ./registry \
  --apply --watch |& tee -a logs/controller-test.log
```

기존에 검증한 CPU 서비스 하나를 사용한다. 아래 예시 이름은 `qwen-cpu-test`이며 실제 이름으로 치환한다. 기존 profile, lsf_profile, env_profile, env, mode, gpu_count는 변경하지 않는다. 변경하면 identity/fingerprint 검증이 차단할 수 있다. `enabled: true` 유지. `replicas: 2`로 시작하고 두 Job 모두 RUN 및 Router 등록 완료를 확인한다. 제출 제한에 걸리면 로그를 확인하고 기존 시간 창이 만료될 때까지 기다린다. 테스트 편의상 제한을 변경할 경우 종료 후 복원한다.

상태 조회 공통 명령:

```csh
python3 -c 'import json; print(json.dumps(json.load(open("./lsf-controller-test/state.json"))["qwen-cpu-test"], indent=2))'
kubectl exec -n test deployment/lsf-vllm-router -c manager -- cat /config/backends.json
kubectl logs -n test deployment/lsf-vllm-router -c manager --timestamps --tail=100
```

설정 변경은 임시 파일을 검증한 뒤 교체한다.

```csh
cp ./lsf-controller-test/desired.yaml ./lsf-controller-test/desired.tmp
vi ./lsf-controller-test/desired.tmp
python3 -c 'import yaml; yaml.safe_load(open("./lsf-controller-test/desired.tmp")); print("YAML OK")'
# 위 명령 성공 확인 후에만 실행
mv ./lsf-controller-test/desired.tmp ./lsf-controller-test/desired.yaml
```

## 1. Scale-in 중 추론 요청 유지

목표: 2→1 축소 중 LiteLLM 경로의 요청 실패 여부 확인.

LiteLLM Pod 이름 및 테스트 alias를 확인한다. 아래는 Pod 내부에 curl이 있고 기존 테스트 alias가 `lsf-qwen-test`인 경우다. 인증이 필요하면 기존 승인된 인증 방식으로 헤더를 추가한다. 키를 로그에 남기지 않는다.

터미널 A:

```csh
kubectl exec -n test LITELLM_POD -- sh -c 'i=0; while [ "$i" -lt 90 ]; do date -u; curl -sS --max-time 20 -o /tmp/lsf-test-response.json -w "HTTP=%{http_code} time=%{time_total}\n" -H "Content-Type: application/json" -d '\''{"model":"lsf-qwen-test","messages":[{"role":"user","content":"Say hello"}],"max_tokens":16}'\'' http://127.0.0.1:4000/v1/chat/completions; i=$((i+1)); sleep 2; done'
```

터미널 B: 요청이 정상임을 확인하고 desired의 replicas를 2→1로 변경한다. 종료 대상 Job의 bjobs 상태와 Router backend 목록을 확인한다.

합격: 테스트 기간 HTTP 200 및 정상 응답, 남은 Job으로 추론 성공. HTTP 000/4xx/5xx 또는 timeout은 실패로 기록. 이 테스트는 짧은 요청 기준이며 장시간 streaming/in-flight 요청의 무중단 보장을 증명하지 않는다. 가능하면 별도로 streaming 요청을 시작한 후 축소하여 종료 여부도 기록한다.

## 2. Backend 제거와 bkill 순서

1번과 동시에 수행 가능. 별도 터미널에서 다음을 실행한다.

```csh
kubectl logs -n test deployment/lsf-vllm-router -c manager --timestamps -f
```

Controller 로그에서 SCALE_IN 대상 ID 확인 후:

```csh
ls -l ./registry/JOB_ID.drain
cat ./registry/JOB_ID.json
kubectl exec -n test deployment/lsf-vllm-router -c manager -- cat /config/backends.json
bjobs -a JOB_ID
```

Router 컨테이너 로그도 확인한다 (`kubectl get deployment ... -o yaml`로 실제 컨테이너 이름 확인).

합격: drain 생성 → manager config에서 해당 IP:port 제거 → Router reload 확인 → BKILL rc=0 → EXIT/DONE 확인 순서. RUN Job은 기본 60초 유예, PEND는 유예 없이 종료 가능. Router reload 확인 없이 config만 바뀌면 부분 합격. 현재 구현은 Router ACK나 in-flight 종료를 기다리지 않으므로 순서 보장은 별도 개선 필요.

## 3. 최신 코드 Self-healing

replicas: 1, enabled: true, 정상 RUN 및 추론 확인. state의 jobs에 등록된 테스트 Job만 종료한다.

```csh
bkill JOB_ID
bjobs -a JOB_ID
```

합격: TERMINAL 또는 MISSING_PENDING→STALE_REMOVED, 이후 SUBMITTED로 새 ID 등록, RUN 및 health/models/추론 정상. 이전 ID와 신규 ID 기록. rolling_submission_limit/cooldown은 설정에 따른 지연이며 즉시 실패로 판단하지 않는다.

## 4. Controller 중지 중 Job 종료

replicas: 1 상태에서 Controller를 실행한 터미널에서 Ctrl+C. 다른 Controller가 없는지 확인한다. Job 제출 중에는 중지하지 않는다.

```csh
ps -ef | grep '[r]econcile.py'
cp ./lsf-controller-test/state.json ./lsf-controller-test/state.json.test4.bak
bkill JOB_ID
bjobs -a JOB_ID
```

state에 이전 ID가 남아 있는 것은 정상이다. 0번 명령으로 Controller 재실행. state를 삭제하지 않는다.

합격: 기존 종료 ID 자동 제거, 신규 Job 1개만 생성, 추론 정상. STATUS UNKNOWN이 지속되면 bjobs -a 및 bhist -l 결과 확인. MISSING 확인은 기본 3회 연속이며 전체 반복 주기는 처리 시간+10초다.

## 5. Controller 중복 실행 차단

기존 Controller가 실행 중인 상태에서 다른 터미널에서 동일 state 경로로 dry-run 실행한다.

```csh
python3 -u manager/reconcile.py --desired ./lsf-controller-test/desired.yaml --state ./lsf-controller-test/state.json --wrapper wrapper/run_vllm.sh --registry-dir ./registry
```

합격: flock 획득 실패 (BlockingIOError 등)로 두 번째 프로세스 종료. 기존 Controller 및 Job은 정상 유지. state.lock 삭제 금지. 이 테스트는 동일 호스트 기준이며 NFS 다중 호스트 락 검증은 별도 필요.

## 6. Registry GC 안전성

정상 RUN Job 및 가능하면 전용 테스트 PEND Job의 registry 파일 존재 여부를 확인한다. PEND Job은 Runner 미실행으로 JSON이 없을 수 있으므로 없으면 N/A 처리한다. 가짜 Job ID나 운영 파일을 만들지 않는다.

```csh
ls -l ./registry/JOB_ID.json
cat ./registry/JOB_ID.json
bjobs -a JOB_ID
cat ./lsf-controller-test/state.gc.json
```

GC는 기본 300초 간격, 종료/부재 확인 후 최소 3600초 및 3회 관찰 조건이다. 최소 65~75분 이상 정상 RUN Job의 registry가 유지되는지 관찰한다. 종료된 테스트 Job의 JSON은 조건 충족 후 삭제되는지 확인한다. GC 주기는 처리 시간에 따라 늦어질 수 있다.

합격: RUN/PEND Job의 기존 JSON 유지, 종료된 Job만 삭제, REGISTRY_REMOVED 로그 확인. 권한 오류/GC_SKIP 확인. 자동 삭제는 이미 확인했으므로 이번에는 정상 파일 보존에 집중한다.

## 7. YAML 오류 후 복구

주의: Controller 전체 서비스의 해당 주기 처리가 중단되므로 전용 테스트 환경에서만 수행. 정상 desired 백업 후 문법 오류를 의도적으로 만든다.

```csh
cp ./lsf-controller-test/desired.yaml ./lsf-controller-test/desired.yaml.valid
printf 'services: [\n' > ./lsf-controller-test/desired.invalid
mv ./lsf-controller-test/desired.invalid ./lsf-controller-test/desired.yaml
```

다음 주기 RECONCILE FAILED 로그 확인. 기존 Job은 유지되어야 한다. 즉시 복원:

```csh
cp ./lsf-controller-test/desired.yaml.valid ./lsf-controller-test/desired.restore
mv ./lsf-controller-test/desired.restore ./lsf-controller-test/desired.yaml
```

합격: Controller 프로세스 생존, 정상 YAML 복원 후 STATE 로그 재개, 불필요한 Job 제출/종료 없음. 기존 추론 정상.

## 8. 24시간 안정성

테스트 서비스 replicas 1~2 유지. 승인된 장시간 실행 환경에서 Controller를 유지한다. 시작/종료 및 중간에 다음 명령을 실행한다.

```csh
date
ps -ef | grep '[r]econcile.py'
bjobs -u all -w
kubectl get pods -n test
kubectl exec -n test deployment/lsf-vllm-router -c manager -- cat /config/backends.json
du -sh logs registry ./lsf-controller-test
grep -E 'ERROR|WARNING|SUBMITTED|BKILL|STALE_REMOVED|REGISTRY_REMOVED' logs/controller-test.log | tail -100
```

STATE 로그 시간 간격, 예상치 못한 제출, uncertain, STATUS UNKNOWN, 반복 오류, 디스크 증가, Pod 재시작 횟수 및 추론 응답을 기록한다. 합격: 의도한 replica 유지, 중복 Job 없음, 지속적 오류 없음, 정상 추론, 로그/registry 증가량 확인. Controller 자체 장애 자동 재시작은 아직 구현되지 않았으므로 별도 검증 대상이다.

## 종료 및 복원

테스트 서비스만 enabled:true / replicas:0으로 변경하고 모든 관리 Job 종료 확인. 기존 운영 설정은 백업과 비교하여 필요한 항목만 복원한다. state.json 및 registry 전체를 삭제하지 않는다. 정상 설정 복원 후 기존 서비스가 재배포될 수 있으므로 의도한 replicas인지 확인한다.

## 결과 기록

| ID | 테스트 | 결과(PASS/FAIL/N/A) | Job ID / 로그 / 특이사항 |
|---|---|---|---|
| 1 | Scale-in 중 추론 | | |
| 2 | Backend 제거 순서 | | |
| 3 | Self-healing | | |
| 4 | 중지 중 Job 종료 | | |
| 5 | 중복 Controller | | |
| 6 | GC 안전성 | | |
| 7 | YAML 오류 복구 | | |
| 8 | 24시간 안정성 | | |

작성 기준: 대화에서 확인한 reconcile.py 로직 및 기존 test 환경. 실제 HPC에서 명령 실행 검증은 하지 않았으며 Pod 이름, 모델 alias, 인증 및 서비스명은 현장 값에 맞게 변경해야 한다.
