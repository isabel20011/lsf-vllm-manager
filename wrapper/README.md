# LSF 기반 vLLM 서비스 운영 환경 — Wrapper PoC

## 1. 목적 및 현재 상태

기존 K3s GPU 추론 서비스 중 일부를 LSF로 전환하면서 기존 Singularity 이미지, 모델 Profile, NFS 및 LiteLLM을 재사용한다. K3s와 LSF를 병행 운영하고 기존 사용자 접근 URL을 유지하는 것이 목표다.

**1차 인프라 PoC 완료 (2026-12-09, 사용자 제공 HPC 테스트 결과 기준).** 기존 GPU용 vLLM v0.33.0 SIF에서 GPU 요청 및 --nv 없이 Python Mock HTTP 서버를 실행하여 Job 제출, 실행, 탐색, 통신, 종료를 검증했다. 실제 CPU/GPU vLLM 추론 및 자동 복구는 미검증/미구현이다. 기존 운영 스크립트는 수정하지 않는다.

## 변경 사항 (2026-12-10)

기존 Profile 경로 재사용 및 settings.csh 자동 로딩을 구현했다. 기존 HPC 설정 파일에 profile_dir을 한 번 추가하고 shared_root가 신규 코드 위치를 가리키는지 확인한다. 이전 PoC 결과는 변경 전 코드 기준이며 변경 후 HPC 재검증은 필요하다. 이전 poc/ 코드는 제거한다.

### 최신 설정 및 실행 방법 (기존 설명보다 우선)

기존 settings.csh에 model_dir, image_dir, cpu_image, gpu_image, mock_image를 추가한다. 기존 image 단일 변수는 더 이상 사용하지 않는다. 실제 사내 경로는 로컬에만 기록한다. 세 디렉터리는 고정 절대 경로이며 이미지 파일명만 버전 변경 시 수정한다. CPU/GPU 모델 디렉터리는 동일 경로로 읽기 전용 bind한다. 모델 YAML의 model 경로 및 심볼릭 링크 대상도 해당 bind 내부에서 접근 가능해야 한다.

```sh
csh wrapper/run_vllm.sh
csh wrapper/run_vllm.sh cpu qwen2.5-0.5b-cpu
csh wrapper/run_vllm.sh gpu gemma4-31b 1
```

인자 없이 실행하면 profile_dir 바로 아래의 .yaml 파일명을 정렬하여 확장자를 제거한 이름을 출력한다. 하위 디렉터리는 재귀 탐색하지 않는다. 출력 이름을 그대로 PROFILE 인자에 복사한다. 목록 조회는 LSF 환경 로딩이나 Job 제출을 하지 않는다. CPU/GPU 호환 여부는 목록에서 판별하지 않는다. GPU 개수 1은 예시다.

이전 run_vllm.sh에 정규식 작은따옴표가 끊기고 코드가 중복된 결함을 확인하여 전체 파일을 다시 작성했다. HPC 실행 검증은 아직 필요하다. 설정 템플릿, 제출 스크립트, 실행 스크립트를 함께 교체해야 한다.


### 배포 후 통합 검증: verify_vllm.py

LSF CLI가 설정된 제출 서버에서 Python 3 표준 라이브러리만으로 실행한다. bjobs가 현재 셸에서 인식되지 않으면 먼저 기존 cshrc.lsf를 source한다.

```sh
python3 wrapper/verify_vllm.py JOBID
python3 wrapper/verify_vllm.py JOBID --wait 300 --timeout 180
python3 wrapper/verify_vllm.py JOBID --namespace NAMESPACE --pod LITELLM_POD
python3 wrapper/verify_vllm.py JOBID --litellm-url http://LITELLM_HOST:PORT --litellm-model lsf-qwen2.5-0.5b-cpu
```

