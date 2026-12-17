# LiteLLM 연동 및 자동 등록 PoC 테스트 작업 리스트

## 0. 범위
CPU Discovery STEP 6 완료(현장 사용자 보고). 기존 Manager/Router 유지. 기존 LiteLLM에 lsf-qwen-test 정적 alias 추가 완료(사용자 보고). 이번 개발은 별도 add-only 동기화 Controller이며 기본 dry-run이다. 자동 삭제, Self-healing, GPU 검증은 미구현. LiteLLM 1.82.1의 실제 관리자 API 응답 및 DB 설정은 현장에서 확인한다.

## 1. 기본 연동 검증 (필수)
기존 LiteLLM 설정:
```yaml
model_list:
  - model_name: lsf-qwen-test
    litellm_params:
      model: openai/qwen2.5-0.5b-cpu
      api_base: http://lsf-vllm-router.test.svc.cluster.local:8000/v1
      api_key: EMPTY
```
기존 모델 목록을 대체하지 말고 추가한다. 설정 반영 여부 확인. 테스트 CPU Job을 RUN 상태로 유지한다.
```bash
kubectl get svc -n test lsf-vllm-router
kubectl get pod -n test -l app=lsf-vllm-router
kubectl get svc -A | grep -i litellm
kubectl exec -n test deploy/lsf-vllm-router -c manager -- cat /config/backends.json
```
별도 터미널에서 실제 namespace, service, port로 치환:
```bash
kubectl port-forward -n LITELLM_NAMESPACE svc/LITELLM_SERVICE 14000:LITELLM_PORT
```
Bash에서 승인된 테스트 API key를 입력한다. 인증 없는 테스트 환경이면 Authorization 헤더를 생략한다.
```bash
read -rs -p 'LiteLLM test API key: ' TEST_KEY; echo
curl -i http://localhost:14000/v1/models -H "Authorization: Bearer $TEST_KEY"
curl -i http://localhost:14000/v1/chat/completions -H "Authorization: Bearer $TEST_KEY" -H 'Content-Type: application/json' -d '{"model":"lsf-qwen-test","messages":[{"role":"user","content":"What is 1+1?"}],"max_tokens":32}'
curl -iN http://localhost:14000/v1/chat/completions -H "Authorization: Bearer $TEST_KEY" -H 'Content-Type: application/json' -d '{"model":"lsf-qwen-test","messages":[{"role":"user","content":"Say hello"}],"max_tokens":32,"stream":true}'
```
성공: HTTP 200, 실제 응답, streaming SSE 및 정상 종료. 기존 K3s 모델도 동일 API에서 추론 확인. 실패 시 LiteLLM 로그, Service DNS, NetworkPolicy, 모델 alias, Router /v1/models를 확인한다. Job을 교체해도 LiteLLM 설정 및 Pod 재시작 없이 동일 alias로 추론되는지 확인한다. Backend가 모두 없으면 추론 실패가 정상이다.

## 2. LiteLLM 관리자 API 및 DB 확인 (필수)
운영 LiteLLM에 쓰기 전 담당자 승인 및 별도 테스트 LiteLLM/DB 권장. DB URL 값이나 관리자 키를 출력/공유하지 않는다. Deployment env 및 설정에서 DATABASE_URL 또는 general_settings.database_url 설정 여부, DB 연결 상태, master key 및 모델 관리 권한을 확인한다. /model/info가 실제 전체 모델 목록을 반환하는지 확인한다.
```bash
read -rs -p 'LiteLLM admin key: ' ADMIN_KEY; echo
curl -sS -o /dev/null -w '%{http_code}\n' http://localhost:14000/model/info -H "Authorization: Bearer $ADMIN_KEY"
```
200이면 관리자만 안전한 환경에서 응답 구조 data[].model_name, litellm_params.model, litellm_params.api_base, model_info.id를 확인한다. 응답에 민감한 설정이 포함될 수 있으므로 원문 공유 금지. 401/403은 권한, 404는 API 경로/버전, 5xx는 DB 및 서버 로그 확인. /model/new 지원 및 DB 쓰기 정책은 별도 확인한다. DB 미사용 또는 API 미지원이면 apply 금지, 정적 설정 유지.

