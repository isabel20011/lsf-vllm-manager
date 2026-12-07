# CPU PoC (폐쇄망 반입용)

기존 Kubernetes 및 LiteLLM은 유지한다. 일부 GPU 서버만 추후 LSF로 이전한다. 이번 PoC는 기존 LSF CPU 실행 서버에서 vLLM Job을 실행하고 Endpoint를 발견하여 기존 LiteLLM에 연동 가능한지 검증한다. 자동 복구/상시 모니터링은 아직 구현하지 않는다.

## 반입
GitHub Code > Download ZIP 또는 https://github.com/isabel20011/lsf-vllm-manager/archive/refs/heads/main.tar.gz 를 다운로드하고 승인된 FTP 절차로 반입한다. 저장소는 코드만 포함한다. CPU 전용 vLLM SIF 및 소형 생성 모델 전체 파일(토크나이저 포함)은 별도로 준비한다. 회사 데이터나 인증키를 공개 저장소에 올리지 않는다.

## 사전 확인
LSF 제출 호스트에서 실행:
```bash
python3 --version
lsid
bqueues
bhosts
```
Python 3.6 이상, bsub/bjobs/bkill 사용 가능, 공유 경로에 코드와 로그 쓰기 권한이 필요하다. CPU 실행 호스트에 Apptainer 및 CPU 전용 vLLM 이미지가 필요하다. CPU ISA, vLLM 버전, --device cpu 지원, RAM 및 CPU KV cache 설정을 확인한다. GPU 이미지를 그대로 사용하지 않는다. 승인된 CPU Queue와 메모리 자원 요구 조건은 관리자에게 확인한다.

## 실행
```bash
tar -xzf lsf-vllm-manager-main.tar.gz
cd lsf-vllm-manager-main/poc
vi profile.json
python3 manager.py submit
python3 manager.py status
python3 manager.py discover
python3 manager.py test
```
profile.json의 queue, image, model, port 등을 실제 환경에 맞게 수정한다. host는 필요 시 승인된 CPU Host를 지정한다. 포트는 사전에 충돌 여부와 접근 정책을 확인한다. 모델은 예를 들어 CPU vLLM에서 지원하는 소형 causal LM을 선택한다. 기본 4 CPU, 30분 RUNLIMIT, float32, context 512, KV cache 1GB는 예시이며 메모리 요구량을 검증한다. logs/<JOBID>.out 및 .err에서 오류를 확인한다. RUN 상태라도 모델 로딩 완료 전에는 test가 실패할 수 있다.

## 기존 LiteLLM 연동
먼저 기존 LiteLLM Pod에서 발견된 Host:Port로 네트워크 접근이 가능한지 확인한다. 예: kubectl exec -n <namespace> <litellm-pod> -- curl http://<host>:18080/health (curl 설치 및 권한 필요).
```bash
python3 manager.py route-config
```
출력된 설정을 기존 LiteLLM 관리자가 검토하여 별도 PoC 모델명으로 등록한다. 동적 등록이 승인되고 /model/new 및 /model/delete가 지원되는 경우에만 아래 기능을 사용한다. 인증키는 환경변수로 안전하게 주입하며 파일에 저장하지 않는다.
```bash
python3 manager.py register
python3 manager.py unregister
```
LITELLM_URL, LITELLM_API_KEY 환경변수가 필요하다. API 응답 실패 시 실제 등록 여부를 관리자에게 확인한다. 수동 등록한 경우 관리자가 직접 삭제해야 한다. 기존 서비스 모델을 수정하지 않는다. 기존 Gateway에서 LSF로 접근 불가능하면 네트워크 정책 검토 후 별도 Gateway 여부를 결정한다.

## 종료
```bash
python3 manager.py stop
python3 manager.py status
python3 manager.py clear
```
먼저 LiteLLM 등록을 제거한다. clear는 DONE/EXIT 확인 시에만 상태 파일을 삭제한다. LSF 이력에서 사라진 경우 관리자 확인 후 수동 정리한다. 단일 사용자, 단일 Job, 순차 실행용이며 자동 복구, 포트 예약, DB, GPU 지원은 후속 개발 범위이다. Job 종료 후 자동 라우팅 해제는 구현되지 않았으므로 RUNLIMIT 전에 수동 정리한다. 실제 HPC 환경에서 실행 검증되지 않은 초기 코드이다.
