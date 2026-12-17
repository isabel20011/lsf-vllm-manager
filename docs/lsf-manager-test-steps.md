# LSF Manager 실제 테스트 진행 순서

모든 Kubernetes 테스트는 test namespace에서 진행한다. 기존 운영 리소스는 변경하지 않는다. 명령은 Bash 기준이다.

## STEP 0. 준비 및 YAML 수정

최신 프로젝트를 반입하고 프로젝트 루트로 이동한다.

```bash
kubectl get namespace test
kubectl get nodes
cp deploy/lsf-manager-test.yaml manager-local.yaml
cp deploy/lsf-router-test.yaml router-local.yaml
vi manager-local.yaml
vi router-local.yaml
```

두 YAML에서 다음 placeholder를 실제 값으로 변경한다.

| 항목 | 값 |
|---|---|
| REPLACE_NODE | NFS 마운트된 Worker Node 이름 |
| REPLACE_PYTHON_IMAGE | Bash와 Python 3.8+가 있는 glibc 기반 x86_64 이미지 |
| /REPLACE_LSF_ROOT | LSF 설치 root (conf 및 버전별 bin/lib/etc 포함) |
| /REPLACE_REGISTRY_PATH | JOBID.json이 있는 registry 절대경로 |
| REPLACE_EXECUTION_CIDRS | 허용된 LSF 실행 노드 CIDR (단일 IP는 /32) |

LSF root의 hostPath와 mountPath는 동일하게 유지한다. Router 이미지 주소는 필요시 사내 레지스트리 주소로 변경한다. 내부 경로와 IP는 공개 저장소에 커밋하지 않는다.

## STEP 1. Manager 코드 ConfigMap 생성

```bash
kubectl create configmap lsf-manager-code \
  --from-file=watch.py=manager/watch.py \
  -n test --dry-run=client -o yaml | kubectl apply -f -
```

## STEP 2. Manager 테스트 Pod 배포

```bash
kubectl apply --dry-run=server -f manager-local.yaml
kubectl apply -f manager-local.yaml
kubectl get pod -n test lsf-manager-test -o wide
kubectl exec -it -n test lsf-manager-test -- /bin/bash
```

## STEP 3. Pod 내부 LSF Client 검증

Pod 내부에서 실행한다.

```bash
python3 --version
id
source "$LSF_PROFILE"
which bjobs
ldd "$(which bjobs)" | grep 'not found'
lsid
bjobs
ls -al /registry
```

성공 기준: Python 3.8+, bjobs 경로 확인, ldd 누락 라이브러리 없음, lsid 및 bjobs 정상, registry 조회 가능.

실제 실행 중인 CPU Job을 대상으로 다음도 확인한다. JOBID, EXECUTION_HOSTNAME, HOST, PORT는 실제 값으로 치환한다.

```bash
cat /registry/JOBID.json
bjobs -noheader -o "stat exec_host" JOBID
getent hosts EXECUTION_HOSTNAME
python3 -c "import socket; print(socket.gethostbyname_ex('EXECUTION_HOSTNAME'))"
python3 -c "import urllib.request; print(urllib.request.urlopen('http://HOST:PORT/health',timeout=5).status)"
python3 -c "import urllib.request; print(urllib.request.urlopen('http://HOST:PORT/v1/models',timeout=5).read().decode())"
```

Job이 없다면 LSF submission host에서 기존 wrapper로 CPU 모델을 실행한다. Wrapper가 실시간 로그를 표시하는 동안 bjobs는 별도 터미널에서 실행한다.

```bash
csh wrapper/run_vllm.sh cpu PROFILE_NAME
bjobs
```

## STEP 4. Manager 단독 Discovery

LSF 환경을 source한 Pod shell에서:

```bash
python3 -u /app/watch.py
```

별도 터미널에서:

```bash
kubectl exec -n test lsf-manager-test -- cat /config/backends.json
kubectl exec -n test lsf-manager-test -- python3 -m json.tool /config/backends.json
```

초기 sentinel 이후 실제 CPU 모델 IP, port, model ID가 PUBLISHED 로그 및 JSON에 나타나야 한다. EXCLUDED 로그가 발생하면 Job 상태, DNS, CIDR, HTTP 응답을 확인한다. 단독 테스트 종료 시 Ctrl+C 후 exit.

## STEP 5. Router + Manager 통합 배포