## 3. Sync Controller dry-run 배포
프로젝트 루트에서:
```bash
python3 -m unittest discover -s tests -p 'test_litellm_sync.py'
kubectl create configmap lsf-litellm-code -n test --from-file=litellm_sync.py=manager/litellm_sync.py --dry-run=client -o yaml | kubectl apply -f -
cp deploy/litellm-sync-test.yaml litellm-sync-local.yaml
vi litellm-sync-local.yaml
```
REPLACE_PYTHON_IMAGE는 기존 Python 이미지, LITELLM_URL은 실제 승인된 LiteLLM Service URL로 변경. ROUTER_URL은 /v1 없이 설정한다. Secret은 승인된 사내 절차로 생성한다. 예시(Bash, 키를 명령행 인자로 넘기지 않음):
```bash
printf '%s' "$ADMIN_KEY" | kubectl create secret generic lsf-litellm-admin -n test --from-file=api-key=/dev/stdin
unset ADMIN_KEY
kubectl apply --dry-run=server -f litellm-sync-local.yaml
kubectl apply -f litellm-sync-local.yaml
kubectl logs -f -n test deploy/lsf-litellm-sync
```
Secret이 이미 존재하면 임의 덮어쓰기 금지. 기본 args는 --watch이며 30초마다 조회만 한다. 예상 EXISTS lsf-qwen-test (기존 정적 모델), 또는 CONFLICT (API가 다른 설정을 반환), WOULD ADD (목록에 없는 승인된 alias), NOT AVAILABLE (Router 모델 미존재). CONFLICT이면 쓰기 전 원인 확인. 기존 alias가 API에서 보이지 않으면 apply 금지.

## 4. 신규 모델 등록 검증 (승인 후 선택)
별도 테스트 LiteLLM 및 DB에서 진행한다. 실제 운영 LiteLLM에 쓰지 않는다. 로컬 YAML의 models.json에 별도 alias를 추가한다.
```json
{"lsf-qwen-test":"qwen2.5-0.5b-cpu","lsf-qwen-auto-test":"qwen2.5-0.5b-cpu"}
```
apply 후 rollout restart로 매핑을 다시 읽는다.
```bash
kubectl apply -f litellm-sync-local.yaml
kubectl rollout restart deployment/lsf-litellm-sync -n test
kubectl logs -f -n test deploy/lsf-litellm-sync
```
WOULD ADD lsf-qwen-auto-test 확인. 테스트 DB 백업, 관리자 API 승인, 단일 writer 및 전체 모델 목록 확인 후에만 args를 ["--watch", "--apply"]로 변경하여 apply한다. ADDED 후 다음 주기 EXISTS를 확인한다. /v1/models 및 /v1/chat/completions에서 lsf-qwen-auto-test 추론 검증. 동일 모델의 Backend 추가/제거 시 alias 중복 등록이 없어야 한다. 별도 신규 served model ID도 allowlist에 추가하여 동일 절차로 확인한다. 매핑 변경은 Controller 재시작 필요. API 응답이 불완전하거나 다른 등록 주체가 동시에 쓰면 중복 가능성이 있으므로 운영 적용 금지.

## 5. 종료/복구 검증
테스트 Job만 bkill하고 Router 모델 제거를 확인한다. Controller는 NOT AVAILABLE을 표시할 수 있으나 이미 등록된 alias는 삭제하지 않는다. 기존 alias 유지 시 EXISTS가 먼저 출력될 수 있다. 신규 Job 제출 후 동일 alias 추론 복구 확인. sentinel은 등록하지 않는다. 자동 삭제는 소유권 및 장애 유예 정책 확정 후 구현한다.

## 6. 정리
```bash
kubectl scale deployment/lsf-litellm-sync -n test --replicas=0
kubectl delete -f litellm-sync-local.yaml
kubectl delete configmap lsf-litellm-code -n test
```
이번 테스트 전용 Secret만 승인 후 삭제한다. DB에 생성된 테스트 alias는 Controller 중지 후 LiteLLM 관리자 UI/API에서 정확한 model_info.id와 소유권을 확인하여 삭제한다. 기존 lsf-qwen-test 및 K3s 모델은 삭제 금지. Deployment 삭제는 DB 모델 삭제를 의미하지 않는다.

## 7. 결과 체크리스트
- [ ] 수정 Wrapper bpeek 재연결 및 RUNLIMIT 확인
- [ ] LiteLLM 정적 alias 일반/streaming 추론
- [ ] 기존 K3s 모델 정상
- [ ] Job 교체 시 동일 alias 복구
- [ ] DB 및 관리자 API 확인
- [ ] Python 단위 테스트
- [ ] dry-run 기존 alias 인식
- [ ] dry-run 신규 alias 및 sentinel 제외
- [ ] 승인된 테스트 DB에서 신규 등록 및 중복 방지
- [ ] Job 종료 후 alias 유지 및 재실행 복구
- [ ] 테스트 리소스 정리

## 8. 다음 개발
관리자 API 응답 및 DB 정책 확인 후 소유권 기반 삭제/유예, 등록 상태 영속화 및 중복 방지 강화. 이후 비대화형 submit-only Wrapper, Desired State, LSF 권한/계정 검증, PEND 중복 방지, 재시도 제한 및 의도적 종료 구분을 포함한 Self-healing Controller 구현. GPU 및 HA 검증은 별도 진행한다.
