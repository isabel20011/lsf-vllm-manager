# LSF vLLM Manager — 현재 아키텍처 및 동작 원리

기준일: 2026-12-21. 현재 main 소스 기준의 As-Is 문서. CPU PoC 검증 결과는 운영자 보고에 근거하며 안정화 1차 변경의 현장 재검증은 진행 중이다. 아래 주소, Job ID, 경로는 예시이며 실제 사내 정보는 기록하지 않는다.

## 1. 목적 및 설계 원칙

기존 K3s 기반 추론 서비스와 LSF 기반 추론 서비스를 병행 운영한다. LSF는 자원 스케줄링 및 Job 실행을 담당하고, Python Controller는 목표 Job 수 유지, Discovery Manager는 정상 Endpoint 탐색, OSS Router는 요청 분배를 담당한다. 기존 Gateway, Proxy, LiteLLM 및 모델 Profile/SIF를 재사용한다. 질문마다 bsub를 실행하지 않는다. 장시간 실행 중인 vLLM API를 호출한다.

- Serving plane: Gateway → Proxy → LiteLLM → 기존 K3s vLLM 또는 LSF Router → LSF vLLM.
- Control plane: Controller, LSF Scheduler, 실행 Wrapper, Discovery Manager.
- Storage plane: NFS 공유 코드/모델/SIF/Profile/Registry/로그 및 Controller 상태. Router 설정은 Pod emptyDir.
- Controller는 현재 LSF 제출 호스트에서 직접 실행한다. Kubernetes 이관은 예정이며 현재 구조가 아니다.

## 2. 현재 전체 아키텍처

```mermaid
flowchart TD
  U[User / Applications] --> GW[Gateway] --> PX[vLLM Proxy]
  subgraph K[K3s cluster]
    L[LiteLLM]
    KV[Existing K3s vLLM]
    S[Router Service :8000]
    subgraph P[Router Pod - single replica]
      R[OSS Router]
      D[Discovery Manager watch.py]
      E[(emptyDir backends.json)]
      D -->|atomic write| E
      E -->|dynamic config| R
    end
    L --> KV
    L --> S --> R
  end
  subgraph H[Authorized LSF submission host]
    C[Controller reconcile.py]
    W[run_vllm.sh]
    C --> W
  end
  subgraph B[LSF cluster]
    LS[LSF Scheduler]
    A[Execution host A / Singularity / vLLM]
    Z[Execution host B / Singularity / vLLM]
    LS --> A
    LS --> Z
  end
  N[(NFS: profiles, SIF, weights, registry, logs)]
  ST[(Persistent desired / state / lock)]
  PX --> L
  W -->|bsub| LS
  C -->|lsid / bjobs / bhist| LS
  C <--> ST
  A -->|registry candidate| N
  Z -->|registry candidate| N
  N -->|read only registry| D
  D -->|bjobs| LS
  D -.->|health / models| A
  D -.->|health / models| Z
  R -->|HTTP inference| A
  R -->|HTTP inference| Z
```

실선은 요청 또는 데이터/제어 연결을 나타내며 화살표가 모두 사용자 요청 경로인 것은 아니다. Controller 상태는 제출 호스트의 영속 경로에 저장하며 향후 Pod 이관 시 공유 영속 저장소가 필요하다.

## 3. 구성 요소 및 코드

| 파일 | 실행 위치 | 책임 |
|---|---|---|
| wrapper/settings.example.csh | 제출 호스트 | 로컬 settings.csh 템플릿 |
| wrapper/run_vllm.sh | 제출 호스트 | 설정 로드, 자원 요청, bsub, Job ID 반환, 수동 로그 감시 |
| wrapper/lsf_vllm_serve.sh | LSF 실행 호스트 | IP/Port 결정, Registry 후보 생성, Singularity 실행 |
| wrapper/lsf_serve_model.sh | SIF 내부 | foreground vLLM 또는 Mock 실행 |
| wrapper/mock_api.py | SIF 내부 | HTTP 인프라 검증, 실제 추론 미지원 |
| wrapper/discover.py | LSF CLI 호스트 | 단일 Job 수동 Discovery |
| wrapper/verify_vllm.py | LSF CLI 호스트 | 통합 smoke test |
| manager/reconcile.py | 제출 호스트 | Desired State, Job 상태, 신규 제출 및 복구 |
| manager/desired.example.json | 제출 호스트 | Desired 설정 템플릿 |
| manager/watch.py | K3s Router Pod manager 컨테이너 | 읽기 전용 Discovery 및 Router 설정 생성 |
| deploy/lsf-manager-test.yaml | K3s | 초기 Manager 검증 |
| deploy/lsf-router-test.yaml | K3s | Service, Router + Manager sidecar |
| manager/litellm_sync.py | 선택적 별도 실행 | 신규 모델 alias 추가 자동화, 적용 보류 |
| deploy/litellm-sync-test.yaml | 선택적 K3s | LiteLLM sync 검증 템플릿 |
| tests/test_controller_stability.py | 개발/제출 호스트 | Mock 기반 안정화 회귀 테스트 |

