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

Job이 없다면 LSF submission host에서 기존 wrapper로 CPU 모델을 실행한다.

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

LSF submission host에서 추가 테스트 Job을 제출한다. Manager 로그, JSON, Router API를 확인한다. 동일 모델의 두 backend가 등록되면 각 엔진 로그로 요청 분산을 검증한다. 테스트 Job ID만 확인하고 bkill JOBID 실행 후 해당 backend 제거를 확인한다. 모든 테스트 Job 종료 시 sentinel만 남는지, 신규 Job 제출 시 자동 등록되는지 확인한다.

```bash
kubectl get pod -n test -l app=lsf-vllm-router -o custom-columns='UID:.metadata.uid,RESTART:.status.containerStatuses[*].restartCount'
kubectl logs -n test deploy/lsf-vllm-router -c manager --tail=50
kubectl exec -n test deploy/lsf-vllm-router -c manager -- cat /config/backends.json
```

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
