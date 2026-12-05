# 테스트용 샘플 문서

| 파일 | 출처 |
|---|---|
| `bodojaryo-reference.hwpx` | jkf87/hwpx-skill `assets/` (MIT) — 보도자료 양식 예시 |
| `gyehoek-reference.hwpx` | jkf87/hwpx-skill `assets/` (MIT) — 업무 계획 보고서 예시 |
| `problem-answer-reference.hwpx` | jkf87/hwpx-skill `assets/` (MIT) — 학습지 예시 |
| `research-school-plan-reference.hwpx` | jkf87/hwpx-skill `assets/` (MIT) — 28구역 연구계획서 예시 |

배포용 스킬 zip(`dist/hwpx-reader.zip`)에는 포함되지 않는다. 엣지 케이스(구형 .hwp, 손상 파일,
암호 문서, 중첩 표 등)는 `tests/test_hwpx_read.py`가 실행할 때 임시로 만들어 쓴다.