## 4. 파일 및 상태 데이터

```text
lsf-vllm-manager/
  wrapper/                 # 실행 스크립트와 로컬 settings.csh
  manager/                 # Controller / Discovery
  deploy/                  # Kubernetes manifests
  tests/                   # 회귀 테스트
  docs/                    # 설계 및 검증 문서
  lsf-controller-test/     # 로컬 실행 시 생성
    desired.json
    state.json
    state.lock
  registry/JOBID.json      # 실행 노드가 생성
  logs/JOBID.log
  logs/JOBID.error
  logs/controller.log      # tee 사용 시 생성
```

| 데이터 | 작성자 | 소비자 | 의미 |
|---|---|---|---|
| Profile YAML | 운영자 | vLLM | 모델 경로, served-model-name, TP, context 등 |
| desired.json | 운영자 | Controller | 목표 Job 수와 제출 정책 |
| state.json | Controller | Controller | 자신이 관리하는 Job ID 및 제출 이력 |
| state.lock | Controller | Controller | 동일 상태 경로의 단일 실행 잠금 |
| registry/JOBID.json | 실행 Wrapper | Discovery | 후보 IP/Port, Profile, Job ID |
| /config/backends.json | Discovery | Router | 현재 검증된 Backend 목록 |

Registry는 readiness 증명이 아니며 state는 전체 LSF Job 목록이 아니다. 수동 제출 Job도 Registry를 통해 Router에 등록될 수 있지만 Controller가 자동 복구하지 않는다. 상태 파일과 실제 사내 설정, 로그, 인증키를 공개 저장소에 커밋하지 않는다.

## 5. 모델 배포 및 실행

### 5.1 설정

settings.csh는 singularity_env, lsf_env, shared_root, profile_dir, model_dir, image_dir, cpu_image, gpu_image, mock_image, queue, slots를 정의한다. 실제 절대 경로는 로컬에만 기록한다. 제출/실행 호스트에서 공유 경로가 동일해야 한다. csh용 환경 파일을 사용한다.

CPU 검증 Profile 예시:
```yaml
model: /path/to/models/Qwen2.5-0.5B-Instruct
served-model-name: qwen2.5-0.5b-cpu
dtype: float32
tensor-parallel-size: 1
pipeline-parallel-size: 1
max-model-len: 1024
max-num-seqs: 1
max-num-batched-tokens: 1024
enforce-eager: true
```

CPU 전용 SIF가 필요하다. GPU 모드는 GPU용 SIF와 LSF GPU 할당 정책을 사용한다.

### 5.2 수동 제출 및 자동 제출

```bash
csh wrapper/run_vllm.sh
csh wrapper/run_vllm.sh cpu qwen2.5-0.5b-cpu
csh wrapper/run_vllm.sh cpu qwen2.5-0.5b-cpu --submit-only
# GPU 예시 (실제 GPU 검증 전 운영 적용 금지)
csh wrapper/run_vllm.sh gpu PROFILE 4 --submit-only
```

인자 없음 또는 mode만 지정하면 Profile 목록을 출력한다. 일반 실행은 Job 상태와 bpeek를 감시하며 Ctrl+C는 로컬 감시만 중단한다. --submit-only는 SUBMITTED_JOB_ID=숫자를 반환하고 종료한다. Controller는 이 모드를 사용한다.

