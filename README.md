# hwpx-reader

ChatGPT·ChatGPT Work·Claude에 설치해서 쓰는 **한글(HWPX) 문서 스킬** 두 가지입니다.

- **hwpx-reader (읽기):** 첨부한 `.hwpx` 파일을 읽고 요약, 표 추출(CSV), 양식 빈칸 찾기, 공문 표기 점검, 문서 모양 미리보기(HTML)를 합니다. 읽기 전용이라 문서를 고치지 않습니다.
- **hwpx-writer (쓰기, 선택):** 양식을 채우거나 보고서 템플릿으로 새 문서를 만들어 새 `.hwpx`로 저장합니다. 아래 [쓰기 스킬](#쓰기-스킬-hwpx-writer)을 보세요.
- 파이썬 표준 라이브러리만 사용하므로 설치할 패키지가 없습니다.
- 구형 `.hwp`는 지원하지 않습니다. 한글에서 `.hwpx`로 저장해서 쓰면 됩니다.

**소개·설치 페이지: https://hwpx.ilhae.ai**

Claude Code·Codex에 한 줄로 설치(스킬 2종을 `~/.claude/skills`, `~/.codex/skills`에 넣음):

```bash
curl -fsSL https://hwpx.ilhae.ai/skills/install-skills.sh | zsh     # macOS·Linux
irm https://hwpx.ilhae.ai/skills/install-skills.ps1 | iex            # Windows PowerShell
```

**내려받기: [hwpx-reader.zip](https://github.com/ilhae-ai/hwpx-reader/releases/latest/download/hwpx-reader.zip) (읽기) · [hwpx-writer.zip](https://github.com/ilhae-ai/hwpx-reader/releases/latest/download/hwpx-writer.zip) (양식 채우기·새 문서)** · 설치 방법은 [설치 가이드](docs/설치가이드.md), 질문 예시는 [사용 예시](docs/사용예시.md)를 보세요.

## 쓰기 스킬 hwpx-writer

- **양식 채우기:** 받은 .hwpx 양식의 빈 표 칸·이름 붙은 칸·누름틀·○○ 자리표시·체크박스를 채워 **새 .hwpx로 저장**합니다. 원본 서식은 그대로 두고 글자만 바꿉니다.
- **새 문서 만들기:** 템플릿의 견본 문단(제목·장·□/ㅇ/- 항목·표)을 복제해 새 보고서를 만듭니다. 제목·소제목 상자에서 글자가 넘치면 상자를 넓히거나 글자를 줄여 한 줄에 맞춥니다. 내장 `보고서` 템플릿이 있고, 팀 서식으로 직접 템플릿을 만들 수도 있습니다([템플릿 만들기](skill/hwpx-writer/references/template-guide.md)).
- 결과는 HTML 미리보기와 함께 받습니다.

- 읽기 스킬과 따로 설치합니다. 공통 코드가 zip 안에 함께 들어 있어 혼자서도 동작합니다.
- 새 문서는 템플릿 서식으로만 만듭니다. 템플릿에 없는 서식을 즉석에서 만들지는 않습니다.

```bash
python3 skill/hwpx-writer/scripts/hwpx_fill.py slots 양식.hwpx               # 채울 자리 목록
python3 skill/hwpx-writer/scripts/hwpx_fill.py fill  양식.hwpx --values 값.json -o 결과.hwpx --preview 결과.html
python3 skill/hwpx-writer/scripts/hwpx_new.py  templates                     # 내장 템플릿과 견본 목록
python3 skill/hwpx-writer/scripts/hwpx_new.py  new --template 보고서 --content 내용.json -o 새문서.hwpx --preview 새문서.html
python3 tools/build_templates.py                                           # 내장 템플릿 다시 만들기
```

## 폴더 구성

| 경로 | 내용 |
|---|---|
| `skill/hwpx-reader/` | 배포되는 스킬 본체(SKILL.md, scripts, references) |
| `skill/hwpx-writer/` | 쓰기 스킬(양식 채우기·새 문서). 공통 코드는 빌드할 때 읽기 스킬에서 복사 |
| `tools/build_templates.py` | 샘플 문서에서 내장 보고서 템플릿 생성 |
| `build.py` | 검사 후 `dist/hwpx-reader.zip`, `dist/hwpx-writer.zip` 생성 |
| `tests/` | 단위 테스트와 샘플 문서 |
| [`docs/설치가이드.md`](docs/설치가이드.md) | 플랫폼별 설치·관리자 배포 방법 |
| [`docs/사용예시.md`](docs/사용예시.md) | 팀원용 질문 예시 |
| `site/` | hwpx.ilhae.ai 소개 페이지와 설치 스크립트(`site/skills/install-skills.sh·.ps1`) |
| `tools/build_site.py`, `cloudflare.config.ts` | 사이트 빌드(zip 포함 → `_site/`)와 Cloudflare 배포 설정. main에 push하면 자동 배포 |

## 사용법

```bash
python3 -m unittest discover -s tests   # 테스트
python3 build.py                        # dist/ 에 zip 2개 생성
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
