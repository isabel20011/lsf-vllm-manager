# OSS Router Native Health Check 상세 테스트 가이드

## 1. 목적 및 환경

- 이미지: `lmcache/lmstack-router:0.1.9.dev9-g37bafbcf5.d20260107`
- Namespace: `test`
- [공식 소스코드 (37bafbcf5)](https://github.com/vllm-project/production-stack/tree/37bafbcf5/src/vllm_router)
- 기존 LSF Router 및 LiteLLM은 유지하고 별도 Pod에서 OSS 기능만 검증한다.
- 실제 GPU/LSF Job 없이 Mock HTTP Backend 2개로 장애 및 복구를 재현한다.
- 검사는 순차적으로 수행되며 요청 timeout 10초, 검사 완료 후 60초 대기한다. 한 번 실패하면 제외하고 이후 성공하면 다시 포함한다.
- 현재 문서는 검증 절차이며 실제 환경 테스트 완료를 의미하지 않는다.

## 2. 테스트 구조

```mermaid
flowchart TD
  I[Init Container] --> C[emptyDir /config]
  C --> R[OSS Router :8000]
  R --> A[Mock Backend A :18081]
  R --> B[Mock Backend B :18082]
  M[Mock Container] --> A
  M --> B
  M --> C
```

Mock Container에서 장애 marker를 생성하면 해당 Backend의 POST 요청만 HTTP 503을 반환한다. 기존 Discovery Manager는 이 테스트에 참여하지 않는다.

## STEP 1. 최신 코드 반입

[최신 main.tar.gz](https://github.com/isabel20011/lsf-vllm-manager/archive/refs/heads/main.tar.gz)를 기존 승인된 절차로 반입한다.

필요 파일:
- manager/watch.py
- deploy/lsf-router-test.yaml
- deploy/router-native-health-test.yaml
- docs/router-native-health-test.md

기존 settings.csh, desired.json, state.json 및 사내 설정 YAML은 덮어쓰지 않는다.

## STEP 2. 독립 테스트 YAML 수정

```bash
vi deploy/router-native-health-test.yaml
```

REPLACE_PYTHON_IMAGE 두 곳을 기존 Manager의 Python 이미지로 변경한다. Router 이미지도 필요한 경우 사내 Registry 경로로 변경하되 태그는 위 버전을 유지한다.

## STEP 3. 테스트 Pod 배포

```bash
kubectl apply -f deploy/router-native-health-test.yaml
kubectl get pods -n test
kubectl wait --for=condition=Ready pod/router-native-health-test -n test --timeout=120s
kubectl logs -n test router-native-health-test -c router --tail=100
```

예상: router-native-health-test 2/2 Running, Router 로그에 Health check thread started. Pod Ready는 Backend 정상 여부를 보장하지 않는다. 시작 시 Mock 서버 준비보다 Health Check가 먼저 수행될 수 있으므로 초기 검사 이후 최대 한두 사이클 기다린다.

## STEP 4. 정상 Backend 2개 Load Balancing

```bash
kubectl exec -it -n test router-native-health-test -c mock -- /bin/sh
```

이후 명령은 Mock 컨테이너 내부에서 실행한다.

```sh
cat > /tmp/test.py <<'PY'
import urllib.request
import json
import time

for i in range(10):
    try:
        req = urllib.request.Request(
            "http://127.0.0.1:8000/v1/chat/completions",
            data=json.dumps({
                "model": "health-test",
                "messages": [{"role": "user", "content": "hi"}],
                "stream": False
            }).encode(),
            headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=15) as res:
            data = json.load(res)
            print(i, data["choices"][0]["message"]["content"])
    except Exception as e:
        print(i, "ERROR", e)
    time.sleep(1)
PY
python3 /tmp/test.py
```

예상: 18081과 18082가 번갈아 출력된다. 시작 순서는 무관하며 오류 없이 두 Backend가 모두 사용되어야 한다.

## STEP 5. Backend B 장애 및 자동 제외

Mock 컨테이너 내부:

```sh
touch /config/fail-18082
sleep 75
python3 /tmp/test.py
```

예상: 모든 요청이 18081로 전달된다. 별도 호스트 터미널에서 로그 확인:

```bash
kubectl logs -n test router-native-health-test -c router --tail=50
```

예상 로그: health-test at http://127.0.0.1:18082 not healthy!

75초는 빠른 Mock 응답 기준 대기 예시이며 검사 지연 시 로그를 확인하고 추가 대기한다. 장애 감지 전 요청은 실패할 수 있다.

## STEP 6. Backend B 정상 복구 및 자동 재등록

Mock 컨테이너 내부:

```sh
rm /config/fail-18082
sleep 75
python3 /tmp/test.py
```

예상: 18081, 18082 모두 다시 출력된다. Router 재시작이나 backends.json 변경 없이 복구되는지 확인한다.

## STEP 7. Dynamic Config 변경 후 Health Check 유지

Mock 컨테이너 내부에서 Backend A만 등록한다.

```sh
python3 - <<'PY'
import json
from pathlib import Path
p = Path("/config/backends.json")
d = json.loads(p.read_text())
d["static_backends"] = "http://127.0.0.1:18081"
d["static_models"] = "health-test"
d["static_model_types"] = "chat"
d["static_backend_health_checks"] = True
tmp = p.with_suffix(".tmp")
tmp.write_text(json.dumps(d))
tmp.replace(p)
PY
sleep 30
python3 /tmp/test.py
```

예상: 18081만 출력. 이후 Backend B를 다시 등록한다.

```sh
python3 - <<'PY'
import json
from pathlib import Path
p = Path("/config/backends.json")
d = json.loads(p.read_text())
d["static_backends"] = "http://127.0.0.1:18081,http://127.0.0.1:18082"
d["static_models"] = "health-test,health-test"
d["static_model_types"] = "chat,chat"
d["static_backend_health_checks"] = True
tmp = p.with_suffix(".tmp")
tmp.write_text(json.dumps(d))
tmp.replace(p)
PY
sleep 75
python3 /tmp/test.py
```

두 Backend 정상 확인 후 STEP 5~6을 반복한다. Dynamic Config 갱신 이후에도 장애 제외 및 재등록이 정상인지 확인한다. 설정 반영이 늦으면 Router 로그를 확인하고 추가 대기한다.

## STEP 8. 기존 LSF Router 적용 (독립 테스트 성공 후)

기존 Deployment의 사내 이미지, nodeSelector, NFS mount, REGISTRY_DIR 설정을 유지한다. 저장소의 placeholder YAML을 그대로 적용하지 않는다.

ConfigMap에 watch.py만 있는지 확인:

```bash
kubectl get cm lsf-manager-code -n test -o jsonpath='{.data}' 
```

watch.py만 존재할 경우:

```bash
kubectl create configmap lsf-manager-code --from-file=watch.py=manager/watch.py -n test --dry-run=client -o yaml | kubectl apply -f -
```

다른 키가 있다면 watch.py 키만 patch한다. Bash 기준:

```bash
python3 -c 'import json; print(json.dumps({"data":{"watch.py":open("manager/watch.py").read()}}))' > /tmp/lsf-watch-patch.json
kubectl patch configmap lsf-manager-code -n test --type=merge --patch-file=/tmp/lsf-watch-patch.json
rm /tmp/lsf-watch-patch.json
```

Native Health Check 활성화:

```bash
kubectl set env deployment/lsf-vllm-router -n test -c manager ROUTER_NATIVE_HEALTH=true
kubectl rollout status deployment/lsf-vllm-router -n test
```

환경변수 값이 이미 true여서 Pod template이 변경되지 않았다면 ConfigMap 코드 반영을 위해 별도로 rollout restart가 필요하다. 단일 Replica 재시작 중 일시적인 서비스 중단 가능.

```bash
kubectl exec -n test deploy/lsf-vllm-router -c manager -- cat /config/backends.json
kubectl logs -f -n test deploy/lsf-vllm-router -c router
```

실제 Backend가 존재하면 static_backend_health_checks: true, Sentinel만 있으면 false가 예상된다. 기존 watch.py의 LSF RUN, /health, /v1/models 검사는 유지한다.

LiteLLM 기존 테스트 모델로 non-streaming 및 streaming 추론을 검증하고, 승인된 테스트 LSF Job 교체 후 Backend 자동 갱신 및 추론 유지 여부를 확인한다.

## STEP 9. 롤백 및 정리

문제 발생 시:

```bash
kubectl set env deployment/lsf-vllm-router -n test -c manager ROUTER_NATIVE_HEALTH=false
kubectl rollout status deployment/lsf-vllm-router -n test
```

Mock 컨테이너에서 exit 후 별도 테스트 Pod 삭제:

```bash
kubectl delete pod router-native-health-test -n test
```

## 3. 검증 체크리스트

- [ ] 별도 테스트 Pod 정상 실행
- [ ] Health Check Thread 실행 확인
- [ ] 정상 Backend 2개 Load Balancing
- [ ] Backend B 장애 자동 감지
- [ ] 장애 Backend Routing 자동 제외
- [ ] 정상 Backend 추론 서비스 유지
- [ ] Backend B 정상 복구 후 자동 재등록
- [ ] Dynamic Config 변경 후 Health Check 유지
- [ ] 기존 LSF Router에 최신 watch.py 반영
- [ ] 기존 LSF Router Native Health Check 활성화
- [ ] LiteLLM 추론 정상 동작
- [ ] LSF Job 교체 시 Backend 자동 갱신

## 4. 제약 및 후속 개발

Static 검사 timeout 10초 및 60초 대기는 고정이며, 일시적 지연도 장애로 판단할 수 있다. Metrics의 기존 healthy 값이 남을 수 있으므로 자동 bkill의 단독 근거로 사용하지 않는다. Backend 인증 및 실제 모델 API 호환성은 별도 검증한다.

이번 단계에는 Controller 변경이나 자동 bkill이 없다. 독립 테스트 및 통합 테스트 완료 후 장애 상태 공유, Startup Grace Period, 연속 실패 판단, 안전한 Job 종료 및 재배포, Kubernetes 이관을 진행한다.