프로젝트 경로는 스크립트 위치에서 자동 결정하며 다른 registry 경로는 --root로 지정한다. 기본 readiness 대기 120초, 추론 소켓 타임아웃 120초. discovery.py를 재사용하여 RUN, host, registry, health, model ID를 검증한 뒤 실제 non-streaming 및 streaming 추론을 검증한다. Mock은 추론을 건너뛴다. LiteLLM 검증은 이미 등록된 모델만 대상으로 하며 등록/삭제/재시작/bkill은 수행하지 않는다. Pod 옵션은 kubectl 접근 권한 및 Pod 내부 python3가 필요하다. 인증키는 필요 시 환경변수 LITELLM_API_KEY 또는 VLLM_API_KEY로 전달한다. Discovery도 VLLM_API_KEY를 사용한다. Profile 이름과 served-model-name은 달라도 된다. 성공 exit 0, 실패 exit 1, 인자 오류 exit 2. 텍스트 chat 모델용 smoke test이며 embedding/reranker 및 성능 검증은 별도다. 실제 HPC 실행은 미검증이다.


### Profile / 실제 모델 ID 분리 (최신 동작)

신규 registry는 profile과 model_name(null, 준비 전)을 분리한다. discover.py는 기존 registry의 model_name을 profile로 해석하는 하위 호환성을 유지하며, RUN/host/health 확인 후 /v1/models에서 실제 ID를 읽어 반환한다. 원본 registry 파일은 수정하지 않는다. model_ids는 전체 광고 ID 목록이다. 단일 ID는 자동 선택하고 복수 ID는 --model-id로 명시한다. Profile YAML을 수정하거나 기존 Job을 재시작할 필요가 없다. 단일 ID 자동 선택은 YAML의 기대 모델과 독립적으로 일치 여부를 검증하지는 않는다.

```sh
python3 wrapper/discover.py "$PWD" JOBID
python3 wrapper/verify_vllm.py JOBID
python3 wrapper/verify_vllm.py JOBID --model-id ACTUAL_MODEL_ID
bjobs -l JOBID
bacct -l JOBID
```

verify_vllm.py는 실제 model_name으로 추론하며 재시도 시 오류 내용을 출력한다. CPU 사용량은 bjobs -l의 CPU time/MEM 및 실행 호스트 pidstat/top으로 확인한다. HPC 실행 검증은 아직 필요하다.

## 2. 아키텍처

현재:
```text
Submission Host: run_vllm.sh
  -> bsub -> LSF Scheduler (normal queue)
  -> Execution Host: lsf_vllm_serve.sh
       -> NFS registry/JOBID.json
       -> Singularity exec -> lsf_serve_model.sh -> mock_api.py
Submission Host: discover.py -> registry + bjobs + HTTP
K3s LiteLLM Pod -> HTTP /health -> LSF Execution Host (검증 완료)
```

목표:
```text
사용자 -> GW -> vLLM Proxy -> 기존 LiteLLM 1.82.1
                              |-> 기존 K3s vLLM
                              |-> LSF vLLM (Host IP:Port)
K3s Kopf Controller (향후) -> LSF Job 관리 / NFS Registry
                          -> Health / Replica / Self-healing / Route 관리
```
Controller는 제어 경로이며 추론 요청 경로가 아니다.

## 3. 파일 구성

```text
lsf-vllm-manager/
├── README.md
├── docs/
├── wrapper/
│   ├── README.md
│   ├── settings.example.csh
│   ├── settings.csh             # 로컬 생성, Git 제외
│   ├── run_vllm.sh
│   ├── lsf_vllm_serve.sh
│   ├── lsf_serve_model.sh
│   ├── mock_api.py
│   ├── discover.py
│   └── .gitignore
├── logs/                        # 실행 시 생성
│   ├── JOBID.out
│   └── JOBID.err
└── registry/                    # 실행 시 생성
    └── JOBID.json
```

| 파일 | 실행 위치 | 역할 |
|---|---|---|
| settings.csh | 제출 서버 | 사내 경로 및 실행 설정 |
| run_vllm.sh | 제출 서버 | csh 환경 로딩, bsub |
| lsf_vllm_serve.sh | 실행 서버 | IP/Port 결정, Registry 생성, Singularity 실행 |
| lsf_serve_model.sh | 컨테이너 | Mock 또는 vLLM 실행 |
| mock_api.py | 컨테이너 | Python HTTP 테스트 API |
| discover.py | LSF CLI 사용 가능한 서버 | Job, Host, HTTP, 모델명 검증 |
| settings.example.csh | 설정 템플릿 | 로컬 복사 후 수정 |
| .gitignore | Git | settings.csh, __pycache__ 제외 |

## 4. 파일별 코드 및 동작

### 4.1 settings.csh — 사용자 수정 대상

```sh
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
```

