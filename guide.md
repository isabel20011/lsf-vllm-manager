# LSF 기반 vLLM 모델 배포 가이드

## 1. 개요

LSF 기반 GPU 환경에서 vLLM 모델을 배포하고 관리하기 위한 가이드입니다.

`lsfctl` 명령어를 통해 모델 배포, 상태 조회, Replica 조정 및 배포 종료가 가능합니다.

## 2. 시스템 구성 및 초기 기동

### 2.1 구성 및 역할

```text
관리: lsfctl -> API Server -> desired.yaml -> Controller -> Wrapper -> LSF Job
발견: LSF Job -> registry/*.json -> Discovery Manager -> backends.json -> Router
추론: 사용자 -> GW -> vLLM Proxy -> LiteLLM -> Router -> vLLM Engine
```

| 구성 요소 | 실행 위치 | 역할 |
|---|---|---|
| lsfctl | LSF 제출 서버 | 관리 명령 전달 |
| api_server.py | LSF 제출 서버 | 배포 설정 관리 |
| reconcile.py | LSF 제출 서버 | Job 제출, 자동 복구, Scale-in 및 삭제 |
| wrapper/run_vllm.sh | LSF 제출 서버 | bsub 실행 |
| manager/watch.py | K3s Manager 컨테이너 | Registry, LSF 상태 및 엔진 응답 검증 |
| Router | K3s Router 컨테이너 | 모델별 추론 요청 전달 |

API Server와 Controller는 현재 K3s로 이관하지 않고 제출 서버에서 실행합니다.

### 2.2 K3s Router 및 Discovery Manager 배포

`deploy/lsf-router-test.yaml`과 `deploy/lsf-router-hpc.yaml`은 환경별 배포 파일입니다. 각각 Service와 Deployment를 정의하며, Deployment의 Pod에는 Router와 Manager 컨테이너가 함께 실행됩니다. initContainer는 초기 backends.json을 생성합니다.

HPC YAML은 Router v0.1.14, replicas 1, Recreate 전략, ClusterIP 8000을 사용합니다. 기존 test YAML의 Router 버전은 다를 수 있으므로 현장 설정을 확인합니다.

배포 전 REPLACE_NODE, REPLACE_PYTHON_IMAGE, REPLACE_LSF_ROOT, REPLACE_EXECUTION_CIDRS, REPLACE_PROJECT_ROOT를 현장 값으로 교체하고 필요한 이미지를 사내 Registry 경로로 지정합니다. HPC YAML은 프로젝트 루트를 /registry에 마운트하고 REGISTRY_DIR=/registry/registry를 사용합니다. Registry 디렉터리 자체를 마운트하는 경우 REGISTRY_DIR도 /registry로 맞춥니다. 대상 노드에서 공유 경로와 LSF 클라이언트가 접근 가능해야 합니다.

hpc Namespace가 없는 경우 먼저 생성합니다.

```bash
kubectl create namespace hpc
```

```bash
kubectl create configmap lsf-manager-code \
  --from-file=watch.py=manager/watch.py \
  -n hpc --dry-run=client -o yaml | kubectl apply -f -

kubectl apply -f deploy/lsf-router-hpc.yaml
kubectl rollout status deployment/lsf-vllm-router -n hpc
kubectl get deploy,pod,svc -n hpc
```

| 환경 | Router Endpoint |
|---|---|
| test | http://lsf-vllm-router.test.svc.cluster.local:8000/v1 |
| hpc | http://lsf-vllm-router.hpc.svc.cluster.local:8000/v1 |

두 환경은 동시에 실행할 수 있습니다. 동일 Registry를 읽으면 동일 엔진을 등록하며, Pod별 emptyDir의 backends.json은 독립적입니다. Manager는 Job을 제출하지 않지만 LSF 조회와 Health Check 부하는 증가합니다. 두 Router의 추론 요청은 동일 엔진 자원을 공유합니다. NetworkPolicy 및 LSF 연결을 확인한 뒤 LiteLLM api_base를 전환합니다.

### 2.3 Controller 실행

프로젝트 루트에서 LSF 환경을 source하고 lsid 및 bjobs를 확인합니다. Python 3, PyYAML, Singularity 및 wrapper/settings.csh 설정이 필요합니다. 최초 설치 시에만 내부 관리 디렉터리와 파일을 준비합니다.

