# LSF vLLM Manager

기존 K3s 추론 서비스와 LSF 기반 vLLM 서비스를 병행 운영하기 위한 배포·상태 관리·서비스 탐색 도구다. 기존 Singularity SIF, 모델 가중치, Model Profile 및 LiteLLM을 재사용한다.

> 2026-12-30 기준 저장소 아키텍처 및 기술 설명. 실제 배포·운영 절차는 [guide.md](guide.md)를 우선 참고한다. 이전 PoC의 mode-first 명령어 및 확장자 생략 방식은 사용하지 않는다.

## 현재 구현 범위

| 기능 | 상태 |
|---|---|
| LSF CPU/GPU Job 제출, Profile 및 SIF 선택 | 구현 |
| API/CLI 배포, 조회, Scale-in/out, 종료 Job 복구 | 구현, 기존 CPU 현장 검증 |
| 완전 삭제 및 복수 배포 삭제 | 구현, 최신 코드 현장 검증 필요 |
| test/hpc Router + Manager 병행 배포 | manifest 제공 |
| 엔진당 복수 모델 ID 등록 | 구현, 실제 추론 검증 필요 |
| Controller/API K3s 이관, Prometheus 통합, RollingUpdate | 미구현 또는 보류 |

## API 기반 배포 (MVP, 2026-12-28)

[API / CLI 상세 가이드](docs/api-mvp.md)

기존 API Lifecycle 현장 검증 완료 (완전 삭제 변경 이전 기준). 기존 Controller를 6.2의 --apply --watch --registry-dir 옵션으로 실행하고 동일 desired/state 경로를 사용한다.

### API Server 실행

프로젝트 루트의 별도 터미널에서:

```csh
source lsfctl.env
python3 -u manager/api_server.py --desired ./lsf-controller-test/desired.yaml --state ./lsf-controller-test/state.json --port 18999 |& tee -a logs/api-server.log
```

코드 기본 포트는 18080이나 현장에서는 404 및 요청 로그 미출력 현상으로 18999를 사용한다. 정확한 장애 원인은 미확인이다. API는 loopback 전용이며 토큰을 공개 저장소에 남기지 않는다.

### CLI 사용

최초 설정 시 `python3 -c 'import secrets; print(secrets.token_hex(32))'`로 토큰을 생성하고 다음과 같이 로컬 lsfctl.env를 작성한다. API와 CLI에서 동일 파일을 source한다. 기존 토큰은 재사용한다.

```csh
setenv LSF_VLLM_MANAGER /PATH/TO/lsf-vllm-manager
set path = ( $LSF_VLLM_MANAGER $path )
setenv LSFCTL_ENDPOINT http://127.0.0.1:18999
setenv LSFCTL_TOKEN "REPLACE_WITH_SAME_TOKEN"
```

```csh
chmod 600 lsfctl.env
chmod +x lsfctl
source lsfctl.env
rehash
lsfctl get deployments
```

api-test.yaml 예시 (실제 Profile 파일명 사용):

```yaml
services:
  - name: api-qwen-test
    profile: qwen2.5-0.5b-cpu.yaml
    mode: cpu
    replicas: 1
    enabled: true
    retry_seconds: 30
    env_profile: cpu.env
```

```csh
python3 ./lsfctl apply -f api-test.yaml
python3 ./lsfctl get deployments
python3 ./lsfctl scale api-qwen-test --replicas 2
python3 ./lsfctl scale api-qwen-test --replicas 1
python3 ./lsfctl delete api-qwen-test
# get deployments에서 삭제 대상이 사라진 후 재배포
python3 ./lsfctl get deployments
python3 ./lsfctl apply -f api-test.yaml
```

각 단계의 Job 상태가 안정된 후 다음 명령을 실행한다. apply는 이름별 upsert, delete는 replicas=0, enabled=true 및 내부 deleting=true를 기록하고 Controller가 종료 확인 후 desired/state 항목을 삭제한다. 일시 종료는 scale --replicas 0을 사용한다. API 성공(202)은 설정 저장 완료이며 실제 Job 준비 완료가 아니다. TRACKED는 관리 Job ID 수이며 READY 수가 아니다. bjobs, Controller 로그 및 실제 추론으로 확인한다. API 사용 중 desired 직접 수정 금지. YAML 주석/서식은 유지되지 않는다. 신규 Python 의존성 없음. RollingUpdate 및 launch 설정 참조/inline env 변경은 미지원이며 동일 파일명 내부 변경은 감지하지 않는다.

### API 장애 확인

```csh
tail -f logs/api-server.log
ss -lntp | grep 18999
ps -ef | grep '[a]pi_server.py'
curl -q --noproxy '*' -i -H "Authorization: Bearer $LSFCTL_TOKEN" http://127.0.0.1:18999/healthz
curl -q --noproxy '*' -i -H "Authorization: Bearer $LSFCTL_TOKEN" http://127.0.0.1:18999/api/v1/deployments
```

정상 인증은 200, 토큰 누락/불일치는 401이다. 404와 요청 로그 미출력이 함께 발생하면 Endpoint, 포트, 실행 호스트 및 응답 서버를 확인한다. API 재시작 시 기존 Controller와 Job은 유지된다.

### 현장 검증 결과

사용자 보고 및 체크리스트 기준:

