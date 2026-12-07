# LSF 기반 vLLM 서비스 아키텍처 및 전체 동작 흐름

## 1. 목적과 예시 환경
Kubernetes를 제거하고 기존 IBM Spectrum LSF를 활용해 vLLM 추론 서비스를 상시 운영한다. LSF는 GPU 자원과 Job을 관리하며, 별도 Python 기반 LLM Service Manager는 배포, 서비스 검색, 상태 확인 및 복구를 담당한다.

아래 서버명, IP, GPU 수량, Queue 및 모델 설정은 설명을 위한 가상 예시이며 실제 환경에서 검증된 값이 아니다.

| 환경 | 예시 | 구성 요소 |
|---|---|---|
| 사용자 환경 | 사용자 PC / 웹 서비스 서버 | OpenWebUI, Claude Code, Codex, Roo |
| 관리 서버 | manager01 (192.168.10.10) | RHEL, Python, LiteLLM, Service Manager, LSF Client |
| DB 서버 | 관리 서버 또는 별도 CPU 서버 | PostgreSQL |
| LSF 관리 서버 | lsf-master01 (192.168.10.20) | mbatchd, mbschd 등 |
| GPU 서버 | gpu01~03 (192.168.20.11~13) | RHEL, LSF Agent, NVIDIA Driver, Apptainer, H200 각 8장 |
| 공유 스토리지 | NFS 등 | /models, /containers, /logs, /scripts |

## 2. 전체 아키텍처
```mermaid
flowchart TD
  subgraph U[사용자 환경]
    C[OpenWebUI / Claude Code / Codex / Roo]
  end
  subgraph M[별도 관리 서버 - Non-K8s]
    L[LiteLLM Proxy]
    S[LLM Service Manager]
    D[(PostgreSQL Registry)]
    LC[LSF Client]
    S <--> D
    S -->|Endpoint 등록 및 제외| L
    S --> LC
  end
  subgraph H[기존 LSF 클러스터]
    B[LSF Management Host]
    G1[GPU01: LSF Agent / Apptainer / vLLM]
    G2[GPU02: LSF Agent / Apptainer / vLLM]
    G3[GPU03: LSF Agent / Apptainer / vLLM]
    B --> G1
    B --> G2
    B --> G3
  end
  N[(Shared Storage: SIF / Models / Logs)]
  C <-->|HTTP API| L
  LC -->|Job 제출 및 조회| B
  L <-->|추론 API| G2
  S -.->|Health Check| G2
  G1 --- N
  G2 --- N
  G3 --- N
```

Control Plane: Service Manager, PostgreSQL, LSF Scheduler. Data Plane: LiteLLM, vLLM, GPU. 사용자의 추론 요청은 LSF Scheduler나 Service Manager를 직접 거치지 않는다.

## 3. 모델 배포 흐름

### STEP 1. 모델 프로파일 작성 (관리 서버)
운영자가 다음과 같은 자체 YAML 프로파일을 작성한다. LSF 기본 설정 파일이 아니라 향후 개발할 Manager의 입력 형식이다.

```yaml
model_name: qwen3-32b
model_path: /models/Qwen3-32B
image: /containers/vllm.sif
replicas: 1
gpu:
  type: H200
  count: 4
lsf:
  queue: gpu_inference
vllm:
  tensor_parallel_size: 4
  max_model_len: 32768
  port: 8000
```

향후 구현할 CLI 예시:
```bash
python main.py deploy qwen3-32b.yaml
```

### STEP 2. LSF Job 제출 (관리 서버 → LSF)
lsf_manager.py가 프로파일을 읽고 subprocess 등으로 bsub를 실행한다. 관리 서버에 LSF Client 및 인증 환경을 구성하거나 승인된 제출 서버를 이용한다.

```bash
bsub -q gpu_inference -gpu "num=4:mode=exclusive_process" \
  -J qwen3-32b -o /logs/qwen-%J.out -e /logs/qwen-%J.err \
  /scripts/run_qwen.sh
```

예시 결과: Job <10501> is submitted to queue <gpu_inference>.

Registry에 model_name=qwen3-32b, job_id=10501, gpu_count=4, status=PENDING을 기록한다. 실행 Host와 Endpoint는 아직 NULL이다. GPU 모델 조건 및 단일 Host 배치 조건은 실제 LSF 정책에 맞춰 추가 검증해야 한다.

### STEP 3. GPU 자원 할당 (LSF 클러스터)
LSF가 가용 GPU와 Queue 정책을 확인한다.

| Host | 총 GPU | 사용 중 | 가용 |
|---|---:|---:|---:|
| gpu01 | 8 | 6 | 2 |
| gpu02 | 8 | 0 | 8 |
| gpu03 | 8 | 7 | 1 |