- singularity_env: 기존 VS Code Wrapper에서 사용하는 csh용 Singularity 환경 파일.
- lsf_env: 대상 LSF 클러스터의 cshrc.lsf.
- shared_root: 제출/실행 서버에서 동일 절대 경로로 접근 가능한 NFS 프로젝트 경로.
- profile_dir: 기존 운영 Profile 디렉터리의 절대 경로. 복사 없이 읽기 전용 bind로 재사용.
- image: 기존 vLLM v0.33.0 SIF 절대 경로.
- queue: normal. slots: 4 (물리 코어 독점 보장은 아님).

주의: Bash의 export 문법으로 작성된 singularity.env를 csh에서 source하면 export: command not found가 발생한다. csh용 env.csh를 사용한다. 실제 사내 경로는 공개 저장소에 기록하지 않는다.

### 4.2 [run_vllm.sh](run_vllm.sh) — 제출 Wrapper

```csh
set script_path = "`readlink -f "$0"`"
set settings_file = "$script_path:h/settings.csh"
source "$settings_file"
source "$singularity_env"
source "$lsf_env"
set mode = "$argv[1]"
set profile = "$argv[2]"
set gpu_args = ()
```

mock/cpu 모드는 GPU를 요청하지 않는다. gpu 모드는 세 번째 인자로 GPU 수를 받아 -gpu "num=N:mode=exclusive_process"를 추가한다. GPU 미요청만으로 CPU 전용 호스트 배치를 보장하지는 않는다.

```csh
mkdir -p "$shared_root/logs" "$shared_root/registry"
bsub -q "$queue" -n "$slots" -R "span[hosts=1]" -W 00:30 -J "vllm_$profile" -o "$shared_root/logs/%J.out" -e "$shared_root/logs/%J.err" $gpu_args:q bash "$shared_root/wrapper/lsf_vllm_serve.sh" "$shared_root" "$image" "$mode" "$profile" "$profile_dir" "$model_dir"
exit $status
```

| 옵션 | 의미 |
|---|---|
| -q | Queue |
| -n | Slot 수 |
| -R "span[hosts=1]" | 단일 호스트 할당 |
| -W 00:30 | PoC 실행 시간 제한 30분 |
| -J | Job 이름 |
| -o / -e | stdout / stderr 파일 |
| %J | Job ID 치환 |
| -gpu | GPU 모드에서만 요청 |

기존 VS Code Wrapper의 -Is Interactive Job과 달리 Batch Job으로 제출한다. 별도 Application Profile은 사용하지 않는다.

### 4.2.1 run_vllm.sh 상세 사용 가이드

#### 최초 설정 (한 번만)

프로젝트 최상위 디렉터리에서 settings.csh가 없을 때만 예제 파일을 복사한다. 기존 설정을 덮어쓰지 않는다.

```sh
cp wrapper/settings.example.csh wrapper/settings.csh
vi wrapper/settings.csh
```

singularity_env와 lsf_env는 csh 문법의 환경 파일, shared_root는 실행 호스트에서도 접근 가능한 프로젝트 절대 경로, profile_dir은 기존 운영 YAML 디렉터리, image는 실행 모드에 맞는 SIF 절대 경로다. queue와 slots는 LSF 정책에 맞춘다. settings.csh는 실행할 때 자동으로 source하므로 별도 source/setenv가 필요 없다. 단, 자식 csh의 환경 설정은 호출한 터미널에 남지 않는다. bjobs 등이 현재 터미널에서 인식되지 않으면 해당 터미널에서 cshrc.lsf를 source한다.

#### 명령어 형식 및 도움말

```sh
csh wrapper/run_vllm.sh --help
csh wrapper/run_vllm.sh mock PROFILE
csh wrapper/run_vllm.sh cpu PROFILE
csh wrapper/run_vllm.sh gpu PROFILE GPU_COUNT
```

| 인자 | 설명 |
|---|---|
| MODE | mock, cpu, gpu 중 하나 |
| PROFILE | YAML 파일명에서 .yaml을 제외한 이름. mock에서는 임의 테스트 이름 |
| GPU_COUNT | gpu 모드에서 필수인 양의 정수. CPU/Mock에서는 입력하지 않음 |

#### Mock 모드: 인프라 검증

```sh
csh wrapper/run_vllm.sh mock lsf-infra-poc
```