```bash
kubectl delete pod lsf-manager-test -n test
kubectl apply --dry-run=server -f router-local.yaml
kubectl apply -f router-local.yaml
kubectl get pod -n test -l app=lsf-vllm-router
kubectl logs -n test deploy/lsf-vllm-router -c manager
kubectl logs -n test deploy/lsf-vllm-router -c router
kubectl exec -n test deploy/lsf-vllm-router -c manager -- cat /config/backends.json
kubectl port-forward -n test svc/lsf-vllm-router 18002:8000
```

별도 터미널에서 실제 model ID를 사용해 테스트한다.

```bash
curl -i http://localhost:18002/health
curl -i http://localhost:18002/v1/models
curl -i http://localhost:18002/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"qwen2.5-0.5b-cpu","messages":[{"role":"user","content":"What is 1+1?"}],"max_tokens":32}'
```

성공 기준: Pod 2/2 Running, Manager가 실제 backend 자동 등록, Router가 JSON 변경 반영, 추론 HTTP 200 및 실제 응답.

## STEP 6. 자동 등록 및 제거

### 6.0 테스트 작업 개요

STEP 5는 이미 실행 중인 모델의 Discovery 및 Router 추론 연결을 검증한다. STEP 6은 Router와 Manager를 재시작하지 않고 LSF Job의 변경을 자동 반영하는지 검증한다.

| 테스트 | 검증 목적 | 구분 |
|---|---|---|
| TEST 1 | 신규 Job 자동 등록 | 필수 |
| TEST 2 | 동일 모델의 다중 Backend 요청 분산 | 권장 |
| TEST 3 | 종료된 Job 자동 제거 및 남은 Backend 추론 | 필수 |
| TEST 4 | 모든 Backend 종료 시 sentinel 전환 | 필수 |
| TEST 5 | 신규 Job 제출 후 서비스 복구 | 필수 |

시나리오: Job A 실행 중 → Job B 추가 → A/B 요청 분산 → A 종료 → B 종료 → Job C 제출 및 추론 복구.

CPU 자원이 부족하면 다중 Backend 검증은 추후 진행하고 단일 Job의 제거 및 재등록부터 검증할 수 있다. 이 경우 다중 Backend 및 잔여 Backend 서비스 유지 검증은 미완료로 기록한다.

### 6.1 사전 준비

STEP 5 성공 상태에서 시작한다. 모든 Kubernetes 명령은 test namespace에서 실행한다. 테스트 전용 Job만 종료하며 운영 Job은 변경하지 않는다.

K3s 관리 서버에서 Pod UID와 컨테이너 Restart Count를 기록한다.

```bash
kubectl get pod -n test -l app=lsf-vllm-router -o custom-columns='NAME:.metadata.name,UID:.metadata.uid,RESTART:.status.containerStatuses[*].restartCount'
```

별도 터미널에서 Manager 로그와 port-forward를 유지한다. 기존 port-forward가 있으면 재사용한다.

```bash
kubectl logs -f -n test deploy/lsf-vllm-router -c manager
```

```bash
kubectl port-forward -n test svc/lsf-vllm-router 18002:8000
```

LSF submission host에서 bjobs로 기존 테스트 Job A의 ID를 기록한다. 최신 wrapper는 -W 00:30을 전달하지 않는다. Queue/Application의 RUNLIMIT은 여전히 적용될 수 있으므로 bjobs -l JOBID 및 bqueues -l QUEUE로 확인한다. 각 테스트에서 RUN 상태를 재확인한다.

Wrapper는 제출 후 자동으로 bpeek -f를 실행하고 반환 시 5초 후 Job 상태를 다시 확인한다. RUN이면 재연결하며 Ctrl+C는 로컬 모니터링만 중단한다. 다음 명령은 별도 터미널에서 실행하거나 모니터링 종료 후 실행한다. 재연결 시 이전 로그가 반복될 수 있다.

Registry는 settings.csh의 shared_root/registry에 생성된다. 프로젝트 전체를 /registry에 마운트한 환경에서는 manager-local.yaml과 router-local.yaml의 Manager env에 REGISTRY_DIR=/registry/registry를 지정해야 한다. Registry 디렉토리만 마운트한 경우 기본값 /registry를 사용한다.

이후 PROFILE_NAME, JOB_A_ID, JOB_B_ID는 실제 값으로 치환한다. 추론 예시의 qwen2.5-0.5b-cpu 역시 실제 served model ID로 변경한다.