Wrapper는 Profile/SIF 접근 확인, csh 환경 로드, bsub 출력 및 종료코드 확인, Job ID 파싱을 수행한다. bsub는 설정된 queue/slots, span[hosts=1], Job 이름 vllm_PROFILE, logs/%J.log 및 logs/%J.error를 사용한다. GPU 모드는 -gpu num=N:mode=exclusive_process를 추가한다. LSF가 실행 노드를 결정하며 Controller는 직접 노드를 선택하지 않는다.

### 5.3 실행 노드 및 컨테이너

lsf_vllm_serve.sh는 LSB_JOBID를 검증하고 hostname -i 첫 IP를 사용한다. Port는 VLLM_PORT가 있으면 그 값, 없으면 9610 + JOBID % 10000이다. ss로 기존 LISTEN을 검사하며 충돌 시 종료한다. 원자적 포트 예약이나 자동 대체 포트 탐색은 없다. Discovery는 9610~19609만 허용한다.

Registry 후보 예시:
```json
{"job_id":"12345","host":"192.0.2.21","port":11955,"profile":"qwen2.5-0.5b-cpu","model_name":null,"mode":"cpu"}
```

임시 파일을 작성하고 rename한다. Singularity 실행 전에 생성하므로 모델 로딩 완료를 의미하지 않는다. GPU 모드만 --nv를 추가한다. 모델 및 Profile 디렉터리는 동일 절대 경로로 read-only bind, 프로젝트와 /tmp, /run은 bind한다. HF/Transformers offline 환경변수를 전달한다. Ray 설정은 단순 문자열 검사로 거부하며 multi-node는 미지원이다.

컨테이너 내부:
```bash
exec vllm serve --config "$model_conf" --port "$port" --host "$host"
```

exec로 foreground 실행하여 Job과 서비스 프로세스 수명을 연계한다. LSF RUN은 vLLM 준비 완료와 다르다.

## 6. Controller: Reconciliation 원리

### 6.1 입력 및 실행

```json
{
  "services": [{
    "name": "qwen-cpu-test",
    "profile": "qwen2.5-0.5b-cpu",
    "mode": "cpu",
    "replicas": 1,
    "enabled": true,
    "max_submissions": 5,
    "retry_seconds": 30,
    "submission_window_seconds": 3600,
    "missing_confirmations": 3
  }]
}
```

| 설정 | 의미 |
|---|---|
| name | Controller 내부 서비스 식별자 |
| profile | Profile 파일명에서 .yaml 제외 |
| mode | cpu 또는 gpu |
| gpu_count | GPU 모드 필수, 1~8 |
| replicas | 목표 활성 Job 수, 0~8 |
| enabled | 신규 제출 허용 여부 |
| max_submissions | 시간 범위 내 최대 제출 시도, 기본 5 |
| retry_seconds | 제출 간 최소 간격, 30~86400초 |
| submission_window_seconds | 제출 횟수 계산 범위, 기본 3600초 |
| missing_confirmations | 부재 연속 확인 횟수, 기본 3 |

```bash
# Bash에서 승인된 LSF 환경을 먼저 source
python3 -u manager/reconcile.py \
  --desired ./lsf-controller-test/desired.json \
  --state ./lsf-controller-test/state.json \
  --wrapper wrapper/run_vllm.sh --apply --watch
```

--apply 없으면 dry-run, --watch 없으면 한 번만 실행한다. dry-run도 lock을 획득하지만 state를 저장하거나 bsub하지 않는다. 반복 간격은 처리 완료 후 10초이다.

### 6.2 상태 예시

```json
{
  "qwen-cpu-test": {
    "identity": ["cpu", "qwen2.5-0.5b-cpu", null],
    "jobs": ["12345"],
    "attempts": 6,
    "last": 1797800000,
    "uncertain": false,
    "scope": ["example-cluster", "example-user", 1000],
    "missing": {},
    "submission_times": [1797800000],
    "window_migrated": true
  }
}
```

identity는 mode/profile/gpu_count의 정확한 비교값이다. scope는 lsid의 클러스터명, OS 사용자명, UID이다. 기존 scope 없는 상태는 최초 실행 환경으로 이관하므로 과거 소유권을 증명하지 않는다. attempts는 누적 시도 통계, last는 마지막 시도 epoch, uncertain은 제출 결과 불확실 플래그이다.

