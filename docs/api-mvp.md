# API / CLI MVP

기존 Controller와 동일한 desired/state 경로를 사용한다. API는 desired만 저장하고 Controller만 LSF Job을 변경한다. 기존 10초 대기 polling을 유지한다. 별도 DB, FastAPI, 이벤트 큐, RollingUpdate는 추가하지 않았다. Python 표준 라이브러리와 기존 PyYAML만 사용한다.

## 준비

프로젝트 루트에서 기존 Controller/desired/state를 백업한다. 기존 관리 Job이 있으면 동일 계정과 동일 state를 유지한다. API는 단일 제출 호스트에서 실행하고 API 시작 후 desired 직접 수정 및 다른 API writer를 금지한다. 최신 drain 지원 watch.py를 사용한다. 기존 desired.yaml이 없을 때만 다음을 실행한다.

```csh
mkdir -p lsf-controller-test registry logs
cp manager/desired.yaml.example lsf-controller-test/desired.yaml
```

기존 desired가 있으면 복사하지 않는다. Controller 실행:

```csh
source /path/to/lsf/conf/cshrc.lsf
python3 -u manager/reconcile.py --desired ./lsf-controller-test/desired.yaml --state ./lsf-controller-test/state.json --wrapper wrapper/run_vllm.sh --registry-dir ./registry --apply --watch
```

별도 터미널에서 같은 프로젝트 루트로 이동한다. 토큰을 한 번 생성하여 API와 CLI 터미널에 동일하게 설정한다. 토큰은 비밀로 보관하고 공개 저장소에 기록하지 않는다.

```csh
setenv LSFCTL_TOKEN `python3 -c 'import secrets; print(secrets.token_hex(32))'`
python3 -u manager/api_server.py --desired ./lsf-controller-test/desired.yaml --state ./lsf-controller-test/state.json
```

CLI 터미널에는 위에서 생성한 동일 토큰을 안전하게 전달한다. API는 127.0.0.1:18080에만 bind한다. 원격 사용은 승인된 SSH 터널을 이용한다. 직접 외부 노출 금지. 단일 공유 운영자 토큰이며 사용자별 RBAC는 없다.

```csh
chmod +x lsfctl
./lsfctl get deployments
```

chmod 없이 python3 lsfctl로도 실행 가능하다.

## 배포 파일

qwen.yaml 예시 (실제 Profile 존재 확인, 신규 전용 테스트 이름 사용):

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
./lsfctl apply -f qwen.yaml
./lsfctl get deployments
./lsfctl scale api-qwen-test --replicas 2
./lsfctl get deployments
./lsfctl delete api-qwen-test
./lsfctl get deployments
```

apply는 이름별 upsert이며 파일에 없는 다른 서비스를 삭제하지 않는다. 동일 설정 재적용은 중복 Job을 직접 생성하지 않는다. API 202는 설정 저장 성공이지 배포 완료가 아니다. TRACKED는 state의 Job ID 수이며 RUN/READY 수가 아니다. bjobs, Router 및 추론으로 확인한다.

delete는 안전한 논리 삭제( enabled=true, replicas=0 )다. 실제 Job 종료는 Controller가 수행하며 설정과 state는 유지한다. 같은 설정으로 다시 apply/scale하면 재배포 가능하다. scale은 enabled=true로 재개한다. 기존 launch 설정 변경은 HTTP 409로 거절한다. 새 이름 사용 전 기존 서비스를 0으로 축소한다. 기존 state와 불일치하거나 uncertain인 경우 자동 복구하지 않는다. API가 저장하는 JSON 문법은 YAML과 호환되지만 기존 YAML 주석/서식은 보존되지 않는다.

## 검증

전용 CPU 테스트 서비스에서 apply 1 → 2 → delete 0, 동일 apply 반복, 다른 서비스 보존, 잘못된 replicas 거절, launch 변경 409, 토큰 오류 401, API 재시작 후 설정 유지, Controller 재시작 후 기존 Job 유지 확인. API 중지 중에도 Controller는 계속 관리한다. 기존 Controller가 --registry-dir 없이 실행 중이면 종료 요청이 실제 scale-in으로 이어지지 않으므로 반드시 위 실행 옵션을 사용한다.

실제 HPC 테스트는 별도 수행 필요. 기존 Controller의 uncertain, 상태 조회 지연, drain best-effort 등의 제한은 유지된다.