### 6.2 TEST 1 — 신규 Backend 자동 등록 (필수)

LSF submission host에서 동일 프로파일의 Job B를 추가 제출한다.

```bash
csh wrapper/run_vllm.sh cpu PROFILE_NAME
bjobs
```

A와 B가 RUN 상태인지 확인하고 shared_root/registry에서 두 Job ID의 JSON을 확인한다. K3s 관리 서버에서:

```bash
kubectl exec -n test deploy/lsf-vllm-router -c manager -- cat /config/backends.json
kubectl exec -n test deploy/lsf-vllm-router -c router -- cat /config/backends.json
curl -i http://localhost:18002/v1/models
```

예상 JSON (주소는 예시):

```json
{
  "service_discovery": "static",
  "routing_logic": "roundrobin",
  "static_backends": "http://192.0.2.10:11955,http://192.0.2.20:11956",
  "static_models": "qwen2.5-0.5b-cpu,qwen2.5-0.5b-cpu",
  "static_model_types": "chat,chat"
}
```

Manager polling은 기본 5초이나 모델 로딩, LSF 조회, Router reload 시간이 추가된다. /v1/models에서 동일 모델 ID가 하나만 보이더라도 Backend 개수가 하나라는 의미는 아니다.

성공 기준: 두 주소가 자동 등록되고 Router 추론이 정상이며 Pod 재시작이 없다.

### 6.3 TEST 2 — Load Balancing (권장)

두 Job이 동일 모델을 제공하는 상태에서 Bash 터미널로 순차 요청 6회를 전송한다.

```bash
for i in $(seq 1 6); do
  echo "Request $i"
  curl -sS -w '\nHTTP %{http_code}\n' http://localhost:18002/v1/chat/completions -H 'Content-Type: application/json' -d "{\"model\":\"qwen2.5-0.5b-cpu\",\"messages\":[{\"role\":\"user\",\"content\":\"Test request $i\"}],\"max_tokens\":16}"
done
```

LSF submission host에서 각 Job의 로그를 별도 터미널로 확인한다 (shared_root 기준).

```bash
tail -f logs/JOB_A_ID.log
tail -f logs/JOB_B_ID.log
```

필요시 .error 파일 (이전 Job은 .out/.err) 또는 Router 요청 로그도 확인한다. POST /v1/chat/completions 요청이 양쪽 엔진에 전달되는지 확인한다. 기존 로그 및 health probe와 혼동하지 않도록 테스트 시간대의 요청을 비교한다.

성공 기준: 모든 테스트 요청이 HTTP 200이며 두 엔진 모두 실제 요청을 처리한다. 정확한 최초 배정 순서는 보장하지 않는다.

### 6.4 TEST 3 — 종료된 Backend 자동 제거 (필수)

테스트 Job ID를 확인한 뒤 A만 종료한다.

```bash
bjobs
bkill JOB_A_ID
bjobs
```

B가 RUN 상태인지 확인한다. K3s 관리 서버에서:

```bash
kubectl exec -n test deploy/lsf-vllm-router -c manager -- cat /config/backends.json
curl -i http://localhost:18002/v1/chat/completions -H 'Content-Type: application/json' -d '{"model":"qwen2.5-0.5b-cpu","messages":[{"role":"user","content":"What is 1+1?"}],"max_tokens":32}'
```

성공 기준: A의 주소만 제거되고 B의 주소가 유지되며, Router reload 이후 추론 HTTP 200 및 실제 응답을 확인한다. Registry 파일 자체는 삭제되지 않아도 정상이다. 제거 반영 전 일시적인 요청 실패가 가능하므로 무중단 보장을 의미하지 않는다.

### 6.5 TEST 4 — 모든 Backend 종료 (필수)

다른 유효한 테스트 Backend가 없는 상태에서 남은 B를 종료한다.

```bash
bkill JOB_B_ID
bjobs
```

K3s 관리 서버에서:

```bash
kubectl exec -n test deploy/lsf-vllm-router -c manager -- cat /config/backends.json
kubectl get pod -n test -l app=lsf-vllm-router
curl -i http://localhost:18002/health
curl -i http://localhost:18002/v1/models
curl -i http://localhost:18002/v1/chat/completions -H 'Content-Type: application/json' -d '{"model":"qwen2.5-0.5b-cpu","messages":[{"role":"user","content":"What is 1+1?"}],"max_tokens":32}'
```