### 6.3 제어 흐름

```mermaid
flowchart TD
  A[Acquire state.lock] --> B[Read and validate desired / state]
  B --> C{Identity matches?}
  C -->|No| X[Log error / skip service]
  C -->|Yes| D[Check cluster and account]
  D --> E[Query tracked jobs]
  E -->|Unknown| F[Retain jobs / block submission]
  E -->|Known| G[Remove terminal or confirmed missing jobs]
  G --> H[Save state and prune submission window]
  H --> I{Enabled and certain and deficit and budget and cooldown?}
  I -->|No| J[Log skip reason]
  I -->|Yes| K[Persist uncertain intent]
  K --> L[Wrapper submit-only]
  L -->|Unique job ID| M[Save ID and clear uncertain]
  L -->|Failure or ambiguous| N[Block future submissions]
  X --> O[Next cycle]
  F --> O
  J --> O
  M --> O
  N --> O
  O --> B
```

PEND, RUN, PSUSP, USUSP, SSUSP, WAIT, UNKWN, ZOMBI는 활성으로 계산한다. DONE/EXIT는 종료로 정리한다. 목표는 Ready 수가 아니라 활성 Job 수다. 한 서비스당 한 cycle에 최대 한 Job 제출. enabled=false여도 상태 조회/정리는 수행하지만 신규 제출하지 않는다. replicas 감소 및 enabled=false는 기존 Job을 종료하지 않는다. Controller는 bkill을 실행하지 않는다.

### 6.4 중복 제출 및 상태 안정성

동일 state 경로의 flock, 임시 파일 + fsync + rename, 기본 JSON 상태 검증을 사용한다. 제출 전 uncertain=true 및 attempts/last를 저장하고 성공 ID를 받은 뒤 uncertain=false를 저장한다. Timeout/파싱 실패 등은 수동 정합성 확인 전 재제출하지 않는다. 다른 state 경로 또는 NFS lock 장애까지 완전히 보호하지는 않는다. state 유실 시 자동 Job adoption은 없다. 손상 JSON은 cycle 오류로 중단하고 watch에서는 다음 cycle에 다시 읽는다. 설정 수정은 임시 파일 검증 후 rename을 권장한다.

### 6.5 만료 Job 처리 (안정화 1차)

1. bjobs -a -noheader -o stat JOBID로 상태 확인.
2. 정확한 Job not found 메시지이면 bhist -l JOBID 조회.
3. 명시적 이력 부재이면 bjobs -u all -noheader -o "jobid stat"으로 활성 목록 확인.
4. 해당 ID 부재 또는 명시적 No unfinished job found 메시지일 때 MISSING 반환.
5. 기본 3회 연속 확인 후 state에서 제거. 그 전에는 신규 제출 보류.
6. 조회 오류, 예상 밖 출력, 기존 Job 존재 시 STATUS UNKNOWN 및 신규 제출 보류. 조회 오류 시 missing 카운터 초기화.

현재 bhist의 종료 이력 자체를 파싱하지 않는다. 정확한 영문 메시지 및 전체 목록 조회 권한에 의존한다. 전체 목록이 권한에 의해 제한되는 환경에서는 안전성 검증이 필요하다. Job ID 재사용/소유권 검증은 미완성이다. Registry 파일 삭제와는 별개이다.

### 6.6 Rolling Window 제출 제한

기존 lifetime max_submissions를 최근 시간 범위 내 제출 시도 제한으로 변경했다. 기본 5회/3600초. 성공/실패 모두 시도에 포함한다. 누적 attempts가 100이어도 최근 예산이 남으면 제출 가능하다. 시간 경과 후 제한이 자동 해제된다. 기존 state 이관 시 마지막 제출 시각만 보존한다. 현재 구현은 만료 기록을 삭제하므로 window를 줄였다가 늘려도 삭제된 기록은 복원되지 않는다. 연속 실패 기반 backoff 및 healthy reset은 미구현이다.

## 7. Discovery 및 Router

### 7.1 Kubernetes 구성

