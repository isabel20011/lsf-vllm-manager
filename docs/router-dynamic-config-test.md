# 기존 Router 이미지 Dynamic Config 검증 가이드

## 1. 현재 확인 결과

이미지: `lmcache/lmstack-router:0.1.9.dev9-g27bafbcf5.d20260107`

- 기본 ENTRYPOINT 및 static discovery 실행 성공 (Uvicorn running).
- --help는 ValueError (문자열 포맷팅 오류 추정)로 종료.
- --dynamic-config-json /tmp/backends.json 실행 시 파일 없음 오류: 옵션 인식 확인.
- JSON 규격, 실시간 reload, 실제 LSF 추론은 아직 미검증.
- 이미지 재빌드 없이 테스트한다. 기존 운영 Pod는 변경하지 않는다.

## 2. 초기 설정 파일

K3s 관리 서버에서 실행한다. 아래 명령은 Bash/sh 기준이다.

```bash
mkdir -p router-test
cd router-test
cat > backends.json <<'EOF'
{
  "service_discovery": "static",
  "routing_logic": "roundrobin",
  "static_backends": "http://127.0.0.1:19600",
  "static_models": "test-model",
  "static_model_types": "chat"
}
EOF

kubectl create configmap router-dynamic-config \
  --from-file=backends.json -n inference \
  --dry-run=client -o yaml | kubectl apply -f -
```

## 3. 테스트 Pod

```bash
cat > router-dynamic-test.yaml <<'EOF'
apiVersion: v1
kind: Pod
metadata:
  name: router-dynamic-test
  namespace: inference
spec:
  restartPolicy: Never
  containers:
    - name: router
      image: lmcache/lmstack-router:0.1.9.dev9-g27bafbcf5.d20260107
      imagePullPolicy: IfNotPresent
      args:
        - "--port"
        - "8000"
        - "--service-discovery"
        - "static"
        - "--static-backends"
        - "http://127.0.0.1:19600"
        - "--static-models"
        - "test-model"
        - "--routing-logic"
        - "roundrobin"
        - "--dynamic-config-json"
        - "/config/backends.json"
      ports:
        - containerPort: 8000
      volumeMounts:
        - name: dynamic-config
          mountPath: /config
          readOnly: true
  volumes:
    - name: dynamic-config
      configMap:
        name: router-dynamic-config
EOF

kubectl delete pod router-dynamic-test -n inference --ignore-not-found
kubectl apply -f router-dynamic-test.yaml
kubectl get pod router-dynamic-test -n inference
kubectl logs -f router-dynamic-test -n inference
```

사내 레지스트리 주소가 다르면 image를 변경한다. command를 지정하지 않아 이미지 ENTRYPOINT를 유지한다. ConfigMap은 subPath 없이 디렉터리로 마운트한다.

성공 조건: 파일 없음/JSON 파싱 오류 없이 Uvicorn 실행, Running 유지.

## 4. 초기 API 확인

```bash
kubectl exec -n inference router-dynamic-test -- cat /config/backends.json
kubectl port-forward -n inference pod/router-dynamic-test 18001:8000
```

별도 터미널:

```bash
curl -i http://localhost:18001/health
curl -i http://localhost:18001/v1/models
kubectl get pod router-dynamic-test -n inference \
  -o custom-columns='UID:.metadata.uid,START:.status.startTime,RESTART:.status.containerStatuses[0].restartCount'
```

임시 backend는 실제 서버가 아니므로 추론 실패가 정상이다. 모델 목록 노출 여부는 구현에 따라 다르다.

## 5. 실행 중 JSON 갱신

```bash
cat > backends.json <<'EOF'
{
  "service_discovery": "static",
  "routing_logic": "roundrobin",
  "static_backends": "http://127.0.0.1:19601",
  "static_models": "test-model-v2",
  "static_model_types": "chat"
}
EOF

kubectl create configmap router-dynamic-config \
  --from-file=backends.json -n inference \
  --dry-run=client -o yaml | kubectl apply -f -

kubectl exec -n inference router-dynamic-test -- cat /config/backends.json
kubectl logs -n inference router-dynamic-test --tail=50
curl -i http://localhost:18001/health
curl -i http://localhost:18001/v1/models
kubectl get pod router-dynamic-test -n inference \
  -o custom-columns='UID:.metadata.uid,START:.status.startTime,RESTART:.status.containerStatuses[0].restartCount'
```

ConfigMap 투영에는 1~2분 이상 걸릴 수 있다. 파일 변경 후 Router watcher의 갱신도 기다린다.

- [ ] Pod 내부 JSON 변경
- [ ] Router 로그 또는 API에서 새 설정 반영 확인
- [ ] 이전 backend 제거 확인
- [ ] UID, 시작 시간, restart count 유지

파일 변경만으로 성공 판정하지 않는다. ConfigMap의 심볼릭 링크 교체를 watcher가 감지하지 못하면 최종 구조와 같은 writable emptyDir에서 직접 파일을 교체하는 테스트를 추가한다.

## 6. 실제 LSF CPU 모델 연동

기존 프로젝트 경로의 LSF submission host에서 실행:

```bash
csh wrapper/run_vllm.sh cpu PROFILE_NAME
bjobs
cat registry/JOBID.json
curl http://LSF_HOST:PORT/v1/models
```

실제 IP, port, model ID를 확인하고 K3s 관리 서버의 backends.json을 수정한다.

```json
{
  "service_discovery": "static",
  "routing_logic": "roundrobin",
  "static_backends": "http://LSF_HOST:PORT",
  "static_models": "qwen2.5-0.5b-cpu",
  "static_model_types": "chat"
}
```

실제 값으로 치환 후:

```bash
kubectl create configmap router-dynamic-config \
  --from-file=backends.json -n inference \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl exec -n inference router-dynamic-test -- cat /config/backends.json
curl -i http://localhost:18001/v1/models
curl -i http://localhost:18001/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"qwen2.5-0.5b-cpu","messages":[{"role":"user","content":"What is 1+1?"}],"max_tokens":32}'
```

실제 model ID로 요청한다. 위 curl은 port-forward가 유지된 상태에서 실행한다. HTTP 200 및 실제 추론 응답, LSF bpeek 요청 로그를 확인한다.

## 7. 테스트 정리

port-forward는 Ctrl+C로 종료한다.

```bash
kubectl delete pod router-dynamic-test -n inference --ignore-not-found
kubectl delete configmap router-dynamic-config -n inference --ignore-not-found
```

LSF 테스트 Job 종료는 해당 테스트 Job ID를 확인한 후 별도로 bkill 한다.

## 8. 최종 구축 방향

수동 ConfigMap 테스트가 성공하면 Manager가 emptyDir의 backends.json을 자동 생성/갱신하고 Router가 읽는 구조로 전환한다. 기존 Router 이미지 및 Python 이미지 재사용을 우선한다. 현재 문서는 검증 가이드이며 manager/watch.py 및 deploy/lsf-router.yaml은 변경하지 않았다. 실제 이미지의 JSON 호환성 및 reload는 현장 검증이 필요하다.