```csh
mkdir -p lsf-controller-test logs registry
```

내부 desired.yaml이 없는 신규 환경에서만 다음 내용으로 생성합니다.

```yaml
services: []
```

기존 desired/state 파일은 덮어쓰지 않습니다.

```csh
python3 -u manager/reconcile.py \
  --desired ./lsf-controller-test/desired.yaml \
  --state ./lsf-controller-test/state.json \
  --wrapper wrapper/run_vllm.sh \
  --registry-dir ./registry \
  --apply --watch |& tee -a logs/controller.log
```

--registry-dir은 Scale-in 및 Registry GC를 활성화하므로 현재 운영 방식에서는 반드시 지정합니다. 동일 상태 파일에 대해 Controller를 중복 실행하지 않습니다.

### 2.4 CLI 환경 설정 및 API Server 실행

토큰이 없는 최초 설정 시 생성합니다.

```csh
python3 -c 'import secrets; print(secrets.token_hex(32))'
```

lsfctl.env 예시 (경로와 토큰은 현장 값으로 교체):

```csh
#!/bin/csh
setenv LSF_VLLM_MANAGER /PATH/TO/lsf-vllm-manager
set path = ( $LSF_VLLM_MANAGER $path )
setenv LSFCTL_ENDPOINT http://127.0.0.1:18999
setenv LSFCTL_TOKEN "GENERATED_TOKEN"
```

```csh
chmod 600 lsfctl.env
chmod +x lsfctl
source lsfctl.env
rehash
```

별도 터미널에서 프로젝트 루트로 이동하여 동일 환경을 source한 후 실행합니다.

```csh
source lsfctl.env
python3 -u manager/api_server.py \
  --desired ./lsf-controller-test/desired.yaml \
  --state ./lsf-controller-test/state.json \
  --port 18999 |& tee -a logs/api-server.log
```

API 기본 포트는 18080이나 위 예시는 현장 테스트 포트 18999를 사용합니다. CLI Endpoint와 API 포트 및 인증 토큰이 일치해야 합니다. API는 127.0.0.1에만 바인딩하며 Router의 8000 포트와 별개입니다. 토큰 파일은 GitHub에 업로드하지 않습니다.

두 프로세스는 동일한 내부 desired/state 경로를 사용해야 합니다. 위 명령은 포그라운드 실행 예시이며 로그아웃이나 재부팅 이후의 상시 실행을 보장하지 않습니다.

### 2.5 관리 파일

| 파일 | 역할 |
|---|---|
| 사용자 배포 YAML | lsfctl apply 입력 파일 (이름 자유) |
| 내부 desired.yaml | API와 Controller가 공유하는 목표 설정 |
| state.json | Controller의 Job 추적 및 재시도 상태 |
| registry/JOB_ID.json | 엔진 접속 정보 |
| /config/backends.json | Pod별 Router 동적 설정 |

내부 관리 파일을 직접 수정하거나 초기화하면 Job 추적이 유실될 수 있습니다.

## 3. 환경 설정

LSF 제출 서버에 접속한 후 환경 설정 스크립트를 로딩합니다.

```csh
source lsfctl.env
```

정상적으로 설정되었는지 확인합니다.

```csh
lsfctl get deployments
```

※ 환경 설정에는 lsfctl 실행 경로, API Endpoint 및 인증 토큰이 포함되어야 합니다.

## 4. Profile 준비

모델 배포에 필요한 Profile은 다음과 같습니다.

| 구분 | 설명 | 예시 |
|---|---|---|
| Model Profile | 모델 및 vLLM 실행 옵션 | qwen.yaml |
| LSF Profile | Queue, Slot, Hostgroup 설정 | gpu.csh |
| ENV Profile | 컨테이너 환경변수 설정 | gpu.env |

사용 가능한 Profile 목록은 다음 명령어로 확인합니다. 프로젝트 루트에서 실행합니다.

```csh
csh wrapper/run_vllm.csh
```

LSF Profile과 ENV Profile은 필요에 따라 지정합니다.

### 복수 모델 ID 설정

하나의 vLLM 엔진에 여러 served-model-name을 지정할 수 있습니다.

```yaml
served-model-name:
  - flash
  - qwen4
```