기존 GPU용 SIF의 Python으로 HTTP 서버를 실행한다. GPU 요청, --nv, YAML 및 모델 가중치가 필요 없다. /health와 /v1/models만 검증하며 실제 추론은 지원하지 않는다. 운영 LiteLLM 모델로 등록하지 않는다.

#### GPU 모드: 실제 모델 실행

예를 들어 기존 profile_dir에 gemma4-31b.yaml이 존재하는 경우:

```sh
csh wrapper/run_vllm.sh gpu gemma4-31b 1
```

1은 명령 형식 예시이며 Gemma4 31B가 GPU 한 장에서 실행 가능하다는 보장이 아니다. 실제 GPU 수는 YAML의 TP/PP/DP 설정, 모델 정밀도, KV Cache, GPU 메모리 및 LSF 정책에 맞춘다. Wrapper는 GPU 수를 YAML에서 자동 계산하거나 YAML의 병렬화 설정을 수정하지 않는다. 단일 호스트만 지원한다.

제출 전에 기존 Profile을 확인한다 (실제 경로로 교체):

```sh
ls -l /path/to/existing/vllm/profiles/gemma4-31b.yaml
grep -E '^(model|served-model-name|tensor-parallel-size|pipeline-parallel-size|data-parallel-size|dtype|max-model-len|gpu-memory-utilization|quantization):' /path/to/existing/vllm/profiles/gemma4-31b.yaml
bhosts -gpu
bqueues -l normal
```

settings.csh의 gpu_image는 GPU용 SIF 파일명을 지정한다. LSF는 -gpu "num=N:mode=exclusive_process"로 자원을 요청하고 실행 스크립트는 --nv를 사용한다. 실제 GPU 할당/격리 및 드라이버 호환성은 별도 검증한다. 기존 모델 가중치와 cache 경로가 컨테이너 내부에서 보이는지도 확인해야 한다.

#### CPU 모드: CPU 전용 이미지가 있는 경우에만

```sh
csh wrapper/run_vllm.sh cpu SMALL_CPU_PROFILE
```

settings.csh의 cpu_image에 CPU용 SIF 파일명을 지정하고 CPU 호환 YAML을 준비한다. image_dir 아래 cpu_image/gpu_image/mock_image를 모드별로 자동 선택한다. GPU SIF에서 --nv만 제거해도 CPU용 vLLM으로 바뀌지 않는다. 사용자 테스트에서 No CUDA runtime is found 및 vllm._C import 오류가 보고되었다. 전체 traceback은 미확인이다. 31B 대신 소형 모델을 권장하며 CPU 메모리 요청은 아직 구현하지 않았다. GPU/Mock 테스트로 돌아갈 때 image 설정을 확인한다.

#### 인자 오류 및 csh 문법 수정

```csh
set gpu_count = "$argv[3]"
set gpu_args = ( -gpu "num=${gpu_count}:mode=exclusive_process" )
```

기존 $argv[3]:mode는 csh가 :m을 변수 modifier로 해석해 Bad : modifier in $ 'm' 오류가 발생할 수 있었다. 중괄호로 변수 경계를 지정했다. GPU 수 누락, 양의 정수가 아닌 값, 잘못된 모드, CPU/Mock의 추가 인자는 오류 메시지와 종료 코드 2로 처리한다. --help/-h는 설정 파일 없이도 실행 가능하다.

#### 제출 결과 확인 및 디버깅

정상 제출 예: Job <10501> is submitted to queue <normal>. Job ID는 실제 출력값으로 바꾼다. 제출 성공은 모델 준비 완료가 아니다.

```sh
bjobs -a
bjobs -l 10501
bjobs -p 10501
bpeek 10501
tail -n 50 logs/10501.err
cat registry/10501.json
python3 wrapper/discover.py "$PWD" 10501
```

PEND는 자원/정책 대기, RUN은 Job 실행 중, EXIT는 비정상 종료 또는 강제 종료, DONE은 정상 종료다. 상시 서비스는 RUN 및 HTTP health 성공이 필요하다. Registry는 서비스 준비 전에 생성될 수 있다. 실제 HOST와 PORT로 /health 및 /v1/models를 호출하고 실제 모델은 추론 요청까지 검증한다. Discovery는 PROFILE과 API 모델 ID 일치를 요구한다.

