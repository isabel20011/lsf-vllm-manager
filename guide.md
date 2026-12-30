# LSF 기반 vLLM 모델 배포 가이드

## 1. 개요

LSF 기반 GPU 환경에서 vLLM 모델을 배포하고 관리하기 위한 가이드입니다.

`lsfctl` 명령어를 통해 모델 배포, 상태 조회, Replica 조정 및 배포 종료가 가능합니다.

## 2. 환경 설정

LSF 제출 서버에 접속한 후 환경 설정 스크립트를 로딩합니다.

```csh
source lsfctl.env
```

정상적으로 설정되었는지 확인합니다.

```csh
lsfctl get deployments
```

※ 환경 설정에는 lsfctl 실행 경로, API Endpoint 및 인증 토큰이 포함되어야 합니다.

## 3. Profile 준비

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

## 4. 모델 배포

### 4.1 배포 YAML 작성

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

### 4.2 배포 실행

```csh
lsfctl apply -f deploy.yaml
```

Controller가 배포 설정을 확인하고 LSF Job을 자동으로 제출합니다. 입력 YAML 이름은 자유롭게 지정할 수 있으며, API Server와 Controller는 별도의 공통 내부 관리 파일(--desired)을 사용합니다.

## 5. 배포 상태 확인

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

## 6. 배포 관리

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

## 7. 주요 명령어 요약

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

## 8. 주의사항

- Controller가 관리하는 Job을 bkill로 직접 종료하면 자동으로 재배포될 수 있으므로 lsfctl delete를 사용합니다.
- GPU 수는 Model Profile의 병렬 처리 설정에 맞게 지정합니다.
- Profile 내용을 수정해도 기존 실행 중인 엔진에는 자동 반영되지 않습니다.
- 배포 설정 참조를 변경하는 경우 기존 배포를 삭제하고 목록에서 사라진 후 동일 이름으로 등록합니다.
- 신규 모델을 사용자에게 제공하려면 필요한 경우 LiteLLM 모델 등록을 별도로 진행합니다.