다른 조건도 충족하면 gpu02에 GPU 4장을 할당한다. 이는 Kubernetes kube-scheduler의 노드 선택과 유사한 역할이다.

### STEP 4. 컨테이너 실행 (gpu02)
LSF 실행 데몬이 공유 스토리지의 스크립트를 실행한다.

```bash
#!/bin/bash
exec apptainer exec --nv /containers/vllm.sif \
  vllm serve /models/Qwen3-32B \
  --served-model-name qwen3-32b \
  --host 0.0.0.0 --port 8000 \
  --tensor-parallel-size 4 --max-model-len 32768
```

Apptainer --nv는 호스트 NVIDIA Driver와 GPU 장치 접근을 지원하지만 할당된 GPU만 사용하도록 자체적으로 강제하지는 않는다. LSF GPU 할당 정보 전달 및 장치 격리를 검증해야 한다. vLLM 프로세스 수명을 LSF Job에 연결하고 SSH 직접 실행으로 스케줄러를 우회하지 않는다. 공유 경로의 컨테이너 내부 접근 및 bind 설정도 확인한다.

### STEP 5. 모델 로딩 및 API 실행 (Apptainer 내부)
vLLM이 공유 스토리지의 가중치를 읽고 TP=4로 GPU에 로딩한다. 엔진 초기화가 완료되면 gpu02:8000에서 HTTP API를 제공한다. 동일 Host에 여러 Job이 실행되는 경우 포트 충돌 방지 정책이 필요하다.

## 4. Discovery 및 서비스 등록

### STEP 6. Node Discovery (관리 서버)
```bash
bjobs 10501
bjobs -l 10501
```
예시: JOBID 10501 / STAT RUN / EXEC_HOST gpu02.

DNS 또는 호스트 정보로 IP를 확인하고 프로파일의 포트와 조합한다. Registry를 execution_host=gpu02, endpoint=192.168.20.12:8000, status=STARTING으로 갱신한다. LSF RUN은 모델 준비 완료를 의미하지 않는다.

### STEP 7. Health Check (관리 서버 → GPU 서버)
```bash
curl http://192.168.20.12:8000/health
curl http://192.168.20.12:8000/v1/models
```
LSF Job 상태, API 접근 가능 여부, 엔진 상태, 모델 등록 여부, 실제 소규모 추론 응답을 단계적으로 확인한다. 필수 검증 통과 후 HEALTHY로 변경한다. 초기 상태 전이: PENDING → STARTING → HEALTHY.

### STEP 8. LiteLLM 등록 (관리 서버)
```yaml
model_list:
  - model_name: qwen3-32b
    litellm_params:
      model: openai/qwen3-32b
      api_base: http://192.168.20.12:8000/v1
      api_key: EMPTY
```
litellm_manager.py가 설치 버전에서 지원하는 모델 관리 API 또는 설정 갱신 방식으로 Endpoint를 등록한다. 위 인증값은 예시이며 실제 접근 통제 정책에 맞춰 설정한다. 동적 등록 기능은 버전 및 DB 설정에 따라 검증한다.

## 5. 실제 추론 요청 흐름
사용자가 OpenWebUI에서 qwen3-32b를 선택하고 질문한다.

```mermaid
sequenceDiagram
  participant U as OpenWebUI
  participant L as LiteLLM (manager01:4000)
  participant V as vLLM (gpu02:8000)
  participant G as H200 x4
  U->>L: OpenAI 호환 추론 요청
  L->>V: 모델명 기반 Endpoint 라우팅
  V->>G: Prefill 및 Decode
  G-->>V: 생성 토큰
  V-->>L: API 응답
  L-->>U: 사용자 응답
```

질문마다 bsub를 실행하지 않는다. 이미 실행 중인 장시간 LSF Job의 vLLM API를 이용한다.

## 6. 장애 감지 및 Self-healing

### STEP 9. 장애 감지
Health Monitor가 30초마다 확인하고 연속 3회 실패 시 장애로 판단하는 정책을 예시로 한다. 실제 주기, 시작 유예 시간, 타임아웃 및 실패 기준은 PoC에서 결정한다. Registry를 UNHEALTHY로 변경하고 LiteLLM에서 해당 Endpoint를 제외한다.

### STEP 10. 장애 복구
```bash
bjobs -l 10501
bhosts gpu02
bhist -l 10501
```
기존 Job 종료 여부, Host 상태, LSF 자동 재실행 여부를 확인한다. 필요한 경우 기존 Job을 종료하고 신규 Job을 제출한다. 중복 실행 방지, 재시도 제한, backoff 및 수동 개입 조건이 필요하다.