Job ID가 아예 발급되지 않으면 다음 명령으로 스크립트 흐름을 확인한다. 이 명령도 실제 Job을 제출하므로 기존 Job이 없는지 먼저 확인한다.

```sh
csh -x wrapper/run_vllm.sh gpu gemma4-31b 1
```

| 증상 | 확인 및 조치 |
|---|---|
| Missing settings | wrapper/settings.csh 생성 및 읽기 권한 확인 |
| export: command not found | Bash 환경 파일 대신 csh용 env.csh 사용 |
| GPU count is required | 세 번째 인자 GPU_COUNT 추가 |
| Bad : modifier in $ 'm' | 최신 run_vllm.sh인지 확인 |
| bsub 거부 또는 PEND | GPU 자원, Queue, 사용자 권한, LSF 정책 확인 |
| Profile not readable | 실행 호스트의 profile_dir, 파일명, NFS 권한 확인 |
| No CUDA runtime / vllm._C | 모드에 맞는 SIF, 드라이버 및 전체 traceback 확인 |
| Model mismatch | YAML served-model-name 및 /v1/models 확인 |
| RUN인데 HTTP 실패 | 모델 초기화 로그, IP/Port, 네트워크 확인 |

종료는 bkill 10501로 수행하고 bjobs -a, HTTP 연결 실패, 프로세스 종료를 확인한다. Registry 자동 삭제는 아직 없다. 현재 -W 00:30으로 30분 실행 제한이 적용된다.

이번 GPU 문법 수정은 GitHub에 반영했으나 실제 HPC 재실행 검증 전이다.

### 4.3 [lsf_vllm_serve.sh](lsf_vllm_serve.sh) — 실행 호스트 초기화

```bash
set -euo pipefail
root=$1 image=$2 mode=$3 profile=$4 profile_dir=$5 model_dir=$6
model_conf="$profile_dir/$profile.yaml"
[[ "$profile" =~ ^[A-Za-z0-9_.-]+$ ]] || exit 2
[[ "${LSB_JOBID:-}" =~ ^[0-9]+$ ]] || { echo "LSF job required"; exit 2; }
test -r "$image"
host=$(hostname -i | awk '{print $1}')
port=${VLLM_PORT:-$((9610 + LSB_JOBID % 10000))}
if ss -ltnH "sport = :$port" | grep -q .; then
  echo "Port already in use: $port"; exit 1
fi
```

LSB_JOBID는 LSF가 제공한다. hostname -i의 첫 번째 값을 사용한다. 기본 Port는 9610 + Job ID % 10000이며 VLLM_PORT로 재정의 가능하다. 예시 Job ID 10501이면 10111이다. 충돌 시 종료하며 재탐색/원자적 예약은 아직 없다.

GPU 모드에서만 --nv를 추가한다. CPU/GPU 모드에서는 args+=(-B "$profile_dir:$profile_dir:ro" -B "$model_dir:$model_dir:ro")로 기존 Profile 디렉터리를 읽기 전용 bind한다. Mock은 Profile 파일 및 bind가 필요하지 않다. mock 이외에는 기존 profile_dir/PROFILE.yaml 존재 및 읽기 권한를 확인하고 Ray 설정을 단순 문자열 검사로 제한한다.

```bash
record="$root/registry/$LSB_JOBID.json"
printf '{"job_id":"%s","host":"%s","port":%s,"model_name":"%s","mode":"%s"}\n' "$LSB_JOBID" "$host" "$port" "$profile" "$mode" > "$record.tmp"
mv "$record.tmp" "$record"
```

Registry는 Singularity 실행 전에 작성되는 후보 정보다. 임시 파일 작성 후 rename하여 불완전한 JSON 조회를 방지한다. 실제 준비 완료 여부는 별도 검증해야 한다.

```bash
export SINGULARITYENV_HF_HUB_OFFLINE=1
export SINGULARITYENV_TRANSFORMERS_OFFLINE=1
exec singularity exec "${args[@]}" -B "$root:$root" -B /tmp:/tmp -B /run:/run "$image" bash "$root/wrapper/lsf_serve_model.sh" "$root" "$mode" "$profile" "$host" "$port" "$model_conf"
```