| 항목 | 결과 |
|---|---|
| API 기동, 인증, 조회 (18999) | PASS |
| 신규 배포, 동일 설정 재적용 중복 방지 | PASS |
| Scale-out 1→2, Scale-in 2→1 | PASS |
| 종료 1→0 및 재배포 | PASS |
| API 종료 중 서빙 유지, 재시작 후 조회 | PASS |
| Controller 재시작 중복 방지, Job 강제 종료 후 복구 | PASS |
| 잘못된 토큰 및 토큰 누락 | PASS (401) |
| replicas -1, 9 및 API 문자열 입력 | PASS (400) |
| CLI 문자열 입력 거부, 기존 목표값/Job 유지 | PASS |

다음 단계: API Server/Controller K3s 이관, 모니터링 연동, 안전한 설정 변경 재배포 검토. 별도 DB/Redis/UI는 보류한다.

## 1. 전체 구조

```mermaid
flowchart TD
    U[사용자] --> GW[GW / vLLM Proxy]
    GW --> L[기존 LiteLLM]
    L --> K[기존 K3s vLLM]
    L --> RT[test Router]
    L --> RH[hpc Router]
    RT --> V[LSF vLLM Jobs]
    RH --> V
    CLI[lsfctl] --> API[API Server]
    API --> D[desired.yaml]
    D --> C[Controller: reconcile.py]
    C --> S[state.json]
    C --> W[Wrapper: run_vllm.sh]
    W --> B[LSF bsub / Scheduler]
    B --> E[Runner / Singularity]
    E --> V
    E --> N[NFS Registry]
    C -->|drain marker / GC| N
    C -->|bjobs / bkill| B
    subgraph TEST[test Namespace / Router Pod]
      MT[Discovery Manager] --> JT[backends.json / emptyDir] --> RT
    end
    subgraph HPC[hpc Namespace / Router Pod]
      MH[Discovery Manager] --> JH[backends.json / emptyDir] --> RH
    end
    N --> MT
    N --> MH
    B -->|Job 상태 조회| MT
    B -->|Job 상태 조회| MH
    V -->|health / models| MT
    V -->|health / models| MH
```

| 구성 요소 | 실행 위치 | 역할 |
|---|---|---|
| CLI / API Server | LSF 제출 호스트 | 인증 및 목표 상태 조회/변경 |
| Wrapper | LSF 제출 호스트 | Profile 로딩 및 bsub |
| Runner | LSF 실행 호스트 | IP/Port 결정, Registry 생성, Singularity 실행 |
| Controller | LSF 제출 호스트 | Desired State, Replica, 종료 Job 복구, Scale-in, GC |
| Discovery Manager | K3s Router Pod의 sidecar | LSF 상태와 HTTP 검증, Backend 목록 갱신 |
| OSS Router | K3s | Backend 동적 로딩 및 요청 분산 |
| LiteLLM | 기존 K3s | 기존 API 진입점과 모델 alias 유지 |

Controller와 Discovery Manager는 서로 다른 프로세스다. Controller가 중지되어도 이미 제출된 Job은 유지되며 Discovery Manager가 살아 있다면 정상 Backend 탐색은 계속된다. Controller는 추론 요청 경로에 포함되지 않는다. 위 그림의 두 Router는 연결 가능한 Endpoint를 나타내며 LiteLLM이 반드시 양쪽에 동시에 요청을 분산한다는 의미는 아니다. API/Controller는 현재 제출 서버에서 실행하며 Router의 Namespace에 종속되지 않는다.

## 2. 사전 준비 및 소스 반입

- LSF CLI 사용 권한 및 csh/tcsh, Bash, Python 3.8+ 환경.
- 실행 호스트에 Singularity 및 모드에 맞는 vLLM SIF. GPU는 드라이버 및 LSF GPU 할당 정책 검증 필요.
- 제출/실행 호스트에서 동일 절대 경로로 접근할 수 있는 NFS 프로젝트, 모델 및 Profile 경로.
- K3s 노드에서 Registry와 LSF Client 접근 가능, Manager Pod에서 LSF CLI 및 DNS/HTTP 통신 가능.
- Controller는 제출 계정과 동일한 LSF 계정으로 실행. Registry 디렉터리 생성/삭제 권한과 Manager 읽기 권한 필요.
- YAML 사용 시 PyYAML 필요. 폐쇄망에서는 승인된 이미지 및 wheel 반입 절차 사용.

