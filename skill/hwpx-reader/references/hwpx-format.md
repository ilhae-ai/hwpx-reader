# HWPX 구조 요약 (읽기에 필요한 만큼)

HWPX는 한컴오피스 한글의 표준 문서 형식(OWPML, KS X 6101)이다. ZIP 압축 파일 안에 XML이 들어 있다.

## 패키지 구성

| 경로 | 내용 |
|---|---|
| `mimetype` | `application/hwp+zip` (압축하지 않은 첫 항목) |
| `version.xml` | 저장한 프로그램 버전 |
| `Contents/content.hpf` | 목록(manifest)과 읽기 순서(spine), 제목·작성자·작성일 같은 메타데이터 |
| `Contents/header.xml` | 글꼴, 글자모양(charPr), 문단모양(paraPr), 스타일, 테두리·배경 정의 |
| `Contents/section0.xml …` | 본문. 구역(섹션)마다 파일 하나 |
| `BinData/` | 그림 등 첨부 바이너리 |
| `Preview/PrvText.txt` | 한컴이 만든 앞부분 미리보기 텍스트 |
| `META-INF/manifest.xml` | 암호화 정보(있으면 암호·배포용 문서) |

섹션은 파일 이름 순서가 아니라 `content.hpf`의 spine 순서로 읽는다. 이름순으로 정렬하면 section10이 section2보다 앞에 오기 때문이다.

## 본문 요소 (`hp:` = paragraph 네임스페이스)

| 요소 | 의미 |
|---|---|
| `hp:p` | 문단. `paraPrIDRef`(문단모양)와 `styleIDRef`(스타일)를 참조 |
| `hp:run` | 같은 글자모양(`charPrIDRef`)을 가진 글자 묶음 |
| `hp:t` | 실제 글자. 안에 `hp:tab`, `hp:lineBreak` 같은 특수 문자가 섞일 수 있음 |
| `hp:tbl` > `hp:tr` > `hp:tc` | 표 > 행 > 칸. 칸 안의 `hp:subList`에 다시 문단이 들어감(표 안의 표 가능) |
| `hp:cellAddr` / `hp:cellSpan` | 칸의 위치(rowAddr, colAddr)와 병합 크기(rowSpan, colSpan) |
| `hp:pic` > `hc:img` | 그림. `binaryItemIDRef`가 BinData 항목을 가리킴 |
| `hp:rect` 등 > `hp:drawText` | 글상자(도형 안의 글) |
| `hp:ctrl` > `hp:header`/`hp:footer` | 머리말·꼬리말 |
| `hp:ctrl` > `hp:footNote`/`hp:endNote` | 각주·미주 |
| `hp:ctrl` > `hp:fieldBegin` | 필드. `type="CLICK_HERE"`는 누름틀(입력 안내 칸), `HYPERLINK`는 링크 |
| `hp:equation` > `hp:script` | 수식(한컴 수식 문법 텍스트) |
| `hp:secPr` > `hp:pagePr` | 용지 크기·방향·여백. 단위 HWPUNIT(1mm ≈ 283.46) |
| `hp:linesegarray` | 줄 배치 캐시. 내용과 무관하므로 무시 |

`pagePr landscape="WIDELY"`는 세로, `"NARROWLY"`는 가로 방향이다.

## 추출이 어색할 때 확인할 점

- **표가 비어 보임**: 칸 안에 그림만 있거나, 글이 글상자로 표 위에 얹혀 있는 경우다. `[그림 …]`, `[글상자 N]` 표시를 확인한다.
- **순서가 어색함**: 글상자·개체가 "글 앞으로" 배치되면 화면 위치와 XML 순서가 다를 수 있다. 문맥으로 순서를 재구성한다.
- **줄이 끊겨 보임**: 원문에서 줄을 맞추려고 문단을 나눈 경우다. 문장이 이어지면 이어서 읽는다.
- **글자 사이 공백**: 제목에서 `교 육 부`처럼 자간 대신 공백을 넣은 경우다. 붙여서 해석한다.
- **알 수 없는 기호(󰊱, 󰊲 등)**: 한컴 전용 기호 글꼴의 문자(유니코드 사설 영역)다. 보통 ❶❷ 같은 번호 기호이므로 앞뒤 문맥으로 순서를 읽고, 답변에는 1), 2)처럼 바꿔 쓴다.
