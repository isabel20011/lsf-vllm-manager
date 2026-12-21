# LSF Resource Profile 적용 및 검증

## 1. 준비
Controller를 중지하고 기존 settings.csh, desired/state 및 코드를 백업한다.
기존 Job은 자동 종료되지 않는다. 테스트는 별도 CPU Job으로 수행한다.
최신 코드를 반입하되 기존 settings.csh를 덮어쓰지 않는다.

## 2. 프로파일 설정
프로젝트 루트에서:
```csh
cp lsf-profiles/cpu-qwen2.5-0.5b-cpu.csh.example lsf-profiles/cpu-qwen2.5-0.5b-cpu.csh
vi wrapper/settings.csh
```
settings.csh에 다음을 추가한다.
```csh
set lsf_profile_dir = "$shared_root/lsf-profiles"
```
프로파일은 신뢰할 수 있는 관리자만 수정해야 한다. 디렉토리 설정을 활성화하면 모든 신규 제출에 mode-profile.csh 파일이 필요하다. GPU 및 mock도 각각 별도 파일을 준비해야 한다. 설정을 생략하면 기존 제출 방식으로 동작한다.
CPU 예시는 1 slot, 8192 MB 선택 및 예약이다. 실제 RAM 요구량은 측정 후 결정한다. 다중 슬롯 예약 정책은 미확인 상태다.

## 3. 검증
```csh
csh -n wrapper/run_vllm.sh
csh wrapper/run_vllm.sh cpu qwen2.5-0.5b-cpu --submit-only
```
출력된 LSF_RESOURCE_REQUEST와 SUBMITTED_JOB_ID를 확인한다.
```csh
set jid = 실제JobID
bjobs -l $jid | grep -i -A 8 "RESOURCE REQUIREMENT"
bjobs $jid
```
Combined/Effective에서 select, rusage, span을 확인한다. RUN 이후 모델 기동 및 기존 LiteLLM 추론을 검증한다. 1 slot은 PoC용이며 CPU 스레드 설정과 사이트 정책도 확인한다.

## 4. Requeue
```csh
brequeue -r $jid
bhist -l $jid
bjobs -a $jid
cat registry/$jid.json
kubectl exec -n test deploy/lsf-vllm-router -c manager -- cat /config/backends.json
```
동일 Job ID, 정상 기동, Registry 갱신, LiteLLM 추론 복구를 확인한다. 기존 Job의 리소스 요구사항은 Wrapper 변경만으로 바뀌지 않으므로 새로 제출한 테스트 Job을 사용한다.
실패 시 로그와 PEND 사유를 확인하고 반복 재큐잉하지 않는다.
테스트 종료 후 해당 Job만 bkill한다.

## 5. 실패 검증 및 롤백
프로파일 누락 또는 메모리 값 0/문자열은 bsub 이전에 실패해야 한다. 별도 테스트 프로파일로 확인한다.
롤백은 settings.csh의 lsf_profile_dir 설정 제거 또는 기존 코드 복원이다.
Controller 재개 전 desired/state 및 기존 Job을 확인하여 중복 제출을 방지한다.
자동 복구 정책, GPU 리소스 프로파일 및 슬롯별 예약량은 별도 검증 대상이다.
