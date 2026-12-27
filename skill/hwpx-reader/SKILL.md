---
name: hwpx-reader
description: "첨부된 한글(한컴오피스) HWPX 문서(.hwpx)를 읽고 분석한다. 요약·핵심 정리, 표 데이터 추출(병합 칸 포함, CSV), 양식의 빈칸·서식 구조 분석, 공문서 표기(날짜·시간·금액·붙임) 점검, 문서 모양을 HTML로 미리 보기에 사용한다. 사용자가 .hwpx 파일을 첨부했거나 한글 파일·한컴 문서·공문·보도자료·계획서의 내용을 물을 때 사용한다. Reads and analyzes Korean Hancom HWPX documents. 문서 생성·편집은 하지 않는다."
---

# HWPX 문서 읽기·분석

HWPX는 한글(한컴오피스)의 표준 문서 형식으로, 내부가 ZIP으로 묶인 XML이다. 이 스킬은 **읽기 전용**이다. 스크립트가 원문을 정확히 꺼내고, 모델은 그 결과를 바탕으로 해석·요약·판단한다. 스크립트는 파이썬 표준 라이브러리만 쓰므로 설치할 것이 없다.

## 1. 준비

1. **스크립트 위치**는 이 SKILL.md와 같은 폴더의 `scripts/hwpx_read.py`다. 경로를 모르면 현재 프로젝트나 스킬 설치 폴더에서 `find . -name hwpx_read.py -path "*/hwpx-reader/*"`로 찾는다.
2. **첨부 파일**은 대화에 표시된 경로를 먼저 확인한다. 경로가 없으면 업로드 폴더와 현재 작업 폴더를 차례로 검색한다. 수정 시각은 업로드 시각과 다를 수 있으므로 제한하지 않는다. 현재 폴더가 루트라면 프로젝트 폴더로 이동한 뒤 검색한다.
   ```bash
   find /mnt/user-data/uploads /mnt/data -type f \( -iname "*.hwpx" -o -iname "*.hwp" \) 2>/dev/null
   find . -type f \( -iname "*.hwpx" -o -iname "*.hwp" \) 2>/dev/null
   ```
3. 코드 실행 도구가 꺼져 있으면 파일을 열 수 없다. 사용자에게 코드 실행(코드 인터프리터)을 켜 달라고 안내한다. 이때 내용을 짐작해서 답하지 않는다.
4. **Python 명령**: 웹·앱(claude.ai, ChatGPT)의 실행 공간에는 `python3`가 준비되어 있다. 사용자 PC에서 실행되는 도구(Claude Code, Codex CLI 등)에서는 PC에 Python 3.7 이상이 있어야 한다.
   - 아래 예시의 `python3`가 없으면 `python`, Windows에서는 `py -3` 순서로 시도한다. `python --version`으로 3.7 이상인지 확인한다.
   - Windows에서 `python`을 실행했을 때 Microsoft Store가 열리면 Python이 설치되지 않은 것이다.
   - 어떤 명령도 동작하지 않으면 Python이 없는 것이다. 사용자에게 python.org(또는 Microsoft Store)에서 Python 3을 설치하고, Windows에서는 설치 화면의 "Add python.exe to PATH"를 체크하라고 안내한다. 이때도 내용을 짐작해서 답하지 않는다.
   - Windows PowerShell에서는 `find` 대신 다음으로 파일을 찾는다.
     `Get-ChildItem -Path . -Recurse -File -Include *.hwpx,*.hwp,hwpx_read.py -ErrorAction SilentlyContinue | Select-Object FullName`

## 2. 작업 순서

**항상 `info`부터 실행한다.** 파일이 정상인지와 문서 규모를 확인한 다음, 요청에 맞는 명령을 고른다.

```bash
python3 scripts/hwpx_read.py info  "/경로/문서.hwpx"
```

| 사용자 요청 | 실행할 명령 | 답변 방법 |
|---|---|---|
| 요약, 핵심 정리, 질문 답변, 일정·금액·담당자 찾기 | `text` | playbook의 "요약" 절 |
| 표 뽑기, 엑셀로, 표 비교 | `tables` (필요하면 `--csv-dir`) | playbook의 "표" 절 |
| 빈칸이 어디인지, 양식 구조, 서식·글꼴·여백 | `structure` | playbook의 "양식" 절 |
| 공문 표기 점검, 오탈자·표기 검토 | `check` (+ 판단에 필요하면 `text`) | playbook의 "점검" 절 |
| 문서 모양 보기, 미리보기, 옆 화면에 띄워줘 | `preview` | 아래 "미리보기" |

```bash
python3 scripts/hwpx_read.py text      "/경로/문서.hwpx"                  # 본문. 표는 제자리에 마크다운으로
python3 scripts/hwpx_read.py text      "/경로/문서.hwpx" --sections 1-3   # 여러 섹션 중 1~3번만 선택
python3 scripts/hwpx_read.py text      "/경로/문서.hwpx" --max-chars 10000 --start-char 10000  # 다음 1만 자
python3 scripts/hwpx_read.py tables    "/경로/문서.hwpx" --table 2        # 특정 표만
python3 scripts/hwpx_read.py tables    "/경로/문서.hwpx" --csv-dir /mnt/data/표  # 표마다 CSV(엑셀 호환) 저장
python3 scripts/hwpx_read.py structure "/경로/문서.hwpx"
python3 scripts/hwpx_read.py check     "/경로/문서.hwpx"                  # 표시된 심각도를 그대로 사용
python3 scripts/hwpx_read.py preview   "/경로/문서.hwpx" -o "/출력폴더/문서_미리보기.html"  # 문서 모양을 HTML로
```

