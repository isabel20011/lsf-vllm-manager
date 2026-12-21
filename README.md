# LSF vLLM Manager

기존 K3s와 LSF 기반 vLLM 서비스를 병행 운영하기 위한 프로젝트.

## 현재 상태 (2026-12-21)

CPU 실제 추론, LSF Job 배포, Registry 기반 Discovery, OSS Router 동적 설정, LiteLLM 연동, 자동 배포/종료 Job 복구/Scale-out PoC 완료 보고. Controller 안정화 1차 코드 반영 후 현장 재검증 진행 중. Controller는 현재 LSF 제출 호스트에서 직접 실행하며 Kubernetes 이관, GPU 실환경 및 HA 검증은 예정이다.

## 문서

- **[현재 전체 아키텍처 및 동작 원리](docs/architecture-flow.md)** — 최신 구조 기준 문서
- [Wrapper 상세 및 초기 PoC 기록](wrapper/README.md) — 초기 기록은 최신 아키텍처 문서를 우선
- [Discovery 및 Router 검증](docs/lsf-manager-test-steps.md)
- [Self-healing 검증](docs/self-healing-test.md)
- [Controller 안정화 1차 검증](docs/controller-stability-test.md)
- [LiteLLM 통합 검증](docs/litellm-integration-test.md)

## 실행 진입점

로컬 settings.csh와 LSF 환경 설정 후:

```bash
csh wrapper/run_vllm.sh
csh wrapper/run_vllm.sh cpu PROFILE --submit-only
```

자동화 실행 및 안전한 상태 관리 절차는 최신 아키텍처 및 안정화 검증 문서를 참조한다. 실제 사내 설정, 상태, 로그, 인증정보는 공개 저장소에 올리지 않는다.