[소스 main.tar.gz 다운로드](https://github.com/isabel20011/lsf-vllm-manager/archive/refs/heads/main.tar.gz)

```csh
tar -xzf lsf-vllm-manager-main.tar.gz
cd lsf-vllm-manager-main
mkdir -p logs registry lsf-controller-test lsf-profiles env-profiles
```

기존 설치 업데이트 시 Controller를 먼저 중지하고 settings.csh, desired, state 및 로컬 Router 설정을 백업한다. 실행 중인 Job이 참조하는 공유 Profile과 스크립트를 무단으로 덮어쓰지 않는다. 새 버전과 기존 state의 호환성을 확인한다. SIF와 가중치는 소스에 포함되지 않는다.

## 3. 최초 환경 설정

### 3.1 settings.csh

최초 한 번만 복사한다. 기존 파일이 있으면 덮어쓰지 않는다.

```csh
cp wrapper/settings.example.csh wrapper/settings.csh
vi wrapper/settings.csh
```

```csh
set singularity_env = "/path/to/singularity/env.csh"
set lsf_env = "/path/to/lsf/conf/cshrc.lsf"
set shared_root = "/path/to/shared/lsf-vllm-manager"
set profile_dir = "/path/to/existing/vllm/profiles"
set model_dir = "/path/to/existing/models"
set image_dir = "/path/to/existing/images"
set cpu_image = "vllm-cpu.sif"
set gpu_image = "vllm-gpu.sif"
set mock_image = "$gpu_image"
set queue = "normal"
set slots = 4
set lsf_profile_dir = "$shared_root/lsf-profiles"
set env_profile_dir = "$shared_root/env-profiles"
```

| 변수 | 설명 |
|---|---|
| singularity_env / lsf_env | csh 문법의 환경 초기화 파일 |
| shared_root | 실제 프로젝트의 공유 절대 경로 |
| profile_dir / model_dir | 기존 모델 설정 및 가중치 경로 |
| image_dir | SIF 저장 디렉터리 |
| cpu_image / gpu_image / mock_image | 모드별 SIF 파일명 |
| queue / slots | 기본 LSF Queue 및 Slot 수 |
| lsf_profile_dir / env_profile_dir | 선택적 LSF/ENV Profile 디렉터리 |

Wrapper가 settings.csh를 자동으로 source한다. 별도로 Controller 또는 bjobs를 실행할 터미널에는 LSF 환경을 직접 로딩해야 한다.

```csh
source /path/to/lsf/conf/cshrc.lsf
which bjobs
lsid
bjobs
python3 --version
python3 -c 'import yaml; print(yaml.__version__)'
```

PyYAML이 없으면 승인된 wheel 디렉터리를 사용한다.

```csh
python3 -m pip install --user --no-index --find-links /path/to/wheels -r manager/requirements.txt
```

### 3.2 Model Profile

기존 vLLM YAML을 재사용한다. 예: profile_dir/qwen2.5-0.5b-cpu.yaml.

```yaml
model: /path/to/existing/models/Qwen2.5-0.5B-Instruct
served-model-name: qwen2.5-0.5b-cpu
dtype: float32
tensor-parallel-size: 1
pipeline-parallel-size: 1
max-model-len: 1024
max-num-seqs: 1
max-num-batched-tokens: 1024
enforce-eager: true
```

CPU용 SIF 기준의 테스트 예시다. GPU 모델은 해당 모델과 GPU 자원에 맞는 기존 YAML을 사용한다. 모델 경로와 심볼릭 링크 대상은 컨테이너 내부에서도 접근 가능해야 한다. Profile 파일명, Controller 서비스명, 실제 API 모델 ID는 서로 달라도 된다. Router는 /v1/models에서 반환된 실제 ID를 사용한다. 복수 served-model-name도 지원한다.

```yaml
served-model-name:
  - flash
  - qwen4
```

위 이름은 동일 엔진의 별칭 예시이며 서로 다른 모델 가중치를 동시에 로딩하는 설정은 아니다.

### 3.3 LSF Profile (선택)

```csh
cp lsf-profiles/normal.csh.example lsf-profiles/normal.csh
vi lsf-profiles/normal.csh
```

```csh
set queue = "normal"
set slots = 4
set hostgroup = "YOUR_HOSTGROUP"
```

hostgroup은 실제 LSF 그룹명으로 교체한다. 미지정 또는 빈 문자열이면 Scheduler 기본 배치 정책을 따른다.

```csh
bmgroup -w
bqueues -l normal
```

Wrapper는 hostgroup이 지정되면 bsub -m으로 전달한다. 단일 호스트 span[hosts=1]을 사용한다. GPU 모드에서는 -gpu num=N:mode=exclusive_process를 요청한다. 메모리 select/rusage 자동 설정은 보류 상태다. LSF Profile은 csh로 실행되는 신뢰된 설정 파일이므로 쓰기 권한을 제한한다.

### 3.4 ENV Profile (선택)

```csh
cp env-profiles/cpu.env.example env-profiles/cpu.env
vi env-profiles/cpu.env
```

```dotenv
VLLM_CPU_KVCACHE_SPACE=1
VLLM_CPU_OMP_THREADS_BIND=nobind
OMP_NUM_THREADS=3
```

KEY=VALUE 형식이며 export, setenv, shell 명령 실행 방식이 아니다. 빈 줄과 주석을 허용한다. 따옴표는 shell처럼 제거되지 않으므로 필요한 값만 적는다. Runner가 SINGULARITYENV_ 접두어를 붙여 전달한다. desired.yaml의 inline env가 동일 이름의 ENV Profile 값을 덮어쓴다. CUDA_VISIBLE_DEVICES 및 LSB_, LSF_, SINGULARITY, APPTAINER 접두어는 직접 지정할 수 없다. 비밀값은 Profile/inline env에 넣지 않는다. Base64는 암호화가 아니다.

## 4. 수동 모델 배포 (Wrapper)

프로젝트 루트에서 실행한다.

```csh
# 사용 가능한 Profile 목록
csh wrapper/run_vllm.csh

# 도움말
csh wrapper/run_vllm.csh --help

# CPU (기본 모드)
csh wrapper/run_vllm.csh qwen2.5-0.5b-cpu.yaml

# CPU + LSF/ENV Profile
csh wrapper/run_vllm.csh qwen2.5-0.5b-cpu.yaml -l normal.csh -e cpu.env

# GPU (파일명과 GPU 수는 예시)
csh wrapper/run_vllm.csh gpu-model.yaml -m gpu -g 4 -l normal.csh -e gpu.env -i vllm-0.33.0.sif

# 제출만 하고 반환
csh wrapper/run_vllm.csh qwen2.5-0.5b-cpu.yaml -e cpu.env --submit-only
```

run_vllm.sh도 동일 인자 형식을 지원한다. Model Profile은 첫 번째 위치 인자이며 확장자까지 입력한다. 이전 cpu PROFILE 형식은 사용하지 않는다.

| 옵션 | 의미 |
|---|---|
| MODEL_FILE | Model Profile 파일명 (필수) |
| -m cpu/gpu/mock | 실행 모드, 기본 cpu |
| -g N | GPU 모드 필수 GPU 수 |
| -l FILE | LSF Profile 파일명 |
| -e FILE | ENV Profile 파일명 |
| -i IMAGE.sif | image_dir 아래 SIF 파일명, 생략 시 모드별 기본 이미지 |
| --submit-only | Job ID 출력 후 종료. 마지막 인자로 지정 |

GPU 수는 Model Profile의 TP/PP/DP, 모델 크기 및 GPU 메모리와 일치하도록 운영자가 결정한다. 자동 계산하지 않는다. Mock은 인프라 확인용이며 실제 추론이나 Router 등록을 지원하지 않는다.

정상 제출 시 SUBMITTED_JOB_ID=숫자가 출력된다. 기본 실행은 RUN 대기 후 bpeek 로그를 추적한다. Ctrl+C는 로컬 모니터링만 종료하며 LSF Job은 취소하지 않는다.

```csh
bjobs -l JOB_ID
bjobs -p JOB_ID
bpeek -f JOB_ID
tail -n 100 logs/JOB_ID.log
tail -n 100 logs/JOB_ID.error
cat registry/JOB_ID.json
python3 wrapper/discover.py "$PWD" JOB_ID
python3 wrapper/verify_vllm.py JOB_ID
```

JOB_ID 등 대문자 자리표시자는 실제 값으로 교체한다. RUN 및 Registry 생성만으로 준비 완료를 의미하지 않는다. /health, /v1/models 및 실제 추론까지 확인한다. LSF 로그 파일은 정책에 따라 늦게 기록될 수 있다.

수동 Job 종료: bkill JOB_ID. Controller가 관리하는 Job은 직접 종료하면 자동 재배포될 수 있으므로 정상적인 축소에는 lsfctl scale/delete를 사용한다 (API 미사용 시 desired.yaml).

## 5. Router 및 Discovery Manager 구성 (K3s)

| 배포 파일 | Namespace | 저장소 Router 이미지 |
|---|---|---|
| deploy/lsf-router-test.yaml | test | 기존 0.1.9 개발 이미지 |
| deploy/lsf-router-hpc.yaml | hpc | v0.1.14 |

각 YAML은 Service와 Deployment를 함께 정의한다. Deployment는 replicas 1, Recreate 전략이며 Router와 Manager는 동일 Pod의 별도 컨테이너다. init-config가 초기 JSON을 생성하고 Manager는 emptyDir에 설정을 기록하며 Router는 읽기 전용으로 마운트한다. watch.py는 Namespace별 ConfigMap lsf-manager-code로 관리한다. 두 Namespace의 Deployment/Service 이름과 포트가 같아도 충돌하지 않는다. 동일 Registry를 읽는 경우 동일 엔진을 발견하므로 LSF 조회 및 Health Check 부하는 증가하고 추론 자원은 공유한다.

기존 배포가 정상 동작한다면 재설치하지 않고 로컬 설정을 유지한다. 신규 테스트 환경은 deploy/lsf-router-test.yaml을 복사하여 사용한다.

```csh
kubectl get namespace test
# test가 없을 때만 생성
kubectl create namespace test
cp deploy/lsf-router-test.yaml deploy/router-local.yaml
vi deploy/router-local.yaml
```

수정할 항목:

- REPLACE_NODE: NFS와 LSF Client에 접근 가능한 K3s 노드.
- REPLACE_PYTHON_IMAGE: Bash/Python 및 LSF 바이너리 호환 라이브러리를 갖춘 승인 이미지.
- REPLACE_LSF_ROOT: LSF Client 절대 경로. Pod 내부에도 동일 경로로 mount.
- REPLACE_REGISTRY_PATH: shared_root/registry의 실제 절대 경로.
- ALLOWED_CIDRS: 승인된 LSF 실행 호스트 IPv4 대역.
- REGISTRY_DIR: 기본 /registry. 프로젝트 전체를 /registry로 mount했다면 /registry/registry로 명시.
- Manager의 LSF_PROFILE은 Bash용 profile.lsf 사용. Pod 계정/UID 및 LSF 조회 권한 확인.

```csh
kubectl create configmap lsf-manager-code --from-file=watch.py=manager/watch.py -n test --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f deploy/router-local.yaml
kubectl rollout status deployment/lsf-vllm-router -n test
kubectl exec -n test deployment/lsf-vllm-router -c manager -- bash -c 'source "$LSF_PROFILE"; lsid; bjobs'
kubectl logs -n test deployment/lsf-vllm-router -c manager --tail=100
kubectl exec -n test deployment/lsf-vllm-router -c manager -- cat /config/backends.json
```

watch.py 변경 후 ConfigMap을 다시 적용하고 Deployment를 재시작한다. 단일 Router replica이므로 재시작 시 서비스 중단 가능성이 있다.

**Router 버전 주의:** 저장소의 테스트 manifest는 기존 0.1.9 개발 이미지 기준이다. 현장에서는 v0.1.14 기동도 확인했으나 저장소 manifest는 변경하지 않았다. v0.1.14를 사용하는 로컬 manifest에서는 기존 static-backends/static-models CLI 인자를 제거하고 init-config 및 dynamic JSON을 유지한다.

```yaml
image: lmcache/lmstack-router:v0.1.14
args:
  - --port
  - "8000"
  - --service-discovery
  - static
  - --routing-logic
  - roundrobin
  - --dynamic-config-json
  - /config/backends.json
```

버전별 API 및 회귀 검증은 별도로 수행한다. /v1/messages는 Router와 실제 Backend 양쪽 지원이 필요하다.

### HPC 환경 추가 배포

기존 test Deployment는 유지한다. hpc가 없으면 먼저 생성한다.

```bash
kubectl create namespace hpc
```

deploy/lsf-router-hpc.yaml의 REPLACE_NODE, REPLACE_PYTHON_IMAGE, REPLACE_LSF_ROOT, REPLACE_EXECUTION_CIDRS, REPLACE_PROJECT_ROOT 및 사내 이미지 경로를 설정한다. HPC manifest는 프로젝트 루트를 /registry에 마운트하고 REGISTRY_DIR=/registry/registry를 사용한다. NetworkPolicy, LSF Client 및 NFS 접근 권한을 확인한다.

```bash
kubectl create configmap lsf-manager-code --from-file=watch.py=manager/watch.py -n hpc --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f deploy/lsf-router-hpc.yaml
kubectl rollout status deployment/lsf-vllm-router -n hpc
kubectl logs -n hpc deploy/lsf-vllm-router -c manager --tail=100
kubectl exec -n hpc deploy/lsf-vllm-router -c manager -- cat /config/backends.json
```

watch.py 갱신 시 대상 Namespace의 ConfigMap을 다시 적용하고 다음 명령을 실행한다.

```bash
kubectl rollout restart deployment/lsf-vllm-router -n hpc
kubectl rollout status deployment/lsf-vllm-router -n hpc
```

test도 갱신하려면 별도로 수행한다. API/Controller/LSF Job 재시작은 필요 없다. 단일 replica의 Router 재시작은 추론 중단을 유발할 수 있다.

### Discovery 동작

Manager는 기본 5초 대기 간격으로 Registry를 검사한다. drain marker, LSF RUN 여부, 실행 Host/IP, 허용 CIDR, Port(9610~19609), /health 및 /v1/models를 검증한다. 정상 Job의 /v1/models에 포함된 모든 유효한 모델 ID를 chat 유형으로 등록한다. 중복 ID는 제거하며 빈 목록, 빈 ID, 문자열이 아닌 ID 또는 쉼표 포함 ID가 있으면 해당 Job 전체를 제외한다. 동일 URL을 ID별로 반복하여 static_backends/static_models/static_model_types의 위치를 일치시킨다. 예: `static_backends: http://IP:PORT,http://IP:PORT`, `static_models: flash,qwen4`, `static_model_types: chat,chat`. 검증 실패 Job은 제외하며 모든 Backend가 사라지면 sentinel을 게시한다. Router는 backends.json을 동적으로 로딩한다. Controller와 무관하게 수동 Job도 조건 충족 시 탐색할 수 있다.

## 6. Controller 기반 자동 배포

### 6.1 desired.yaml 작성

```csh
mkdir -p lsf-controller-test
cp manager/desired.yaml.example lsf-controller-test/desired.yaml
vi lsf-controller-test/desired.yaml
```

기존 desired 파일이 있으면 복사로 덮어쓰지 않는다.

```yaml
services:
  - name: qwen-cpu-test
    profile: qwen2.5-0.5b-cpu.yaml
    image: vllm-cpu.sif
    mode: cpu
    replicas: 1
    enabled: true
    lsf_profile: normal.csh
    env_profile: cpu.env
    env:
      - name: OMP_NUM_THREADS
        value: "3"
    retry_seconds: 30
    max_submissions: 5
    submission_window_seconds: 3600
    missing_confirmations: 3
    scale_in_grace_seconds: 60
```

Profile을 사용하지 않으면 lsf_profile/env_profile을 null로 지정한다. inline env가 없으면 env: []로 둔다. GPU 서비스는 mode: gpu 및 gpu_count: 4 (실제 필요 수로 변경)를 지정한다. 여러 모델은 services 아래 항목을 추가하며 name은 중복되지 않아야 한다.

| 필드 | 설명 |
|---|---|
| name | Controller의 고유 서비스 식별자 |
| profile | Model Profile 전체 파일명 |
| image | 선택적 SIF 파일명, image_dir 기준 |
| mode / gpu_count | cpu 또는 gpu / GPU 수(1~8) |
| replicas | 목표 활성 Job 수(0~8), PEND 포함 |
| enabled | true 자동 관리, false 일시 중지 |
| lsf_profile / env_profile | 선택적 Profile 파일명 |
| env | name/value 문자열 목록, ENV Profile보다 우선 |
| retry_seconds | 제출 간 최소 간격, 30~86400초 |
| max_submissions | 시간 창 내 최대 제출 시도, 기본 5 |
| submission_window_seconds | 제출 제한 시간 창, 기본 3600초 |
| missing_confirmations | Job 부재 연속 확인 횟수, 기본 3 |
| scale_in_grace_seconds | RUN/SUSP Job 종료 유예, 기본 60초 |

### 6.2 Dry-run 및 실행

```csh
source /path/to/lsf/conf/cshrc.lsf
python3 -m py_compile manager/reconcile.py manager/registry_gc.py manager/watch.py
python3 -u manager/reconcile.py \
  --desired ./lsf-controller-test/desired.yaml \
  --state ./lsf-controller-test/state.json \
  --wrapper wrapper/run_vllm.sh \
  --registry-dir ./registry
```

WOULD SUBMIT은 dry-run 결과이며 실제 Job을 제출하지 않는다. dry-run도 동일 state lock을 사용하므로 기존 Controller 실행 중에는 별도 실행하지 않는다.

실제 상시 관리:

```csh
python3 -u manager/reconcile.py \
  --desired ./lsf-controller-test/desired.yaml \
  --state ./lsf-controller-test/state.json \
  --wrapper wrapper/run_vllm.sh \
  --registry-dir ./registry \
  --apply --watch |& tee -a logs/controller.log
```

--apply는 실제 변경, --watch는 반복 실행, --registry-dir은 Scale-in과 GC 활성화다. Controller는 매 주기 desired/state를 읽고 순차 처리한 후 10초 대기한다. LSF 조회 및 GC 시간에 따라 반영이 지연될 수 있다. 한 서비스당 주기별 최대 한 Job을 제출한다. 동일 state 경로의 중복 Controller 실행은 flock으로 차단한다. 서로 다른 state 경로는 중복 배포를 방지하지 못한다.

### 6.3 운영 명령 및 Replica 관리

API 운영 시 상단 lsfctl 명령을 우선 사용한다. 아래 표는 목표 상태의 의미이며 API 사용 중 직접 편집하지 않는다.

| 목적 | desired 설정 |
|---|---|
| 시작 / 재개 | enabled: true, replicas: N |
| Scale-out | enabled: true, replicas 증가 |
| Scale-in | enabled: true, replicas 감소 |
| 모든 관리 Job 종료 | enabled: true, replicas: 0 |
| 자동 관리 일시 중지 | enabled: false |

**enabled: false는 Stop이 아니다.** 기존 RUN/PEND Job을 유지하고 제출 및 Scale-in을 중지한다. PEND Job은 나중에 RUN으로 전환될 수 있다. 종료하려면 enabled: true와 replicas: 0을 사용한다.

Scale-in은 PEND 우선, 그 외 높은 Job ID 우선이다. 소유자 및 Job 이름을 검증하고 JOB_ID.drain을 생성한다. Manager는 해당 Backend를 제외한다. PEND는 유예 없이 bkill 가능하며 RUN/SUSP는 기본 60초 대기 후 상태를 재확인하고 bkill한다. 종료 확인 전까지 state에 ID를 유지한다. 현재 drain은 best effort이며 Router reload ACK 및 진행 중인 요청 완료를 보장하지 않는다.

Controller가 직접 제출한 Job만 관리한다. 수동 Job은 자동 인수하지 않는다. 같은 모델을 수동 배포하고 desired에 추가하면 별도 Job이 생성될 수 있다.

### 6.4 Controller 중지 및 재시작

실행 터미널에서 Ctrl+C로 중지하고 프로세스가 종료됐는지 확인한다.

```csh
ps -ef | grep '[r]econcile.py'
bjobs -u all -w
cat ./lsf-controller-test/state.json
```

기존 Job은 유지된다. 동일 계정, 클러스터, desired 및 state 경로로 6.2의 명령을 재실행하면 기존 관리 Job을 인식한다. state.json을 삭제하거나 state.lock을 제거하지 않는다.

### 6.5 배포 설정 변경 및 모델 삭제

replicas, enabled, 재시도 및 유예 시간은 반복 실행 중 변경 가능하다. mode/profile/gpu_count 변경은 IDENTITY CHANGED, lsf_profile/env_profile/inline env/image 변경은 LAUNCH CONFIG CHANGED로 해당 서비스 관리가 중단된다. 기존 Job은 자동 종료되지 않는다. Profile 파일 내용 변경은 감지하지 않으므로 기존/신규 Job 간 설정 불일치가 발생할 수 있다.

현재 안전한 설정 교체 절차:

1. 기존 배포 설정을 유지하고 lsfctl delete NAME 실행 (API 미사용 시 enabled: true, replicas: 0).
2. 관리 Job 전체 종료, state의 jobs가 빈 목록이고 uncertain이 false인지 확인. 미확정 제출이 있으면 먼저 조사.
3. API 사용 시 get deployments에서 삭제 대상이 사라진 후 동일 name으로 변경된 YAML을 apply한다. API 미사용 시 0으로 축소하는 것만으로는 기록이 삭제되지 않는다.
4. replicas를 목표 수로 설정하고 새 Job의 health/models 및 추론 확인.

이미 설정을 변경해 오류가 발생했다면 이전 설정을 복원한 후 종료한다. desired에서 서비스 항목을 바로 삭제하면 기존 Job은 종료되지 않는다. RollingUpdate 및 실행 중 동일 name의 자동 설정 갱신은 아직 구현되지 않았다. delete 완료 후 이름 재사용은 지원한다.

## 7. LiteLLM 연동

기존 LiteLLM 1.82.1 배포 및 DB/로깅 구조를 유지한다. 새 API 모델은 기존 model_config.yaml의 model_list에 등록한다.

```yaml
model_list:
  - model_name: lsf-qwen-test
    litellm_params:
      model: openai/qwen2.5-0.5b-cpu
      api_base: http://lsf-vllm-router.test.svc.cluster.local:8000/v1
      api_key: EMPTY
```

HPC 전환 시 api_base를 `http://lsf-vllm-router.hpc.svc.cluster.local:8000/v1`로 변경한다. 복수 ID는 필요한 각 모델 alias를 LiteLLM에 별도로 등록한다. EMPTY는 인증 없는 테스트 Backend 예시이며 실제 인증 정책을 따른다. 기존 모델 항목을 덮어쓰지 않고 추가한다. 기존 ConfigMap 적용 및 LiteLLM Deployment 재시작 절차를 따른다. 신규 모델 자동 등록은 보류 상태다. 이미 등록된 동일 모델의 Replica 변화에는 LiteLLM 설정 변경이 필요 없다.

```csh
kubectl exec -n test LITELLM_POD -- curl -sS http://127.0.0.1:4000/v1/models
kubectl exec -n test LITELLM_POD -- curl -sS http://127.0.0.1:4000/v1/chat/completions -H 'Content-Type: application/json' -d '{"model":"lsf-qwen-test","messages":[{"role":"user","content":"Hello"}],"max_tokens":32}'
```

Pod 이름과 alias는 실제 값으로 변경하고 필요 시 승인된 인증 헤더를 사용한다. 키를 명령 기록이나 공개 문서에 남기지 않는다. Pod에 curl이 없다면 승인된 테스트 클라이언트를 사용한다.

## 8. State / Registry / 로그 관리

| 파일 | 역할 |
|---|---|
| lsf-controller-test/desired.yaml | 목표 설정 |
| logs/api-server.log | 위 tee 명령 사용 시 API 요청 로그 |
| lsf-controller-test/state.json | Controller 관리 Job ID, identity, fingerprint, scope, 재시도 상태 |
| lsf-controller-test/state.lock | 단일 Controller 잠금 |
| lsf-controller-test/state.gc.json | GC 관찰 기록 |
| registry/JOB_ID.json | Runner가 게시한 후보 Endpoint |
| registry/JOB_ID.drain | Discovery 제외 표시 |
| logs/JOB_ID.log / .error | LSF stdout/stderr |
| logs/controller.log | 위 tee 명령 사용 시 Controller 로그 |
| Pod /config/backends.json | Manager가 생성한 Router 설정 |

GC는 기본 300초 간격으로 검사하고 DONE/EXIT/MISSING 상태 및 파일 정보가 최소 3600초, 3회 이상 관찰된 경우 재확인 후 JSON과 해당 drain을 삭제한다. RUN/PEND 및 불명확한 상태는 보존한다. 로그는 삭제하지 않는다. GC는 공유 Registry 전체를 대상으로 하므로 같은 LSF 클러스터 범위와 권한을 확인한다. requeue와 삭제의 원자성은 보장하지 않는다.

## 9. 장애 대응

| 로그 / 증상 | 의미 및 확인 사항 |
|---|---|
| WOULD SUBMIT | dry-run. 실제 실행은 --apply 필요 |
| replicas_satisfied | 목표 활성 Job 수 충족. PEND도 포함 |
| disabled | 자동 관리 중지. 종료는 true/0 사용 |
| IDENTITY CHANGED | mode/profile/gpu_count 변경 또는 구버전 state |
| LAUNCH CONFIG CHANGED | LSF/ENV Profile 이름, inline env 또는 image 변경 |
| existing controller state is incompatible | 기존 상태와 설정 불일치. 삭제 완료 및 내부 파일 경로 확인 |
| lsfctl 허가 거부 | chmod +x lsfctl, rehash 및 실행 경로 확인 |
| Expected one chat model ID without commas | 구버전 watch.py 확인 및 ConfigMap 갱신 |
| Expected non-empty chat model IDs without commas | /v1/models의 ID 유효성 확인 |
| uncertain_submission_or_missing_confirmation | 미확정 제출 또는 Job 부재 확인 중 |
| STATUS UNKNOWN | LSF 상태 조회 불확실. 중복 제출 방지를 위해 중지 |
| MISSING_PENDING / STALE_REMOVED | 부재 연속 확인 / stale ID 제거 |
| rolling_submission_limit / cooldown | 제출 제한 또는 재시도 간격 |
| SCALE_IN ownership/name verification failed | LSF 소유자 및 vllm_ + 전체 Profile 파일명 불일치 |
| BKILL rc=0 | 종료 요청 성공. 실제 EXIT/DONE 별도 확인 |
| PEND 지속 | Queue, Hostgroup, GPU/Slot 및 정책 확인 |
| RUN인데 Backend 없음 | Registry, drain, DNS/CIDR, Port, HTTP 및 모델 ID 확인 |

```csh
bjobs -u all -w
bjobs -a JOB_ID
bjobs -l JOB_ID
bhist -l JOB_ID
bjobs -noheader -o "user job_name" JOB_ID
kubectl logs -n test deployment/lsf-vllm-router -c manager --tail=100
kubectl logs -n test deployment/lsf-vllm-router -c router --tail=100
```

미확정 제출은 bsub 전에 uncertain=true를 기록하고 유일한 Job ID를 확인해야 해제하는 안전장치다. Wrapper 사전 오류도 이 상태를 남길 수 있다. Controller 중지 후 state와 LSF 전체 Job/이력을 비교하고 실제 제출 여부를 확인한다. 확인되지 않은 Job이 없다는 근거가 확보된 경우에만 백업 후 해당 서비스의 uncertain을 수동 복구한다. 실제 제출된 Job이 있으면 먼저 운영자가 식별하고 안전하게 종료/정리한다. 무조건 재제출하거나 전체 state를 초기화하지 않는다. missing 확인은 자동 진행되며 조회 실패 시 차단될 수 있다.

Wrapper 디버깅은 실제 Job을 제출할 수 있으므로 Controller를 중지하고 중복 Job이 없는지 확인한 후 전용 테스트 Profile로 수행한다.

```csh
csh -x wrapper/run_vllm.sh qwen2.5-0.5b-cpu.yaml -l normal.csh -e cpu.env --submit-only
```

## 10. 검증 상태 및 한계

현장 사용자 보고 기준 완료: CPU 실제 추론, 수동/자동 배포, Hostgroup, ENV Profile 및 inline ENV, Scale-out, RUN/PEND Scale-in, Backend 동적 등록/제거, Registry GC, Controller 재시작 후 Job 인식, 이전 코드 기준 종료 Job 복구 및 LiteLLM 연동.

API MVP 및 API 경유 종료 Job 복구, Controller 재시작 검증은 상단 참조.

추가 검증: 최신 완전 삭제 및 동일 이름 이미지 변경 재배포, 복수 ID별 실제 추론, test/hpc 동시 Discovery 및 전환, Scale-in 중 추론/streaming 유지, Router reload 순서, 중복 Controller, GC 정상 파일 보존, YAML 오류 복구, 24시간 안정성, GPU 실환경 및 Router 버전 회귀.

현재 미구현 또는 보류: 자동 설정 교체/RollingUpdate, 수동 Job 인수, RUN 상태의 비정상 엔진 자동 재기동, 자동 brequeue 정책, Controller Kubernetes 이관, HA, 모니터링 통합, Redis, 메모리 자원 정책, 다중 노드 Ray, 신규 LiteLLM 모델 자동 등록. Router native health는 요청 분산에서 Backend를 제외할 수 있지만 LSF Job 자체를 복구하지 않는다.

## 11. 관련 문서

- [최신 배포 및 운영 가이드](guide.md)
- [전체 아키텍처 및 동작 원리](docs/architecture-flow.md)
- [Discovery 및 Router 검증](docs/lsf-manager-test-steps.md)
- [Self-healing 검증](docs/self-healing-test.md)
- [Controller 안정화 검증](docs/controller-stability-test.md)
- [Scale-in / Hostgroup / Registry GC / YAML 검증](docs/scale-in-registry-yaml-test.md)
- [잔여 안정성 Hands-on 테스트](docs/remaining-controller-tests.md)
- [Router Native Health 검증](docs/router-native-health-test-detailed.md)
- [LiteLLM 통합 검증](docs/litellm-integration-test.md)
- [Wrapper 초기 PoC 기록](wrapper/README.md) — 구버전 사용법 포함, 루트 README 우선.

공개 저장소에는 실제 사내 경로, IP, 인증정보, lsfctl.env, settings.csh, 로컬 manifest, desired/state, Registry, 로그, 가중치 및 SIF를 커밋하지 않는다. 이 가이드는 저장소 코드와 현장 보고를 바탕으로 작성했으며 모든 예시 명령의 실제 HPC 재실행을 의미하지 않는다.

### 삭제 기능 변경 검증 안내

기존 논리 삭제 테스트 결과는 이전 버전 기준이다. 신규 완전 삭제는 실제 LSF 환경에서 별도 검증해야 한다. Controller와 API Server를 함께 업데이트하고 동일 --desired/--state 경로 및 --registry-dir 옵션을 사용한다. 삭제 중 uncertain 또는 상태 조회 오류가 있으면 기록을 유지한다. Job 로그는 유지하며 Registry는 기존 GC 정책을 따른다. 사용자 apply 입력 YAML 파일명은 자유롭고 내부 --desired 파일과 구분한다.