deploy/lsf-router-test.yaml: test namespace, Service lsf-vllm-router:8000, Deployment 1 replica, Recreate 전략. init-config는 sentinel 설정을 작성한다. router 컨테이너는 lmcache/lmstack-router:0.1.9.dev9-g27bafbcf5.d20260107 이미지의 기본 Entrypoint를 사용한다. manager 컨테이너는 LSF_PROFILE을 source하고 lsid 확인 후 python3 -u /app/watch.py를 실행한다.

| Volume | 용도 |
|---|---|
| ConfigMap lsf-manager-code | watch.py 읽기 전용 |
| emptyDir /config | Manager 작성, Router 읽기 |
| hostPath /registry | NFS가 마운트된 노드의 Registry 읽기 전용 |
| hostPath LSF root | LSF CLI/환경 읽기 전용 |

템플릿의 노드명, 이미지, LSF 경로, CIDR은 현장 값으로 치환한다. 프로젝트 전체를 /registry에 마운트했다면 REGISTRY_DIR=/registry/registry로 지정한다. Registry 자체를 마운트하면 기본 /registry를 사용한다.

### 7.2 탐색 알고리즘

watch.py는 기본 5초 대기 후 반복하며 최대 8개 스레드로 Registry를 검사한다. 실제 cycle은 조회 시간만큼 길어진다.

1. 파일명 Job ID 및 JSON Job ID 일치, cpu/gpu mode 검증.
2. IPv4 및 ALLOWED_CIDRS, Port 범위 확인.
3. bjobs -noheader -o "stat exec_host" JOBID로 RUN 및 단일 Host 확인 (10초 timeout).
4. DNS 결과와 Registry IP 비교.
5. /health HTTP 200, /v1/models 실제 ID 확인 (각 3초 socket timeout).
6. 단일 chat 모델 ID만 허용하고 중복 Backend 제거.
7. /config/backends.json 변경 시 임시 파일 rename으로 갱신.

```json
{
  "service_discovery": "static",
  "routing_logic": "roundrobin",
  "static_backends": "http://192.0.2.21:11955,http://192.0.2.22:11956",
  "static_models": "qwen2.5-0.5b-cpu,qwen2.5-0.5b-cpu",
  "static_model_types": "chat,chat"
}
```

정상 Backend가 없으면 http://127.0.0.1:1 및 __lsf_unavailable__ sentinel을 사용한다. Router는 --dynamic-config-json /config/backends.json으로 설정 변경을 감지한다. service_discovery=static은 설정에 명시된 Backend를 사용한다는 의미이며 Manager가 파일을 갱신해 동적 Discovery를 구현한다. Router는 roundrobin으로 같은 모델 요청을 분배한다. 설정 반영은 즉시가 아니며 PoC에서 약 10초 수준으로 관찰되었다.

Discovery는 Job을 제출하거나 종료하지 않는다. 현재 단일 probe 실패도 제외할 수 있으며 DNS timeout, HTTP redirect 제한, 일괄 bjobs 조회, 설정 freshness, Registry GC는 후속 개선 대상이다. Manager 중단 시 Router에 오래된 설정이 남을 수 있다.

## 8. 사용자 추론 및 LiteLLM

기존 LiteLLM의 모델 설정 예시:
```yaml
model_list:
  - model_name: lsf-qwen-test
    litellm_params:
      model: openai/qwen2.5-0.5b-cpu
      api_base: http://lsf-vllm-router.test.svc.cluster.local:8000/v1
      api_key: EMPTY
```

```mermaid
sequenceDiagram
  participant U as User
  participant G as Gateway / Proxy
  participant L as LiteLLM
  participant R as Router Service / OSS Router
  participant V as LSF vLLM
  U->>G: Request with alias
  G->>L: API request
  L->>R: Actual model ID
  R->>V: Selected healthy backend
  V-->>R: Inference response
  R-->>L: Response
  L-->>G: Response
  G-->>U: Response
```

Controller/Discovery/LSF Scheduler는 추론 요청 경로에 포함되지 않는다. 같은 모델의 Replica 추가/교체는 LiteLLM 설정 변경 없이 가능하다. 완전히 새로운 모델 alias는 현재 model_config.yaml 수동 수정 및 rollout 방식 유지. 기존 PostgreSQL 로깅 구조를 변경하지 않는다. litellm_sync.py는 allowlist 기반 add-only /model/new 기능 및 dry-run을 제공하지만 적용 및 실제 DB/API 검증은 보류했다.