Discovery Manager는 /v1/models에서 반환된 각 ID를 동일 엔진 URL과 매핑합니다. 중복 ID는 제거하며, 빈 ID 또는 쉼표가 포함된 ID가 있으면 해당 엔진을 등록하지 않습니다. 여러 이름은 동일 모델 엔진의 별칭이며 별도 GPU Job을 생성하지 않습니다. 현재 Discovery는 chat 모델 유형으로 등록합니다.

## 5. 모델 배포

### 5.1 배포 YAML 작성

`deploy.yaml` 파일을 생성합니다.

```yaml
services:
  - name: lsf-qwen
    profile: qwen.yaml
    image: vllm-0.33.0.sif
    mode: gpu
    gpu_count: 4
    replicas: 1
    enabled: true
    lsf_profile: gpu.csh
    env_profile: gpu.env
    retry_seconds: 30
```

| 항목 | 설명 |
|---|---|
| name | 배포 식별 이름 (중복 불가) |
| profile | Model Profile 파일명 |
| image | SIF 이미지 파일명 (생략 시 기존 모드별 기본 이미지) |
| mode | 실행 모드 (gpu 또는 cpu) |
| gpu_count | 엔진 1개당 할당할 GPU 수 |
| replicas | 배포할 엔진 수 |
| enabled | 자동 관리 활성화 여부 |
| lsf_profile | LSF Profile 파일명 |
| env_profile | ENV Profile 파일명 |
| retry_seconds | 재제출 최소 간격(초) |

Profile 파일명은 확장자를 포함하여 작성합니다. 이미지도 `settings.csh`의 `image_dir` 아래 SIF 파일명으로 지정합니다. 기존 배포의 image 변경은 delete 완료 후 동일 이름으로 재배포합니다.

### 5.2 배포 실행

```csh
lsfctl apply -f deploy.yaml
```

Controller가 배포 설정을 확인하고 LSF Job을 자동으로 제출합니다. 입력 YAML 이름은 자유롭게 지정할 수 있으며, API Server와 Controller는 별도의 공통 내부 관리 파일(--desired)을 사용합니다.

## 6. 배포 상태 확인

```csh
lsfctl get deployments
```

| 출력 항목 | 설명 |
|---|---|
| NAME | 배포 이름 |
| DESIRED | 목표 엔진 수 |
| TRACKED | 관리 중인 Job 수 |
| ENABLED | 자동 관리 활성화 여부 |
| UNCERTAIN | Job 제출 확인 불확실 여부 |
| JOB_IDS | LSF Job ID |
| DELETING | 삭제 진행 여부 |

LSF Job 상태 및 로그를 확인합니다.

```csh
# Job 상태 조회
bjobs

# 상세 상태 조회
bjobs -l JOB_ID

# PEND 사유 조회
bjobs -p JOB_ID

# 실행 로그 조회
bpeek -f JOB_ID
```

엔진이 정상적으로 기동되면 Discovery Manager를 통해 Router에 자동 등록됩니다.

※ RUN 상태만으로 모델 준비 완료를 의미하지 않습니다. 엔진 로그 및 실제 추론 응답을 확인해야 합니다.

## 7. 배포 관리

### Replica 증가 (Scale-out)

```csh
lsfctl scale lsf-qwen --replicas 2
```

### Replica 감소 (Scale-in)

```csh
lsfctl scale lsf-qwen --replicas 1
```

### 일시 종료 (설정 유지)

```csh
lsfctl scale lsf-qwen --replicas 0
```

### 배포 완전 삭제

```csh
lsfctl delete lsf-qwen
```

목표 Replica가 0으로 변경되며 관리 중인 Job이 종료됩니다.

여러 배포를 동시에 종료할 수 있습니다.

```csh
lsfctl delete lsf-qwen lsf-muse
```

지정한 이름이 모두 존재해야 요청이 반영됩니다.

Controller가 Job 종료를 확인하면 내부 desired 및 state 기록을 삭제합니다. 삭제 진행 중에는 DELETING=True로 표시되며 apply/scale은 거부됩니다. UNCERTAIN 상태 또는 Job 상태 확인 실패 시 삭제가 보류됩니다. 기존 로그는 유지됩니다.

### 재배포

`lsfctl get deployments`에서 삭제 대상이 사라진 후 동일 이름으로 변경된 설정을 적용할 수 있습니다.

