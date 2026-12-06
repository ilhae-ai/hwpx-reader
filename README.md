# hwpx-reader

ChatGPT·ChatGPT Work·Claude에 설치해서 쓰는 **한글(HWPX) 문서 읽기·분석 스킬**입니다.
첨부한 `.hwpx` 파일을 읽고 요약, 표 추출(CSV), 양식 빈칸 찾기, 공문 표기 점검, 문서 모양 미리보기(HTML)를 합니다.

- 파이썬 표준 라이브러리만 사용하므로 설치할 패키지가 없습니다.
- 읽기 전용입니다. 문서를 만들거나 편집하지 않습니다.
- 구형 `.hwp`는 지원하지 않습니다. 한글에서 `.hwpx`로 저장해서 쓰면 됩니다.

**내려받기: [hwpx-reader.zip (최신 버전)](https://github.com/ilhae-ai/hwpx-reader/releases/latest/download/hwpx-reader.zip)** · 설치 방법은 [설치 가이드](docs/설치가이드.md), 질문 예시는 [사용 예시](docs/사용예시.md)를 보세요.

## 폴더 구성

| 경로 | 내용 |
|---|---|
| `skill/hwpx-reader/` | 배포되는 스킬 본체(SKILL.md, scripts, references) |
| `build.py` | 검사 후 `dist/hwpx-reader.zip` 생성 |
| `tests/` | 단위 테스트와 샘플 문서 |
| [`docs/설치가이드.md`](docs/설치가이드.md) | 플랫폼별 설치·관리자 배포 방법 |
| [`docs/사용예시.md`](docs/사용예시.md) | 팀원용 질문 예시 |

## 사용법

```bash
python3 -m unittest discover -s tests   # 테스트
python3 build.py                        # dist/hwpx-reader.zip 생성
```

스크립트를 직접 실행할 수도 있습니다.

```bash
python3 skill/hwpx-reader/scripts/hwpx_read.py info      문서.hwpx
python3 skill/hwpx-reader/scripts/hwpx_read.py text      문서.hwpx [--sections 1-3] [--max-chars N] [--no-tables]
python3 skill/hwpx-reader/scripts/hwpx_read.py tables    문서.hwpx [--table N] [--csv-dir 폴더] [--fill-merged]
python3 skill/hwpx-reader/scripts/hwpx_read.py structure 문서.hwpx
python3 skill/hwpx-reader/scripts/hwpx_read.py check     문서.hwpx [--strict] [--rule 코드]
python3 skill/hwpx-reader/scripts/hwpx_read.py preview   문서.hwpx [-o 미리보기.html] [--no-images]
```

모든 명령은 `--format json`을 지원합니다.

## 참고·라이선스

- MIT 라이선스(`skill/hwpx-reader/LICENSE`)
- 공문 표기 규칙은 [jkf87/hwpx-skill](https://github.com/jkf87/hwpx-skill)(MIT)을 참고해 각색했습니다. 자세한 내용은 `skill/hwpx-reader/THIRD_PARTY_NOTICES.md`에 있습니다.
- [canine89/hwpxskill](https://github.com/canine89/hwpxskill)은 라이선스가 공개되어 있지 않아 설계 아이디어만 참고했고 코드는 가져오지 않았습니다.