NFS 프로젝트 경로 및 /tmp, /run을 bind하고 오프라인 환경변수를 전달한다. 모델 디렉터리 bind는 추가했다. 별도 cache 경로 및 stable-version 이미지 선택은 아직 반영하지 않았다.

### 4.4 [lsf_serve_model.sh](lsf_serve_model.sh) — 컨테이너 내부 실행

```bash
root=$1 mode=$2 profile=$3 host=$4 port=$5 model_conf=$6
if [[ "$mode" == mock ]]; then
  exec python3 "$root/wrapper/mock_api.py" "$host" "$port" "$profile"
fi
exec vllm serve --config "$model_conf" --port "$port" --host "$host"
```

기존 운영 스크립트의 background 실행(&) 및 exit 0과 달리 exec로 서비스 프로세스를 foreground 실행하여 Job 수명과 서비스 수명을 연계한다. Mock에서 bkill에 따른 프로세스 종료를 검증했다. 실제 vLLM에서는 추가 검증이 필요하다.

### 4.5 [mock_api.py](mock_api.py) — 테스트 API

Python 표준 라이브러리 http.server 사용. 별도 패키지 설치 불필요.

| API | 결과 |
|---|---|
| GET /health | HTTP 200, 빈 본문 |
| GET /v1/models | 모델명 및 mock:true JSON |
| POST 요청 | HTTP 501, 추론 미지원 |
| 기타 GET | HTTP 404 |

```python
HTTPServer((host,int(port)),Handler).serve_forever()
```

시작 로그는 없으며 HTTP 요청 로그는 기본 stderr에 기록된다. 운영 모델로 등록하지 않는다.

### 4.6 [discover.py](discover.py) — 수동 Discovery 및 Health Check

```sh
python3 wrapper/discover.py "$PWD" JOBID
```

첫 번째 인자는 프로젝트 절대 경로, 두 번째는 LSF Job ID (Linux PID나 Port가 아님).

1. registry/JOBID.json 읽기 및 Job ID 일치 확인.
2. bjobs -noheader -o "stat exec_host" JOBID 실행.
3. RUN 상태 및 단일 실행 Host 확인.
4. Hostname DNS 조회 결과와 Registry IP 비교.
5. GET /health (timeout 5초) HTTP 200 확인.
6. GET /v1/models에서 모델명 일치 확인.
7. endpoint를 추가한 JSON 출력. mock이면 stderr에 경고 출력.

```python
fields = subprocess.check_output(["bjobs","-noheader","-o","stat exec_host",job],universal_newlines=True).split()
if len(fields)!=2 or fields[0]!="RUN":
    raise SystemExit("Job not RUN or ambiguous host")
```

Job 종료 후 Registry가 남아 있어도 정상 Endpoint로 반환하지 않는다. 현재는 단일 Job을 수동 조회하며 자동 감시/정리 기능은 없다.

## 5. 설치 및 실행 절차

### STEP 1. 소스코드 반입