예상 JSON:

```json
{
  "service_discovery": "static",
  "routing_logic": "roundrobin",
  "static_backends": "http://127.0.0.1:1",
  "static_models": "__lsf_unavailable__",
  "static_model_types": "chat"
}
```

성공 기준: sentinel 전환, 기존 실제 모델 목록 제거, 기존 모델 추론 실패, Router 및 Manager 2/2 Running 유지. /health HTTP 200은 Router 자체의 상태이며 실제 모델 가용성을 의미하지 않는다.

### 6.6 TEST 5 — 신규 Job 제출 후 서비스 복구 (필수)

LSF submission host에서 신규 Job C를 제출한다.

```bash
csh wrapper/run_vllm.sh cpu PROFILE_NAME
bjobs
```

K3s 관리 서버에서:

```bash
kubectl exec -n test deploy/lsf-vllm-router -c manager -- cat /config/backends.json
curl -i http://localhost:18002/v1/models
curl -i http://localhost:18002/v1/chat/completions -H 'Content-Type: application/json' -d '{"model":"qwen2.5-0.5b-cpu","messages":[{"role":"user","content":"What is 1+1?"}],"max_tokens":32}'
kubectl get pod -n test -l app=lsf-vllm-router -o custom-columns='NAME:.metadata.name,UID:.metadata.uid,RESTART:.status.containerStatuses[*].restartCount'
```

성공 기준: C의 실제 주소 및 모델 ID가 자동 등록되고 추론 HTTP 200 및 실제 응답을 확인한다. 사전 기록과 Pod UID 및 Restart Count가 동일해야 한다.

### 6.7 최종 검증 체크리스트

- [ ] 사전 Pod UID 및 Restart Count 기록
- [ ] 신규 Job 자동 등록
- [ ] 두 Backend 주소 반영
- [ ] 동일 모델 요청 분산 (권장)
- [ ] 종료된 Job 자동 제거
- [ ] 남은 Backend 추론 정상
- [ ] 전체 Backend 종료 후 sentinel 전환
- [ ] Router 및 Manager 정상 유지
- [ ] 신규 Job 자동 등록 및 추론 복구
- [ ] Pod UID 및 Restart Count 변경 없음

각 단계의 Job ID, PUBLISHED/EXCLUDED 로그, JSON 변경, HTTP 상태 및 반영 소요 시간을 기록한다. 실패 시 Manager JSON → Router JSON → Router API 순서로 확인한다. Manager JSON만 정상이고 Router API가 갱신되지 않으면 dynamic config reload를 확인한다.

### 6.8 검증 범위 및 후속 작업

STEP 6은 동적 Discovery, Backend 자동 등록/제거, 고정 Router Endpoint 및 (TEST 2 수행 시) 요청 분산을 검증한다. Self-healing은 별도 기능이다. 현재 Manager는 종료된 Job을 제거하지만 스스로 bsub를 실행하여 재배포하지 않는다. TEST 5는 수동 Job 제출 후 자동 서비스 복구 검증이다.

후속 작업: 기존 LiteLLM 연동 및 자동 모델 등록, 장애 Job 자동 재실행, Manager/Router HA, GPU 모델 Serving 검증. 이 절차는 CPU PoC 기준이며 실제 결과는 현장에서 확인해야 한다.

## STEP 7. 결과 공유 및 정리

전체 로그 대신 lsid, bjobs 성공 여부, ldd not found 여부, registry 조회 여부, PUBLISHED/EXCLUDED 로그만 공유해도 된다.

테스트 종료가 필요하면 port-forward를 Ctrl+C로 종료하고 다음을 실행한다.

```bash
kubectl delete -f router-local.yaml
kubectl delete pod lsf-manager-test -n test --ignore-not-found
kubectl delete configmap lsf-manager-code -n test
```

현재는 read-only Discovery MVP이다. 자동 재기동, LiteLLM 자동 등록, HA는 미구현이다. 실제 Pod 내부 LSF 인증, UID/GID, DNS, 라이브러리 호환성, hostPath 권한 및 atomic rename reload는 현장 검증 필요. 기존 수동 Router 테스트 Pod는 삭제하지 않는다.

상세 설명: [lsf-manager-test.md](lsf-manager-test.md).
