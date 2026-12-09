# LSF vLLM Manager

기존 K3s와 LSF 기반 vLLM 서비스를 병행 운영하기 위한 프로젝트.

현재 1차 Mock 인프라 PoC 검증 완료. 기존 Singularity SIF 및 Profile 재사용, LSF Job 실행/종료, NFS Registry, 수동 Discovery 및 K3s Pod 접근 검증을 기반으로 개발한다. 최신 변경 후 HPC 재검증 필요.

- [설치, 코드 설명, 검증 결과 및 로드맵](wrapper/README.md)
- [초기 설계 문서 (참고용)](docs/architecture-flow.md)

실행 진입점: `csh wrapper/run_vllm.sh mock lsf-infra-poc` (settings.csh 최초 설정 필요). 실제 추론 및 자동 복구는 아직 검증되지 않았다.