```csh
lsfctl apply -f deploy.yaml
```

## 8. 주요 명령어 요약

| 작업 | 명령어 |
|---|---|
| 모델 배포 | `lsfctl apply -f deploy.yaml` |
| 배포 조회 | `lsfctl get deployments` |
| Replica 변경 | `lsfctl scale NAME --replicas N` |
| 일시 종료 | `lsfctl scale NAME --replicas 0` |
| 배포 완전 삭제 | `lsfctl delete NAME [NAME ...]` |
| Job 조회 | `bjobs` |
| PEND 사유 조회 | `bjobs -p JOB_ID` |
| 로그 조회 | `bpeek -f JOB_ID` |

## 9. 주의사항

- Controller가 관리하는 Job을 bkill로 직접 종료하면 자동으로 재배포될 수 있으므로 lsfctl delete를 사용합니다.
- GPU 수는 Model Profile의 병렬 처리 설정에 맞게 지정합니다.
- Profile 내용을 수정해도 기존 실행 중인 엔진에는 자동 반영되지 않습니다.
- 배포 설정 참조를 변경하는 경우 기존 배포를 삭제하고 목록에서 사라진 후 동일 이름으로 등록합니다.
- 신규 모델을 사용자에게 제공하려면 필요한 경우 LiteLLM 모델 등록을 별도로 진행합니다.

## 10. Discovery 확인 및 업데이트

```bash
kubectl logs -n hpc deploy/lsf-vllm-router -c manager --tail=50
kubectl logs -n hpc deploy/lsf-vllm-router -c router --tail=50
kubectl exec -n hpc deploy/lsf-vllm-router -c manager -- cat /config/backends.json
```

복수 ID 등록 예시:

```json
{
  "static_backends": "http://IP:PORT,http://IP:PORT",
  "static_models": "flash,qwen4",
  "static_model_types": "chat,chat"
}
```

watch.py 변경 시 최신 파일을 반입한 후 대상 Namespace의 ConfigMap을 갱신하고 Deployment를 재시작합니다.

```bash
kubectl create configmap lsf-manager-code \
  --from-file=watch.py=manager/watch.py \
  -n hpc --dry-run=client -o yaml | kubectl apply -f -
kubectl rollout restart deployment/lsf-vllm-router -n hpc
kubectl rollout status deployment/lsf-vllm-router -n hpc
```

test에도 반영하려면 Namespace를 test로 변경하여 별도로 수행합니다. watch.py만 변경한 경우 API Server, Controller 및 LSF 엔진 재시작은 필요하지 않습니다. Router와 Manager가 동일 Pod에 있으므로 재시작 중 해당 Router의 서비스가 일시 중단될 수 있습니다.

API Server 또는 Controller 코드를 변경하는 경우 해당 로컬 프로세스를 재시작하고 기존 관리 파일은 유지합니다.

## 11. 주요 장애 대응

| 증상 | 확인 및 조치 |
|---|---|
| lsfctl 허가 거부 | chmod +x lsfctl, rehash, which lsfctl 확인 |
| API 연결 실패 | API 프로세스, Endpoint 포트, 동일 토큰 확인 |
| existing controller state is incompatible | 기존 배포의 삭제 완료 여부, desired/state 경로 및 Controller 로그 확인 |
| expected one chat model ID without commas | 이전 watch.py 사용 여부 확인 및 ConfigMap 갱신 |
| Expected non-empty chat model IDs without commas | 엔진 /v1/models 응답에서 빈 ID 또는 쉼표 포함 ID 확인 |
| Host or hostgroup is not used by the queue | LSF Profile의 Queue와 Hostgroup 조합 확인 |
| UNCERTAIN=True | 실제 Job 제출 여부 및 Controller 로그 확인. 중복 제출 방지를 위해 자동 제출이 보류됨 |
| RUN인데 Router 미등록 | Registry, LSF 실행 호스트, CIDR, /health, /v1/models, Manager 로그 확인 |

상태 충돌이나 UNCERTAIN 발생 시 전체 state.json을 임의로 삭제하지 않습니다. 실제 Job과 상태 기록을 대조하여 원인을 확인합니다.

현재 가이드는 저장소 코드 기준이며 현장 이미지, 경로, 네트워크 및 권한 설정에 맞춰 적용해야 합니다.