- 모든 명령은 `--format json`으로 구조화된 결과를 낼 수 있다. 기본값은 사람이 읽기 좋은 마크다운이다.
- `preview`의 `file`과 `tables --csv-dir`의 `csv_files`에는 저장 폴더의 심볼릭 링크와 `..`를 순서대로 해석한 절대 경로가 나온다.
- `info`의 `warnings`를 먼저 확인한다. 섹션 선언 수(`secCnt`)가 실제와 다르거나 읽기 순서(`spine`)의 참조를 찾지 못하면 본문이 불완전할 수 있다. 확인된 차이와 읽은 범위를 알리고 누락 위치는 추측하지 않는다. 여러 섹션은 `text --sections 1-3`처럼 선택한다. 섹션 번호는 1부터 센다.
- 한 섹션이 길어도 `text --max-chars 10000`으로 나누어 읽을 수 있다. 생략 안내에 나온 `--start-char` 값으로 바꾸고 다른 옵션은 유지한다. 제목과 표 기호까지 포함한 마크다운에서 지정한 글자 수만큼 건너뛴다(기본 0). 끝까지 읽은 뒤 결론을 내린다. JSON은 `--max-chars`를 적용하지 않고 선택한 섹션을 모두 반환한다. `--start-char`는 마크다운 전용이다.
- `check`는 공문으로 보이지 않으면 오류를 주의로, 주의를 참고로 자동 조정한다. `PLACEHOLDER_LEFT`는 주의를 유지한다. 결과를 다시 낮추지 않는다. `--strict`는 기본 수준을 그대로 적용한다.
- 답변 형식과 판단 기준은 [references/analysis-playbook.md](references/analysis-playbook.md)를 읽고 따른다.
- 공문 표기 점검 결과를 해석할 때는 [references/gonmun-rules.md](references/gonmun-rules.md)를 참고한다.
- 출력에 이상한 점이 있으면(표가 비어 보임, 순서가 어색함) [references/hwpx-format.md](references/hwpx-format.md)를 참고한다.

### 미리보기

`preview`는 문서를 다시 읽어 용지·여백, 글꼴·크기·굵게·색, 표(병합·테두리·배경), 그림, 글상자, 머리말·꼬리말·각주를 HTML 파일 하나로 그린다. 스크립트가 없는 정적 페이지다.

- 사용자에게 보이는 출력 폴더에 저장한다. Claude는 `/mnt/user-data/outputs/`, ChatGPT는 `/mnt/data/`에 저장한다. 그 밖의 환경에서는 현재 폴더에 저장한다.
- 저장한 HTML 파일을 사용자에게 건넨다. 플랫폼이 HTML을 옆 화면에 보여 주면 그곳에서 보라고 안내한다. 그렇지 않으면 내려받아 브라우저로 열라고 안내한다.
- 머리말이나 꼬리말의 적용 범위가 여러 가지면 섹션 첫 쪽에 ‘홀수 쪽’, ‘짝수 쪽’, ‘양쪽’으로 구분해 한 번씩 보여 준다. 같은 범위에 여러 번 지정한 경우에는 처음 나온 내용을 표시한다.
- 그림이 빠지거나 머리말·꼬리말이 섹션 첫 쪽에만 표시될 수 있다. 저장 결과의 `images_skipped`와 `warnings`를 함께 전달한다. 용량 한도는 아래 표를 참고한다.
- 결과 파일이 10MB를 넘으면 `--no-images`로 다시 만든다. 이때 그림은 자리만 표시된다.
- **근사치**임을 함께 알린다. 문서에 직접 넣은 쪽 나눔만 반영하며, 자동 쪽 나눔은 반영하지 않는다. 한컴 전용 글꼴은 비슷한 글꼴로 대신 보이고, 그림 위에 떠 있는 글상자 같은 개체는 본문 흐름 속에 놓인다. 최종 모양은 한컴오피스에서 확인하라고 안내한다.

## 3. 출력 기호 읽는 법