## 9. 장애 복구 및 Scaling

```mermaid
sequenceDiagram
  participant L as LSF
  participant C as Controller
  participant D as Discovery
  participant R as Router
  L-->>C: Job EXIT or DONE
  L-->>D: Job no longer RUN
  D->>R: Remove failed backend
  C->>L: Submit replacement if permitted
  L-->>C: New Job ID
  L->>L: Start Singularity and vLLM
  D->>L: RUN / health / models check
  D->>R: Publish new backend
```

두 루프는 독립적이므로 실제 순서는 달라질 수 있다. RUN이지만 HTTP 장애인 Job은 Router에서 제외되나 Controller가 재배포하지 않는다. Replica 1개면 복구 중 서비스 중단, 여러 개면 남은 용량에 따라 서비스 유지 가능하나 진행 중 요청 유실이나 감지 지연을 배제할 수 없다.

Scale-out: replicas 1→2, 활성 Job 부족 시 추가 제출, readiness 확인 후 Router 등록. Scale-in: 현재 자동 종료 미지원. Pause: enabled=false, 기존 Job 유지 및 상태 정리. Resume: enabled=true, 부족분 제출. Stop은 현재 운영자가 먼저 비활성화한 뒤 소유한 테스트 Job만 수동 종료한다.

## 10. 로그 및 운영 확인

```bash
mkdir -p logs
set -o pipefail
TZ=Asia/Seoul python3 -u manager/reconcile.py \
  --desired ./lsf-controller-test/desired.json \
  --state ./lsf-controller-test/state.json \
  --wrapper wrapper/run_vllm.sh --apply --watch \
  2>&1 | tee -a logs/controller.log
tail -n 30 logs/controller.log
```

Controller와 watch.py는 YYYY-MM-DDTHH:MM:SS+0900 LEVEL MESSAGE 형식의 Python logging을 사용한다. timezone은 실행 환경에 따른다. tee는 별도 rotation이 필요하다. Wrapper/LSF Job 로그 전체에 timestamp를 강제하는 기능은 이번 변경에 포함되지 않는다.

| 로그 | 의미 |
|---|---|
| STATE | active/desired/attempts/recent |
| SUBMITTED | 신규 Job ID |
| TERMINAL | DONE/EXIT 정리 |
| MISSING_PENDING | 부재 확인 진행 |
| STALE_REMOVED | 만료 ID 제거 |
| STATUS UNKNOWN | 상태 불확실, 제출 보류 |
| SKIP | disabled, replicas_satisfied, rolling_submission_limit, cooldown 등 |
| SUBMISSION BLOCKED | 불확실 제출, 수동 확인 |
| IDENTITY CHANGED | mode/profile/gpu_count 불일치 |
| RECONCILE FAILED | cycle 처리 오류 |
| EXCLUDED / PUBLISHED / SCAN FAILED | Discovery 제외/설정 갱신/오류 |

최근 IDENTITY CHANGED 발생은 아직 실제 불일치 필드가 확인되지 않았다. desired의 [mode, profile, gpu_count]와 state.identity를 비교한다. CPU에서도 gpu_count=0과 누락(null)은 다르게 비교된다. 기존 모델이면 원래 설정을 복원하고 실제 모델 변경이면 기존 Job 생명주기를 별도 관리한다. state 삭제 또는 임의 identity 수정은 금지한다. 향후 필드별 expected/actual 로그 개선 필요.

```bash
bjobs
bjobs -a JOBID
bhist -l JOBID
bpeek -f JOBID
cat lsf-controller-test/state.json
kubectl logs -n test deploy/lsf-vllm-router -c manager --tail=50
kubectl exec -n test deploy/lsf-vllm-router -c manager -- cat /config/backends.json
```

## 11. 장애 영향

| 장애 | 영향 |
|---|---|
| vLLM Job | 해당 Backend 실패, 다른 정상 Replica가 있으면 일부 서비스 유지 가능 |
| Controller | 기존 Job 유지 가능, 신규 배포/복구 중단 |
| Discovery | 마지막 설정 유지 가능, 신규/종료 Backend 반영 중단 |
| Router | LSF 모델 요청 경로 중단, 기존 K3s 모델은 별도 경로 |
| LiteLLM | 통합 API 경로 영향 |
| LSF Scheduler/CLI | 신규 제출 및 상태 조회 영향, Discovery가 Backend를 제외할 수 있음 |
| NFS | 모델 I/O, 상태, 로그, Discovery 등 장애 범위에 따라 영향 |