[main.tar.gz 다운로드](https://github.com/isabel20011/lsf-vllm-manager/archive/refs/heads/main.tar.gz)

승인된 FTP 반입 절차로 NFS 공유 경로에 복사한다.

```sh
tar -xzvf lsf-vllm-manager-main.tar.gz
cd lsf-vllm-manager-main
cp wrapper/settings.example.csh wrapper/settings.csh
vi wrapper/settings.csh
```

SIF 및 모델 가중치는 소스 압축 파일에 포함되지 않는다. 4.1에 따라 설정한다.

### STEP 2. 환경 설정 및 Job 제출

csh 기준:
```csh
csh -x wrapper/run_vllm.sh mock lsf-infra-poc
```

run_vllm.sh가 자신의 위치를 readlink -f로 확인하여 같은 디렉터리의 settings.csh를 자동 source한다. 별도 setenv/export/source 불필요. -x는 디버그 옵션으로 생략 가능하다.

예상: Job <10501> is submitted to queue <normal>.

이하 10501, HOST, PORT, EXEC_HOST, PID, namespace, litellm-pod는 예시/자리표시자이며 실제 값으로 대체한다. 명령어는 프로젝트 최상위 경로 기준이다.

### STEP 3. Job 및 로그 조회

```sh
bjobs
bjobs -l 10501
bpeek 10501
ls -al logs/
tail -f logs/10501.out logs/10501.err
```

PEND이면 bjobs -p 10501, 종료 이력은 bjobs -a 10501 및 bhist -l 10501로 확인한다. 실행 중 로그 파일이 비어 있을 수 있다. bpeek로 확인하며 LSF 출력 저장 정책에 따라 종료 후 파일에 기록될 수 있다. 실제 테스트에서는 두 로그 파일이 생성되었으나 내용은 비어 있었다. 로그 전달 방식은 추가 확인 필요.

### STEP 4. Registry 및 HTTP 확인

```sh
cat registry/10501.json
curl -i --max-time 5 http://HOST:PORT/health
curl -s --max-time 5 http://HOST:PORT/v1/models
```

Registry 예시 (실제 사내 IP 아님):
```json
{"job_id":"10501","host":"192.0.2.21","port":10111,"model_name":"lsf-infra-poc","mode":"mock"}
```

정상 결과: HTTP/1.0 200 OK 및 다음 JSON.
```json
{"object":"list","data":[{"id":"lsf-infra-poc","object":"model","mock":true}]}
```

### STEP 5. 실행 서버 프로세스 확인

```sh
ssh EXEC_HOST
ps -ef | grep -i singularity
ps -ef | grep '[m]ock_api.py'
ss -ltnp | grep PORT
pstree -aps PID
```

Singularity runtime parent, Python 프로세스 및 LISTEN 확인. pstree -aps는 상위 프로세스 관계 확인용이다. PID는 실제 Python PID로 변경한다.

### STEP 6. Discovery 확인

LSF CLI 사용 가능한 서버의 프로젝트 최상위 경로에서:
```sh
python3 wrapper/discover.py "$PWD" 10501
```

정상: Registry 필드 및 endpoint 반환, MOCK ONLY: do not register as production model 출력.

### STEP 7. 기존 K3s LiteLLM Pod에서 접근 확인

```sh
kubectl exec -n NAMESPACE LITELLM_POD -- python3 -c "import urllib.request; print(urllib.request.urlopen('http://HOST:PORT/health', timeout=5).status)"
```

실제 결과: 200. Pod에서 직접 HTTP 호출한 것이므로 LiteLLM 모델 등록/라우팅 성공을 의미하지 않는다.

### STEP 8. Job 종료 및 서비스 정리 검증

```sh
bkill 10501
bjobs -a 10501
```

실행 서버에서 해당 PID 및 Port 확인:
```sh
ps -p PID
ss -ltnp | grep PORT
```

제출 서버에서:
```sh
curl -i --max-time 5 http://HOST:PORT/health
python3 wrapper/discover.py "$PWD" 10501
```

실제 결과: EXIT, Python 프로세스 조회 불가, Connection refused, Job not RUN or ambiguous host. Registry 자동 삭제는 미구현이다. 종료 후 Port 자체의 ss 재확인 결과는 별도로 보고되지 않았다.

## 6. 검증 결과

사용자가 수행한 HPC 테스트 결과 기준이며 독립적인 재실행 결과는 아니다.

| 항목 | 결과 | 판정 |
|---|---|---|
| LSF 환경 설정 | bsub 실행 가능 | PASS |
| Job 제출 | Job ID 발급 | PASS |
| 실행 서버 할당 | Execution Host 확인 | PASS |
| NFS 접근 | 스크립트 및 Registry 접근 | PASS |
| Singularity 실행 | Runtime 확인 | PASS |
| 컨테이너 내부 실행 | Python 프로세스 확인 | PASS |
| Port 바인딩 | LISTEN 확인 | PASS |
| Registry 생성 | JSON 확인 | PASS |
| Health Check | HTTP 200 | PASS |
| 모델 목록 | JSON 반환 | PASS |
| Discovery | endpoint 반환 | PASS |
| K3s-LSF 통신 | LiteLLM Pod HTTP 200 | PASS |
| Job 종료 | EXIT | PASS |
| 프로세스 종료 | 조회 불가 | PASS |
| 종료 후 HTTP | Connection refused | PASS |
| 종료 후 Discovery | Job not RUN | PASS |

총 16개 인프라 항목 PASS. 로그 내용 확인은 별도 보완 사항이다. 실제 vLLM 추론, GPU 할당, 장애 자동 복구, 장기 운영 및 LiteLLM 라우팅은 검증 범위 밖이다.

## 7. Kubernetes 기능 대응 및 개발 수준

| Kubernetes | LSF 대응 | 상태 |
|---|---|---|
| Scheduler / Pod 생성 | LSF / bsub | 검증 |
| Container Runtime | Singularity | 검증 |
| Pod 상태 / 삭제 | bjobs / bkill | 검증 |
| Pod Logs | bpeek / logs | 보완 필요 |
| Endpoint / Discovery | NFS JSON / discover.py | 수동 검증 |
| Readiness | HTTP 검사 | 수동 검증 |
| Liveness | 주기적 Health Check | 미구현 |
| Deployment / ReplicaSet | Kopf Controller | 미구현 |
| Self-healing | LSF 정책 + Controller | 미구현 |
| Routing | 기존 LiteLLM | 네트워크만 검증 |
| Config / Storage | NFS YAML / NFS | 실제 모델 설정 미검증 |
| Monitoring | Prometheus / Grafana | 미연동 |

## 8. CPU/GPU 실제 모델 실행 (미검증)

CPU 모드는 CPU 전용 vLLM SIF와 호환 Profile이 필요하다. 기존 GPU SIF에서 Mock 실행 성공은 CPU vLLM 추론 지원을 의미하지 않는다.

```sh
# settings.csh의 image를 CPU 전용 SIF로 지정
csh wrapper/run_vllm.sh cpu PROFILE
# GPU 전환 이후 GPU용 SIF 및 GPU 정책 확인 후
csh wrapper/run_vllm.sh gpu PROFILE 4
```

기존 profile_dir/PROFILE.yaml의 served-model-name은 Discovery가 기대하는 PROFILE과 일치해야 한다. 모델 경로 bind, cache, GPU 격리 및 CUDA_VISIBLE_DEVICES 전달, 메모리 요청, Ray 다중 노드 지원은 추가 검증/개발 대상이다.

실제 정상 모델의 LiteLLM 설정 예시 (운영 설정 구조 확인 후 적용):
```yaml
model_list:
  - model_name: PROFILE
    litellm_params:
      model: openai/PROFILE
      api_base: http://HOST:PORT/v1
      api_key: EMPTY
```
api_key는 실제 백엔드 인증 정책에 맞춰야 한다. Mock 등록 금지. 동적 등록은 DB 및 관리자 API 설정 확인 후 개발한다.

## 9. 한계 및 다음 단계

- 시작/종료 로그 및 오류 진단 보완.
- 동적 Port 탐색 및 동시 실행 충돌 방지.
- Registry 자동 정리, Job ID 재사용/재실행 시 오래된 정보 처리.
- 주기적 Discovery 및 Health Check, Replica/Desired State, 재기동 정책.
- 30분 RUNLIMIT을 상시 서비스 정책으로 전환하기 위한 관리자 협의.
- Kopf Controller 및 CRD, RBAC, Deployment, 오프라인 이미지 패키징.
- Controller에서 LSF CLI 실행 방식 (직접 Client 또는 승인된 SSH 경로), NFS 접근 검증.
- LSF rerun/requeue 및 GPU 할당 정책 확인.
- LiteLLM 동적 모델 등록/삭제 및 실제 라우팅 검증.
- CPU/GPU 실제 추론, 장기 운영, 인증/네트워크 접근 제어, Prometheus/Grafana.

현재 wrapper/.gitignore는 settings.csh 및 __pycache__만 제외한다. logs/, registry/, 실제 profiles/ 및 사내 경로/인증정보를 공개 저장소에 커밋하지 않도록 주의한다.

## 10. 보고용 요약

LSF 기반 서비스 배포 및 관리 인프라 1차 PoC를 완료하였다. 기존 GPU용 vLLM Singularity 이미지 내부에서 Mock HTTP 서비스를 실행하여 LSF Job 제출 및 실행, NFS 기반 Endpoint 정보 수집, 수동 Discovery/Health Check, 기존 K3s LiteLLM Pod와의 네트워크 통신, Job 종료에 따른 서비스 프로세스 정리를 검증하였다. 기존 운영 스크립트는 변경하지 않았다. 향후 자동 상태 감시, 장애 복구, Replica 관리, LiteLLM 동적 연동 및 실제 vLLM 추론 검증을 진행할 예정이다.