예시: gpu03에 GPU 4장이 가용해진 경우 신규 Job 10502 실행 → 모델 로딩 → Health Check → Registry 및 LiteLLM 갱신.

| 항목 | 장애 전 | 복구 후 |
|---|---|---|
| Job ID | 10501 | 10502 |
| Host | gpu02 | gpu03 |
| Endpoint | 192.168.20.12:8000 | 192.168.20.13:8000 |
| 모델명 | qwen3-32b | qwen3-32b |

단일 Replica는 복구 중 서비스 중단이 발생한다.

## 7. 복수 Replica 및 Load Balancing
replicas: 2, GPU 4장/Replica, TP=4로 설정하면 Manager가 Job 2개를 제출한다. 서로 다른 Host에 배치되도록 정책을 적용하고 동일 모델명으로 LiteLLM에 두 Endpoint를 등록한다.

```mermaid
flowchart TD
  U[사용자: qwen3-32b] --> L[LiteLLM Load Balancing]
  L --> A[Replica 1 / gpu02 / H200 x4]
  L --> B[Replica 2 / gpu03 / H200 x4]
```

한 Replica가 실패하면 정상 Replica에 신규 요청을 전달한다. 남은 처리 용량에 따라 서비스 유지가 가능하지만 진행 중 요청의 성공이나 완전한 무중단을 보장하지는 않는다.

## 8. Kubernetes와 LSF 기반 구성 비교

| Kubernetes | LSF 기반 대응 구성 |
|---|---|
| Helm values.yaml / Helm install | 자체 Model Profile / Manager deploy |
| kube-scheduler | LSF Scheduler |
| Node | LSF Execution Host |
| Pod | LSF Job 내 컨테이너 프로세스 |
| containerd / Container Image | Apptainer / SIF |
| GPU Device Plugin | LSF GPU 자원 관리 및 격리 정책 |
| Deployment Controller | Deployment Manager |
| Service / EndpointSlice | LiteLLM / Registry / Discovery |
| Readiness Probe | Health Monitor |
| Liveness Probe | Health Monitor + Recovery |
| Pod 재생성 | LSF 재실행 정책 또는 신규 bsub |
| kubectl get pods / nodes | bjobs / bhosts |
| kubectl logs | LSF Job 로그 파일 |
| replicas | Manager의 Job 개수 관리 |

## 9. 개발 모듈 및 실행 위치

| 모듈 | 역할 | 실행 위치 |
|---|---|---|
| main.py | 프로그램 진입점 | 관리 서버 |
| deploy.py | 프로파일 읽기 및 배포 | 관리 서버 |
| lsf_manager.py | bsub, bjobs, bkill | 관리 서버 |
| apptainer_manager.py | 실행 스크립트 생성 | 관리 서버 |
| registry.py | PostgreSQL 상태 관리 | 관리 서버 |
| node_discovery.py | Host 및 Endpoint 확인 | 관리 서버 |
| health_monitor.py | API 상태 확인 | 관리 서버 |
| recovery_manager.py | 장애 복구 | 관리 서버 |
| litellm_manager.py | Endpoint 등록 및 제거 | 관리 서버 |
| run_vllm.sh | Apptainer/vLLM 실행 | GPU 서버 |

Manager 자체를 GPU 서버마다 설치할 필요는 없다.

## 10. 구축 체크리스트
- [ ] LSF GPU 등록 및 Queue 정책 확인
- [ ] 일반 사용자 Apptainer GPU 실행 검증
- [ ] vLLM SIF 및 Driver/CUDA 호환성 확인
- [ ] bsub 기반 vLLM 수동 배포 및 API 호출
- [ ] LiteLLM 수동 연동
- [ ] Python 배포 프로그램 개발
- [ ] Node Discovery 개발
- [ ] PostgreSQL Registry 구축
- [ ] Health Monitor 개발
- [ ] LiteLLM 동적 연동
- [ ] Recovery Manager 개발
- [ ] 복수 Replica 및 장시간 운영 테스트

## 11. 미확정 사항 및 최초 PoC
24시간 Job 허용 여부, RUNLIMIT, preemption, fairshare, GPU 격리, Apptainer 설치 가능 여부, 공유 스토리지 및 관리 서버에서 GPU API 포트로의 네트워크 접근을 확인해야 한다. PostgreSQL, Python 모듈 구조, Health Check 주기는 제안이며 확정된 사내 설정이 아니다.

최초 PoC의 목표는 Manager 개발 없이 bsub로 Apptainer 내부 vLLM을 실행하고 외부 서버에서 정상 추론 응답을 받는 것이다. 이후 자동화 기능을 단계적으로 구현한다.

상위 프로젝트 개요: [README.md](../README.md)