## 12. Kubernetes 기능 대응

| Kubernetes | 현재 LSF 대응 |
|---|---|
| Scheduler | LSF Scheduler |
| Pod / runtime | LSF Job / Singularity |
| Deployment controller | reconcile.py |
| Replica count | desired.json 활성 Job 목표 |
| EndpointSlice / readiness | Registry + watch.py |
| Service / load balancing | Router Service + OSS Router |
| Liveness recovery | 종료 Job 재제출만 구현 |
| Persistent state | NFS/영속 파일 |
| kubectl logs | bpeek, Job logs, Controller logs |

## 13. 개발 및 검증 상태

| 기능 | 상태 |
|---|---|
| Mock LSF/SIF/Registry/HTTP | 운영자 PoC 완료 보고 |
| CPU 실제 vLLM 추론 | 완료 보고 |
| Discovery, Router 동적 갱신, roundrobin | 완료 보고 |
| LiteLLM 고정 Service 연동 | 완료 보고 |
| 자동 배포, 종료 Job 복구, scale-out | 완료 보고 (안정화 이전) |
| Controller 재시작, 동일 state lock, disable | 완료 보고 (안정화 이전) |
| 만료 Job 처리, rolling window, timestamp, 상태 검증 | 코드 반영, 현장 재검증 진행 중 |
| Identity 오류 상세 원인 | 확인 중 |
| Mock 회귀 테스트 5개 | 코드 작성, 실행 결과 미확인 |
| RUN-unhealthy 복구, 자동 scale-in, GC | 미구현 |
| Controller Pod 이관, GPU, HA, 장시간 운영 | 미검증/예정 |
| LiteLLM 신규 alias 자동 등록 | 선택적 코드 작성, 적용 보류 |

## 14. 목표 구조 및 로드맵 (As-Is와 구분)

```mermaid
flowchart LR
  subgraph K[Future K3s]
    C[Controller Deployment replica 1]
    D[Router + Discovery]
  end
  P[(Persistent desired / state / lock)]
  C <--> P
  C -->|authorized LSF client| L[LSF Scheduler]
  L --> V[GPU vLLM Jobs]
  D --> V
```

1. 안정화 1차 검증: 만료 Job, 조회 장애, rolling 제한, disabled 정리, timestamp, 기존 추론 회귀.
2. 안정화 2차: RUN-unhealthy startup grace/health 실패 복구, backoff, 제출 intent 고유 식별 및 복원, state/소유권 검증, Identity 상세 로그.
3. 운영 생명주기: Registry GC, 안전한 scale-in/drain, Start/Stop/Pause, PEND 관측.
4. Controller Kubernetes 이관: 별도 Deployment 단일 replica, LSF bsub 권한/UID/GID/csh/NFS/lock 검증. 기존 제출 호스트 Controller와 동시 실행 금지. Router Manager는 읽기 전용 유지.
5. Serving/GPU: GPU 격리 및 TP/Driver/CUDA, Port 충돌, Router HA, Queue RUNLIMIT/장시간 Job 정책, 분산 추론 검토.
6. 운영 고도화: Prometheus/Grafana/알림, 장시간/장애 테스트, CLI, 선택적 LiteLLM sync, Rolling Update/API/UI.

24x7 운영은 LSF 정책 및 실제 GPU/HA 검증 완료 전 보장하지 않는다.

## 15. 관련 문서

- [프로젝트 README](../README.md)
- [Wrapper 상세 및 초기 PoC 기록](../wrapper/README.md)
- [Discovery / Router 테스트](lsf-manager-test-steps.md)
- [Self-healing 테스트](self-healing-test.md)
- [Controller 안정화 1차 테스트](controller-stability-test.md)
- [LiteLLM 통합 테스트](litellm-integration-test.md)

이 문서는 현재 구조의 기준 문서이며 초기 PoC 문서와 내용이 다를 경우 최신 소스 및 본 문서를 우선한다.
