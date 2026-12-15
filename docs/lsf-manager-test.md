# LSF Manager 자동 Discovery PoC (test namespace)

기존 Router 이미지 및 watch.py 재사용. 신규 이미지 빌드 없음. 기존 운영 YAML과 wrapper는 변경하지 않는다.

## 1. 준비

K3s 관리 서버에서 최신 프로젝트를 반입하고 Bash로 실행한다. Python 3.8+ 및 Bash가 있는 glibc 기반 사내 이미지를 준비한다. LSF client와 registry가 NFS로 마운트된 노드를 선택한다. hostPath 사용 승인이 필요하다.

```bash
kubectl get nodes
kubectl get namespace test
kubectl create configmap lsf-manager-code --from-file=watch.py=manager/watch.py -n test --dry-run=client -o yaml | kubectl apply -f -
cp deploy/lsf-manager-test.yaml manager-local.yaml
cp deploy/lsf-router-test.yaml router-local.yaml
vi manager-local.yaml
vi router-local.yaml
```

두 로컬 YAML의 REPLACE_NODE, REPLACE_PYTHON_IMAGE, /REPLACE_LSF_ROOT, /REPLACE_REGISTRY_PATH, REPLACE_EXECUTION_CIDRS를 실제 값으로 변경한다. LSF root는 conf와 버전별 bin/lib/etc를 포함하는 경로이며 hostPath와 mountPath를 동일하게 유지한다. registry는 JOBID.json이 있는 디렉터리다. CIDR은 허용된 실행 노드 IP 대역(단일 IP는 /32). 실제 내부 경로는 공개 GitHub에 커밋하지 않는다. Router 이미지 주소도 필요시 사내 레지스트리로 변경한다.

## 2. Pod 내부 검증

```bash
kubectl apply --dry-run=server -f manager-local.yaml
kubectl apply -f manager-local.yaml
kubectl get pod lsf-manager-test -n test -o wide
kubectl exec -it -n test lsf-manager-test -- /bin/bash
```

Pod 내부:

```bash
python3 --version
id
source "$LSF_PROFILE"
command -v bjobs
ldd "$(command -v bjobs)" | grep 'not found'
lsid
bjobs
ls -l /registry
bjobs -noheader -o "stat exec_host" JOBID
getent hosts EXECUTION_HOSTNAME
python3 -c "import socket; print(socket.gethostbyname_ex('EXECUTION_HOSTNAME'))"
python3 -c "import urllib.request; print(urllib.request.urlopen('http://HOST:PORT/health',timeout=5).status)"
python3 -c "import urllib.request; print(urllib.request.urlopen('http://HOST:PORT/v1/models',timeout=5).read().decode())"
```

JOBID, EXECUTION_HOSTNAME, HOST, PORT는 실제 실행 중인 테스트 Job 값. ldd not found 출력이 없고 lsid/bjobs 정상이어야 한다. 인증 실패 시 실행 UID/GID, LSF 사용자 및 인증 정책, DNS, 필요한 추가 NFS 경로를 관리자와 확인한다. privileged, hostNetwork, 인증 우회는 기본으로 사용하지 않는다.

## 3. Manager 단독 실행

같은 Pod shell에서:

```bash
python3 -u /app/watch.py
```

별도 터미널:

```bash
kubectl exec -n test lsf-manager-test -- cat /config/backends.json
kubectl exec -n test lsf-manager-test -- python3 -m json.tool /config/backends.json
```

초기 sentinel 이후 실제 CPU 모델 IP/port/model ID가 PUBLISHED 되어야 한다. EXCLUDED 로그는 job 상태, DNS, CIDR, HTTP 등을 확인한다. 기존 watch.py는 9610~19609 포트 및 단일 chat model ID만 지원한다. 테스트 후 Ctrl+C로 watcher 종료, exit.

## 4. 통합 배포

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

별도 터미널:

```bash
curl -i http://localhost:18002/health
curl -i http://localhost:18002/v1/models
curl -i http://localhost:18002/v1/chat/completions -H 'Content-Type: application/json' -d '{"model":"qwen2.5-0.5b-cpu","messages":[{"role":"user","content":"What is 1+1?"}],"max_tokens":32}'
```

실제 model ID 사용. initContainer가 sentinel JSON을 먼저 생성하고 Router 기본 ENTRYPOINT 유지. Manager는 atomic rename으로 JSON 갱신한다. Router가 rename을 감지하는지는 이번 통합 테스트에서 확인한다.

## 5. 자동 등록/제거

LSF submission host에서 별도 테스트 Job을 실행한다.

```bash
csh wrapper/run_vllm.sh cpu PROFILE_NAME
bjobs
```

Manager 로그 및 JSON, Router /health와 /v1/models, 실제 추론을 확인한다. 동일 모델 두 Job의 backend가 모두 등록되는지 확인하고 요청 분산은 각 엔진 로그로 확인한다. 테스트 Job ID만 확인 후 bkill JOBID 실행. 종료된 backend가 제거되는지 확인한다. 모든 Job 종료 시 sentinel만 남고 기존 모델 요청이 성공하지 않아야 한다. 신규 Job을 다시 제출해 자동 등록을 검증한다. Pod UID/restart count도 비교한다.

## 6. 제한 및 정리

현재 read-only discovery MVP로 자동 bsub/bkill, LiteLLM 자동 등록, HA, 인증 모델, Manager 장애 시 설정 만료는 미구현. LSF 조회 일시 실패에도 backend 제외될 수 있다. registry 전체를 스캔하므로 테스트용 registry만 사용하거나 등록 범위를 확인한다. sentinel은 실제 backend가 아니므로 metrics scrape 경고가 발생할 수 있다. /health 200은 실제 추론 성공을 보장하지 않는다. 실제 사내 이미지/LSF 인증/hostPath/동적 reload는 현장 검증 필요.

```bash
kubectl delete -f router-local.yaml
kubectl delete configmap lsf-manager-code -n test
```

기존 수동 router-dynamic-test Pod는 별도 리소스이며 이 가이드에서 삭제하지 않는다.
