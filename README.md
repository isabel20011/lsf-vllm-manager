# LSF vLLM Manager

## 1. 프로젝트 목적
Kubernetes 기반 GPU 추론 서비스를 IBM Spectrum LSF 기반으로 전환하고, Apptainer 컨테이너를 통해 vLLM 서비스를 상시 운영하는 관리 시스템을 설계한다. GPU 할당 및 사용 이력은 LSF를 통해 관리하며 Kubernetes의 서비스 검색, 상태 확인, 장애 복구 기능은 별도 관리 프로그램으로 구현한다.

## 2. 현재 환경 및 전환 방향
- IBM Spectrum LSF Standard 10.1.0.15, RHEL 8.6/8.10, H100/H200 GPU 환경
- 기존 Kubernetes/vLLM Production Stack 기반 추론 서비스에서 LSF Job 기반 서비스로 전환
- Docker 대신 Apptainer/Singularity 검토
- 일반 사용자는 bsub를 통해 GPU를 할당받고 컨테이너 실행
- root 권한 제한은 LSF 자체 기능이 아닌 운영 정책으로 별도 확인 필요

## 3. 목표 아키텍처
```text
Clients (OpenWebUI / Claude Code / Roo / Codex)
                  |
             LiteLLM Proxy
                  |
          vLLM API endpoints
                  |
      GPU nodes (Apptainer + vLLM)

LLM Service Manager ---- PostgreSQL Registry
         |                    |
         +---- IBM LSF -------+ (Job/Host 상태 관리)
         +---- LiteLLM (Endpoint 등록/제외)
         +---- Health Monitor / Recovery Manager

Shared Storage: SIF, model weights, logs
Monitoring: Prometheus / DCGM (도입 검토)
```

LSF는 GPU 할당과 Job lifecycle을 담당하고, Manager는 모델 배포와 서비스 lifecycle을 담당한다. LiteLLM은 인증 및 요청 라우팅을 담당한다.

## 4. 모델 배포 예시
```bash
bsub -q <gpu_queue> -gpu "num=4" -J vllm-qwen \
  -o logs/vllm-%J.out -e logs/vllm-%J.err ./run_vllm.sh
```

```bash
#!/bin/bash
apptainer exec --nv /containers/vllm.sif \
  vllm serve /models/Qwen3-32B \
  --host 0.0.0.0 --port 8000 --tensor-parallel-size 4
```

위 명령은 PoC 예시이며 실제 Queue, GPU 격리, 모델 경로, 포트 및 버전 호환성을 검증해야 한다. SSH 직접 실행으로 LSF 자원 할당을 우회하지 않는다.

## 5. Model Registry
PostgreSQL에 모델 배포 및 Endpoint 정보를 관리한다.
- deployment_id, model_name, lsf_job_id, execution_host, endpoint
- gpu_info, image_path, model_path, owner
- status, last_health_check, retry_count

상태: PENDING → STARTING → HEALTHY / UNHEALTHY → STOPPING / FAILED.
동일 모델의 복수 인스턴스를 지원하도록 배포 ID와 모델명을 구분한다.

## 6. Discovery 및 Health Check
- bjobs, bjobs -l, bhosts로 Job 및 실행 Host 확인
- 실행 시 Job ID, Host/IP, Port를 Registry에 등록
- /health, /v1/models 및 소규모 추론 요청으로 서비스 상태 확인
- 정상 Endpoint만 LiteLLM 라우팅에 포함
- 초기 확인 주기는 30초를 후보로 하며 타임아웃 및 연속 실패 기준은 PoC에서 결정

## 7. 장애 복구
1. Health Monitor가 장애 감지
2. 비정상 Endpoint를 LiteLLM 라우팅에서 제외
3. bjobs, bhist, bhosts 및 로그로 원인 확인
4. 필요 시 기존 Job 종료 및 신규 bsub 제출
5. 신규 서비스 Health Check 통과 후 Registry 및 LiteLLM 갱신

중복 Job 방지, 재시도 제한, backoff, 수동 개입 조건을 구현한다. LSF의 재실행 정책만으로 모든 vLLM 장애가 복구된다고 가정하지 않는다.

## 8. Python 프로젝트 구조 (제안)
```text
lsf-vllm-manager/
├── main.py
├── api/
├── scheduler/lsf_manager.py
├── container/apptainer_manager.py
├── model/deploy.py
├── model/registry.py
├── discovery/node_discovery.py
├── monitoring/health_monitor.py
├── recovery/recovery_manager.py
├── gateway/litellm_manager.py
└── config/
```

## 9. 단계별 구현 계획
- [ ] 기존 GPU 노드의 LSF 등록 상태 및 GPU 리소스 확인
- [ ] Queue 정책, RUNLIMIT, preemption, fairshare, GPU 할당 및 격리 검증
- [ ] Apptainer 설치 및 SIF/모델 공유 스토리지 검증
- [ ] 단일 GPU vLLM Job 실행 및 API 호출
- [ ] Multi-GPU TP 배포 및 성능 검증
- [ ] Python LSF Job 관리 모듈 구현
- [ ] Registry, Discovery, Health Monitor 구현
- [ ] LiteLLM Endpoint 연동 및 장애 복구 구현
- [ ] 장시간 운영 및 장애 시나리오 검증

## 10. 미확정 사항
GPU 노드의 실제 LSF 등록 여부, 관리자 권한 정책, 상시 서비스 Queue 허용 여부, Apptainer 설치 가능 여부, GPU device 격리, 관리 서버와 Compute Node 간 네트워크 및 포트 정책은 확인이 필요하다.

본 문서는 초기 설계안이며 실제 구현 및 테스트 완료를 의미하지 않는다.