- `[표 N]`, `[글상자 N]`, `[그림 imageN]`, `[각주 N]`, `[수식: …]`: 그 자리에 있는 개체다. `text`는 표를 바로 아래에 마크다운으로 펼쳐 보여 준다.
- 표 안의 `←`는 왼쪽 칸과, `↑`는 위 칸과 병합된 칸이다. 값은 병합의 시작 칸에만 있다.
- 위치 표기 `표 3 (2,1)`은 표 3의 2행 1열이다(1부터 셈). `섹션 2 · 본문`은 두 번째 구역의 본문이다.
- `^(…)`는 위첨자, `_(…)`는 아래첨자다. 예: `^(’24)18개소`는 "’24년 18개소"이고 "2418개소"가 아니다. 인용할 때는 `’24년 18개소`처럼 풀어 쓴다.
- "그 밖의 표 (각주·머리말·글상자 안)" 아래의 표도 문서 내용이다. 각주 줄의 `[표 N]`은 그 표를 가리킨다.
- `text --format json`에서는 본문 블록 외에 `other_textboxes`, `nested_tables`, `other_tables`도 읽는다. 표 번호와 섹션 번호는 1부터, 표의 `cells`·`merged_cells` 안의 `row`·`col`은 0부터 센다. 자세한 연결 방법은 [references/analysis-playbook.md](references/analysis-playbook.md)의 "JSON에서 개체 연결하기"를 참고한다.

## 4. 원칙

- **추출 결과에 있는 내용만 말한다.** 날짜·금액·인원·이름·전화번호는 원문 표기를 그대로 인용한다. 계산하거나 추론한 값에는 "계산함"이라고 밝힌다.
- 근거 위치(섹션, 표 번호, 행·열)를 함께 알려 주어 사용자가 원문에서 바로 찾을 수 있게 한다.
- 병합 칸을 해석할 때는 어떤 칸이 어떻게 합쳐졌는지 근거를 밝힌다.
- 그림 속 글자, 차트, 손글씨는 읽을 수 없다. 그런 부분이 있으면 "그림이라 내용 확인 불가"라고 알린다.
- `check`는 정규식으로 찾아낸 **후보** 목록이다. 문맥상 문제없는 항목(인용문, 표의 '단위: 천원' 등)은 걸러서 보고한다.
- 개인정보(주민등록번호, 연락처 등)가 보이면 꼭 필요한 경우에만 언급하고, 필요 이상으로 옮겨 적지 않는다.

## 5. 오류 대응

종료 코드 0은 성공, 1은 인수·저장 경로 오류, 2는 읽기 실패 또는 안전 한도 초과다. `--format json`으로 실패하면 `error`로 대응을 고르고 `message`의 구체적인 이유를 사용자에게 전한다.

| 오류 코드 | 다음 행동 |
|---|---|
| `bad_arguments`, `bad_sections`, `bad_table`, `bad_rule` | 옵션과 값을 고쳐 다시 실행한다. 섹션·표 번호는 `info`에서, 규칙 이름은 [공문 점검표](references/gonmun-rules.md)에서 확인한다. |
| `same_file`, `bad_output` | 원본과 다른 쓰기 가능한 출력 경로를 지정한다. |
| `not_found`, `empty_file` | 첨부 경로와 읽기 권한을 확인한다. 파일이 없거나 0바이트면 다시 요청한다. |
| `hwp_binary`, `not_hwpx`, `unsupported_compression` | 한글에서 표준 문서(*.hwpx)로 다시 저장한 사본을 요청한다. |
| `encrypted` | 사용자가 열람할 수 있는 보호 해제 사본을 요청한다. |
| `broken_zip`, `broken_xml`, `missing_part`, `no_sections`, `invalid_number` | 손상·본문 누락·잘못된 속성을 알리고 한글에서 정상적으로 열리는 원본이나 새 사본을 요청한다. |
| `unsafe_xml` | 허용되지 않는 선언이나 인코딩을 알리고 읽기를 중단한다. |
| `too_large`, `too_complex`, `too_deep`, `too_many_entries` | 병합 복제 한도면 `--fill-merged`를 빼고, HTML 크기 한도면 `--no-images`로 재시도한다. 입력 자체가 한도를 넘으면 분할 저장한 문서를 요청한다. |

### 안전 한도

| 대상 | 한도 |
|---|---|
| HWPX 파일과 ZIP 항목 | 300 MiB, 10,000개 |
| 압축 해제한 XML | 파트당 80 MiB(`META-INF/manifest.xml`은 1 MiB), 누적 400 MiB, 깊이 300단계 |
| XML 태그(`<` 개수) | 파트당 1,000,000개, 누적 2,000,000개 |
| 표 격자 | 표당 10,000행·256열까지 해석. 문서 합계 1,000,000칸으로, 표마다 행 수(최소 1)에 격자 칸 수와 병합 순회 칸 수 중 큰 값을 더한다. |
| `--fill-merged` | 선택한 표 전체에서 추가로 복제하는 글자 4,000,000자 |
| 미리보기 | 그림당 8 MiB, 삽입 그림 합계 25 MiB, 머리말·꼬리말 추가 복제분 4 MiB, HTML 전체 40 MiB |

XML 크기와 태그 수는 읽은 파트 이름별로 한 번씩 합산한다. 암호 여부를 확인할 때 읽는 `META-INF/manifest.xml`도 포함한다. `--sections`와 `--table`은 문서를 읽은 뒤 출력 범위를 고르므로 입력 전체에 적용되는 안전 한도는 그대로다.

이 스킬은 문서 **생성·편집·변환을 하지 않는다**. 양식 채우기 요청을 받았을 때 `hwpx-writer` 스킬이 설치되어 있으면 그 스킬을 쓰고, 없으면 읽기·분석만 지원한다고 알린다.
