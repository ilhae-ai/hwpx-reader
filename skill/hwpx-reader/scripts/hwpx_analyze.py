"""양식·서식 구조 분석(structure)과 공문 표기 점검(check).

점검 규칙은 「2025 행정업무운영 편람」 표기법을 정리한 jkf87/hwpx-skill(MIT)의
문서·린트 규칙을 참고해 새로 작성했다. 정규식 기반이라 오탐이 있을 수 있으므로
결과는 '확인 권장' 목록으로 다룬다.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import List, Optional

from hwpx_core import Document, char_usage

# ---------------------------------------------------------------------------
# 공통
# ---------------------------------------------------------------------------

_MARKER = re.compile(r"\[(?:표|글상자|각주|미주) \d+\]|\[그림[^\[\]]*\]|\[수식: [^\[\]]*\]")


def strip_markers(text: str) -> str:
    return _MARKER.sub("", text)


def snippet(text: str, start: int, end: int, pad: int = 20) -> str:
    a, b = max(0, start - pad), min(len(text), end + pad)
    s = text[a:b].replace("\n", " ").replace("\t", " ")
    return ("…" if a > 0 else "") + s + ("…" if b < len(text) else "")


def where_label(section: int, where: str, multi_section: bool) -> str:
    base = "본문" if where == "body" else where
    return f"섹션 {section + 1} · {base}" if multi_section else base


# ---------------------------------------------------------------------------
# structure: 빈칸·자리표시·양식 필드·서식 통계
# ---------------------------------------------------------------------------

_PLACEHOLDERS = [
    ("자리표시(○○)", re.compile(r"○{2,}|[Xx]{3,}|△{2,}")),
    ("체크박스", re.compile(r"[□☐■☑✔]")),
    ("괄호 빈칸", re.compile(r"\(\s{2,}\)|（\s{2,}）")),
    ("밑줄 빈칸", re.compile(r"_{3,}")),
    ("날짜 빈칸", re.compile(r"년\s{2,}월\s{2,}일|(?<![\d\s])\s{2,}년\s+(?:\d{1,2}\s*)?월")),
    ("서명·날인", re.compile(r"\(\s*(?:인|서명|서명 또는 인)\s*\)|\(인\)")),
]


def _is_label(text: str) -> bool:
    t = strip_markers(text).strip()
    return 0 < len(t) <= 20 and not t.endswith((".", "다")) and not re.fullmatch(r"[\d,.\s%~∼-]+", t)


def _blanks(grid, mmap):
    """병합 칸은 원본 이름표를 이어받고, 빈칸은 왼쪽·위쪽 순으로 찾는다."""
    above = [""] * len(grid[0]) if grid else []
    prev = above[:]
    for r, row in enumerate(grid):
        left = ""
        current = []
        for c, text in enumerate(row):
            state = mmap[r][c]
            if state == "up":
                label = prev[c]
            elif state == "left":
                label = current[c - 1]
            else:
                label = strip_markers(text).strip()
            current.append(label)
            if label:
                left = above[c] = label
            elif state == "cell" and not text.strip() and (left or above[c]):
                yield r, c, left or above[c]
        prev = current


def structure(doc: Document, max_items: int = 200) -> dict:
    multi = len(doc.sections) > 1

    # 1) 표 안의 빈칸(채워 넣을 자리)
    empty_cells = []
    label_values = []
    for t in doc.tables:
        grid, mmap = t.grid(), t.merge_map()
        for r, c, label in _blanks(grid, mmap):
            if len(label) <= 40:
                empty_cells.append({"table": t.number, "row": r + 1, "col": c + 1,
                                    "label": label.replace("\n", " ")})
        # 첫 행이 전부 짧은 제목(열 머리글)인 데이터 표는 항목-값 쌍 추정에서 제외
        header_table = (len(grid) >= 3 and len(grid[0]) >= 3
                        and all(_is_label(x) for x, st in zip(grid[0], mmap[0]) if st == "cell"))
        for r, row in enumerate(grid):
            c = 0
            while c < len(row):
                text = row[c]
                if mmap[r][c] != "cell":
                    c += 1
                    continue
                if not header_table and _is_label(text):
                    k = c + 1  # 오른쪽의 다음 실제 칸
                    while k < len(row) and mmap[r][k] != "cell":
                        k += 1
                    value = strip_markers(row[k]).strip() if k < len(row) else ""
                    if value:
                        label_values.append({"table": t.number, "row": r + 1,
                                             "label": strip_markers(text).strip().replace("\n", " "),
                                             "value": value.replace("\n", " ")[:120]})
                        c = k + 1
                        continue
                c += 1

    # 2) 문장 속 자리표시·체크박스·서명란
    placeholders = []
    kind_counts: Counter = Counter()
    for p in doc.text_paragraphs():
        text = strip_markers(p.text)
        bullets = {m.end() - 1 for m in re.finditer(r"(?m)^[^\S\n]*[□■]", text)}
        for kind, rx in _PLACEHOLDERS:
            for m in rx.finditer(text):
                # 문단(또는 줄) 맨 앞의 □·■는 공문서 1단계 항목 기호이지 체크박스가 아니다
                if kind == "체크박스" and m.start() in bullets:
                    continue
                kind_counts[kind] += 1
                if len(placeholders) < max_items:
                    placeholders.append({"kind": kind, "where": where_label(p.section, p.where, multi),
                                         "context": snippet(text, m.start(), m.end())})

    # 3) 이름 붙은 양식 필드(셀 이름, 누름틀)
    named_cells = []
    for t in doc.tables:
        for c in t.cells:
            if c["name"]:
                named_cells.append({"table": t.number, "row": c["row"] + 1, "col": c["col"] + 1,
                                    "name": c["name"], "filled": bool(c["text"].strip())})  # 그림만 있어도 채워진 칸
    click_fields = [f for f in doc.fields if f["type"] == "CLICK_HERE"]
    hyperlinks = sum(1 for f in doc.fields if f["type"] == "HYPERLINK")

    # 4) 서식 통계
    usage = char_usage(doc)
    total_chars = sum(usage.values()) or 1
    by_style: Counter = Counter()
    for cp, n in usage.items():
        s = doc.char_style(cp)
        key = (s["font"], s["size_pt"], s["bold"])
        by_style[key] += n
    fonts = [{"font": f, "size_pt": size, "bold": bold, "share": f"{n * 100 / total_chars:.1f}%"}
             for (f, size, bold), n in by_style.most_common(10)]
    align_names = {"JUSTIFY": "양쪽 정렬", "LEFT": "왼쪽", "CENTER": "가운데", "RIGHT": "오른쪽",
                   "DISTRIBUTE": "배분", "DISTRIBUTE_SPACE": "나눔"}
    aligns: Counter = Counter()
    spacings: Counter = Counter()
    styles: Counter = Counter()
    for p in doc.body_paragraphs():
        if not p.text.strip():
            continue
        pp = doc.para_props.get(p.para_pr, {})
        aligns[align_names.get(pp.get("align", ""), pp.get("align", "") or "?")] += 1
        if pp.get("line_spacing"):
            spacings[pp["line_spacing"]] += 1
        styles[doc.styles.get(p.style, {}).get("name", p.style or "?")] += 1

    pages = []
    for s in doc.sections:
        if s["page"] and s["page"] not in pages:
            pages.append(s["page"])

    empty_body_runs = 0
    run = 0
    for p in doc.body_paragraphs():
        if not p.text.strip():
            run += 1
            if run == 3:
                empty_body_runs += 1
        else:
            run = 0

    return {
        "summary": {
            "empty_cells": len(empty_cells),
            "placeholders": dict(kind_counts),
            "named_cells": len(named_cells),
            "click_here_fields": len(click_fields),
            "label_value_pairs": len(label_values),
        },
        "empty_cells": empty_cells[:max_items],
        "placeholders": placeholders,
        "named_cells": named_cells[:max_items],
        "click_here_fields": click_fields[:max_items],
        "label_value_pairs": label_values[:max_items],
        "formatting": {
            "page_setup": pages,
            "fonts_by_share": fonts,
            "paragraph_align": dict(aligns.most_common()),
            "line_spacing": dict(spacings.most_common(5)),
            "named_styles": dict(styles.most_common(10)),
            "fonts_declared": sorted(set(doc.fonts.get("HANGUL", {}).values())),
        },
        "objects": {
            "tables": len(doc.tables),
            "nested_tables": sum(1 for t in doc.tables if t.parent),
            "images_placed": len(doc.images),
            "image_files": [{"id": b["id"], "file": b["href"], "type": b["media_type"], "bytes": b.get("bytes")}
                            for b in doc.bin_items],
            "textboxes": len(doc.textboxes),
            "equations": len(doc.equations),
            "footnotes": sum(1 for n in doc.notes if n["kind"] == "각주"),
            "endnotes": sum(1 for n in doc.notes if n["kind"] == "미주"),
            "headers_footers": [{"kind": h["kind"], "section": h["section"] + 1, "text": h["text"]}
                                for h in doc.headers if h["text"]],
            "hyperlinks": hyperlinks,
            "empty_paragraph_runs_3plus": empty_body_runs,
        },
    }


# ---------------------------------------------------------------------------
# check: 공문 표기 점검
# ---------------------------------------------------------------------------

_YEAR = r"(?:19|20)\d{2}"
RULES = [
    # (code, severity, pattern, message, suggestion)
    ("DATE_NO_SPACE", "error", rf"(?<![\d.]){_YEAR}\.(?:\d{{1,2}}\.(?:\s*\d{{1,2}}\.?)?|\s+\d{{1,2}}\.\d{{1,2}}\.?)(?!\d)",
     "날짜는 온점 뒤를 한 칸씩 띄운다", "2025. 1. 6."),
    ("DATE_ZERO_PAD", "error", rf"{_YEAR}\.\s*0\d\.|{_YEAR}\.\s*\d{{1,2}}\.\s*0\d\.",
     "월·일 앞에 0을 붙이지 않는다", "2025. 1. 6. (2025. 01. 06. ✕)"),
    ("DATE_2DIGIT_YEAR", "error", r"[’'‘]\d{2}\.\s*\d{1,2}\.",
     "연도는 네 자리로 쓴다", "2025. 1. 6. ('25. 1. 6. ✕)"),
    ("DATE_NO_END_DOT", "warning", rf"{_YEAR}\.\s\d{{1,2}}\.\s\d{{1,2}}(?![\d.])",
     "날짜의 '일' 다음에도 마침표를 찍는다", "2025. 1. 6.(월)"),
    ("DATE_KOREAN", "info", rf"{_YEAR}\s*년\s*\d{{1,2}}\s*월\s*\d{{1,2}}\s*일",
     "공문 본문에서는 연·월·일 글자 대신 온점 표기를 권장한다", "2025. 1. 6."),
    ("TIME_AMPM", "error", r"(?:오전|오후)\s*\d{1,2}\s*(?:시(?!간)|:\s*[0-5]\d(?!\d))",
     "시각은 24시각제 숫자로 쓴다(오전·오후 ✕)", "09:00, 15:30"),
    ("TIME_COLON_SPACE", "error", r"(?<![\d.])\d{1,2}\s+:\s*\d{2}(?!\d)|(?<![\d.])\d{1,2}:\s+\d{2}(?!\d)",
     "시와 분 사이 쌍점은 붙여 쓴다", "13:20"),
    ("TIME_NO_ZERO", "warning", r"(?<![\d:.])\d:[0-5]\d(?![\d:])",
     "10 미만의 시에는 0을 붙인다", "09:00"),
    ("MONEY_CHEONWON", "warning", r"(?<!\d)(?<!\d,)\d+(?:,\d{3})*\s*천\s*원",
     "금액은 '천원'으로 줄이지 않고 숫자로 쓴다(표의 '단위: 천원'은 예외)", "345,000원"),
    ("MONEY_WON_SPACE", "warning",
     r"(?<!\d)(?<!\d,)\d+(?:,\d{3})*\s+원"
     r"(?=(?:(?:씩|뿐|정도|가량)?(?:입니다|이다|이며|이고|이나|이라도|이면|인데|이므로|이지만|이었습니다|임(?:을|에도)?)|"
     r"(?:으로부터|으로서|으로써|으로|부터|까지|에서|에다가?|보다|씩|정도|가량|만큼|마다|당|뿐|밖에)[은는을의도만]?|"
     r"[은을이의에과도만])?(?![가-힣]))",
     "숫자와 '원'은 붙여 쓴다", "113,560원"),
    ("BUNIM_COLON", "error", r"붙\s*임\s*:",
     "'붙임' 다음에 쌍점을 쓰지 않고 두 칸 띄운다", "붙임  계획서 1부.  끝."),
    ("BUNIM_SPACE", "warning",
     r"(?m)^[ \t]*붙[ \t]*임 (?=[^\s:：])(?=\d+\.|[^\n]*(?:\d{1,4} *(?:부|매|건)|끝\.)|[^.\n]+$)",
     "'붙임' 다음은 두 칸 띄운다", "붙임  계획서 1부.  끝."),
    ("RANGE_KKAJI", "warning", r"[∼~〜][^\n]{0,15}?까지",
     "물결표(∼)와 '까지'를 함께 쓰지 않는다", "2. 20.∼2. 24."),
    ("FOREIGN_FIRST", "info", r"\b[A-Z]{2,6}\s*\([가-힣]",
     "한글을 먼저 쓰고 외국 문자는 괄호 안에 쓴다", "업무 협약(MOU)"),
    ("COLON_SPACE_BEFORE", "warning", r"[가-힣A-Za-z)]\s+:\s",
     "쌍점은 앞말에 붙여 쓴다", "일시: 2025. 1. 6."),
    ("PLACEHOLDER_LEFT", "warning", r"○{2,}|[Xx]{3,}|△{2,}",
     "작성되지 않은 자리표시가 남아 있다", "실제 값으로 바꾸거나 삭제"),
]
RULE_CODES = {rule[0] for rule in RULES} | {"END_MARK_MISSING", "BUNIM_SINGLE_NUMBER"}
_RATIO = re.compile(r"(?:비율|축척|배율|경쟁률)(?:은|는|이|가|을|를|로|도)?\s*[:：]?\s*$")
_UNIT = re.compile(r"단위\s*[:：]\s*$")
# '단원 4 원의 성질'처럼 작은 수가 문항 번호일 수 있어 '원의' 뒤에 금액 근거를 찾는다.
_AMBIGUOUS_WON = re.compile(r"\d{1,3}\s+원의(?!\s*(?:예산|금액|비용|경비|지원금|보조금|수당|요금|"
                            r"수수료|할인|혜택|차액|잔액|이자|세금|수익|손실|가치|현금|동전|지폐))")
_COMPILED = [(c, s, re.compile(p), m, g) for c, s, p, m, g in RULES]


def looks_like_gonmun(doc: Document) -> bool:
    lines = [strip_markers(p.text).strip() for p in doc.text_paragraphs() if p.text.strip()]
    joined = "\n".join(line.strip() for t in lines for line in t.splitlines())
    score = 0
    score += bool(re.search(r"(^|\n)수\s*신\b", joined))
    score += bool(re.search(r"(^|\n)제\s*목\b", joined))
    score += bool(re.search(r"(^|\n)(시\s*행|접\s*수|기\s*안\s*자|결\s*재)", joined))
    score += bool(re.search(r"(^|\n)붙\s*임\b", joined))
    score += bool(re.search(r"(?:^|\s)끝\.$", joined.rstrip()))
    return score >= 2


_DOWNGRADE = {"error": "warning", "warning": "info", "info": "info"}

# 종결 뒤에 오는 발신 명의와 수신처·결재·시행·연락처 항목을 구분한다.
_SENDER = re.compile(r"[가-힣A-Za-z0-9○〇△·]{1,60}(?:학교장|총장|시장|군수|구청장|도지사|교육감|교육장|"
                     r"장관|청장|원장|기관장|위원장|이사장|센터장|관장|회장|대표이사|교장)(?:\(직인(?:생략)?\))?")
_RECIPIENT = re.compile(r"수\s*신\s*[자처](?=$|[\s:：(])")
_TRAILER = re.compile(r"(?:발\s*신(?:\s*명의|자)?|기\s*안자?|검\s*토자?|결\s*재자?|전\s*결|대\s*결|협\s*조자?|"
                      r"주\s*소|전\s*화(?:번호)?|전송|팩스(?:번호)?|FAX|전자\s*우편|이메일|E-?mail|우편번호|우(?=\s*\d{5})|"
                      r"홈페이지|누리집|공개\s*(?:구분|여부)|비공개|부분공개|공개)(?=$|[\s:：(/·\d])", re.I)
_APPROVER = re.compile(r"(?:주무관|담당자?|사무관|서기관|장학사|장학관|교사|교감|교장|행정실장|팀장|"
                       r"계장|과장|실장|부장|국장|원장|기관장|교육장|교육감|센터장|본부장)(?=$|[\s:：(])")
_DISPATCH = re.compile(r"(?:시\s*행|접\s*수)\s*[:：]?\s*")
_DOC_REF = re.compile(r"(?:[가-힣A-Za-z○][가-힣A-Za-z0-9○·]*-\d+|"
                      r"[(（]\s*\d{2,4}[./-]\s*\d{1,2}[./-]\s*\d{1,2}\.?\s*(?:\([월화수목금토일]\))?[)）])")
_END_MARK = re.compile(r"(?:^|\s)끝\s*\.$|이하 빈칸")


def _is_trailer(line: str, table_label: bool = False) -> bool:
    if line.endswith(("다.", "요.", "시오.")):
        return False
    m = _DISPATCH.match(line)
    if m:
        # '접수 기간', '시행 일정' 등은 본문이다. 번호·괄호 날짜는 항목 바로 뒤에서 확인한다.
        return (table_label and m.end() == len(line)) or bool(_DOC_REF.match(line, m.end()))
    if _TRAILER.match(line) or _RECIPIENT.match(line):
        return True
    m = _APPROVER.match(line)
    if m:
        if table_label and m.end() == len(line):
            return True
        if re.match(r"[\s:：]+[가-힣○]{2,5}(?:\s|$)", line[m.end():]):
            return True
    return len(line) <= 150 and bool(_SENDER.fullmatch("".join(line.split())))


def _table_tail(table):
    rows = table.grid()
    for i in reversed(range(len(rows))):
        cells = [strip_markers(text).strip() for text in rows[i] if text.strip()]
        if not cells:
            continue
        # 본문 표의 마지막 칸에 직접 쓴 종결 표시가 이름표보다 우선한다.
        if _END_MARK.search(cells[-1]):
            yield cells[-1]
            return
        if _RECIPIENT.match(cells[0]):
            yield cells[0]
            continue
        if _is_trailer(cells[0], table_label=True):
            continue
        # 기안·검토·결재처럼 이름표를 위 행에 나란히 둔 표도 있다.
        if i and len(cells) > 1 and not _DISPATCH.match(cells[0]):
            above = [v.strip() for v in rows[i - 1] if v.strip()]
            if len(above) == len(cells) and all(_is_trailer(v, table_label=True) for v in above):
                continue
        yield from reversed(cells)


def _body_tail(doc: Document):
    """본문을 뒤에서부터 읽되 본문 표는 문단 안의 실제 위치에서 펼친다."""
    for p in reversed(doc.body_paragraphs()):
        end = len(p.text)
        for kind, number in reversed(p.objects):
            if kind != "table":
                continue
            marker = f"[표 {number}]"
            pos = p.text.rfind(marker, 0, end)
            if pos < 0:
                continue
            yield p.text[pos + len(marker):end]
            yield from _table_tail(doc.tables[number - 1])
            end = pos
        yield p.text[:end]


def _has_end_mark(doc: Document) -> bool:
    # 수신자 목록이 여러 줄이면 역순으로 읽을 때 이름표가 나중에 나온다.
    pending_list = False
    for text in _body_tail(doc):
        for raw in reversed(strip_markers(text).splitlines()):
            line = raw.strip()
            if not line:
                continue
            if _END_MARK.search(line):
                return not pending_list
            if _RECIPIENT.match(line):
                pending_list = False
                continue
            if _is_trailer(line):
                continue
            if len(line) <= 300 and not _DISPATCH.match(line) and not line.endswith((".", "!", "?")):
                pending_list = True
                continue
            return False
    return False


def check(doc: Document, rules: Optional[List[str]] = None, max_findings: int = 300, strict: bool = False) -> dict:
    """strict=False이고 공문으로 보이지 않으면 표기 규칙의 심각도를 한 단계 낮춘다
    (보고서·보도자료는 '24.12. 같은 약식 표기를 관행적으로 쓰기 때문)."""
    multi = len(doc.sections) > 1
    gonmun = looks_like_gonmun(doc)
    soften = not (gonmun or strict)
    findings = []
    counts = Counter()
    by_rule = Counter()
    for p in doc.text_paragraphs():
        text = strip_markers(p.text)
        if not text.strip():
            continue
        for code, sev, rx, msg, sug in _COMPILED:
            if rules and code not in rules:
                continue
            for m in rx.finditer(text):
                if code in ("TIME_NO_ZERO", "TIME_COLON_SPACE"):
                    prefix = text[max(0, m.start() - 32):m.start()]
                    if _RATIO.search(prefix) or re.match(r",\d{3}", text[m.end():m.end() + 4]):
                        continue
                if code.startswith("MONEY_") and _UNIT.search(text[max(0, m.start() - 24):m.start()]):
                    continue
                if code == "MONEY_WON_SPACE" and _AMBIGUOUS_WON.match(text, m.start()):
                    continue
                level = _DOWNGRADE[sev] if soften and code != "PLACEHOLDER_LEFT" else sev
                counts[level] += 1
                by_rule[code] += 1
                if len(findings) >= max_findings:
                    continue
                findings.append({
                    "rule": code, "severity": level, "where": where_label(p.section, p.where, multi),
                    "match": m.group(0).strip(), "context": snippet(text, m.start(), m.end()),
                    "message": msg, "suggest": sug,
                })

    doc_level = []
    if gonmun:
        # 각주·머리말과 본문 중간의 '복도 끝.'은 문서 종결 표시가 아니다.
        lines = [line.strip() for p in doc.body_paragraphs() for line in strip_markers(p.text).splitlines()
                 if line.strip()]
        if not _has_end_mark(doc):
            doc_level.append({"rule": "END_MARK_MISSING", "severity": "warning", "where": "문서 전체",
                              "match": "", "context": "",
                              "message": "본문(또는 붙임) 끝에 '끝.' 표시가 없다",
                              "suggest": "마지막 글자 뒤 두 칸 띄우고 '끝.'"})
        start = next((i for i, line in enumerate(lines) if re.match(r"붙\s*임\s+1\.(?!\d)", line)), None)
        if start is not None:
            if not any(re.match(r"2\.\s", line) for line in lines[start + 1:]):
                first = lines[start]
                doc_level.append({"rule": "BUNIM_SINGLE_NUMBER", "severity": "info", "where": "붙임",
                                  "match": first[:40], "context": first[:80],
                                  "message": "첨부물이 하나면 번호 '1.'을 붙이지 않는다",
                                  "suggest": "붙임  계획서 1부.  끝."})

    doc_level = [f for f in doc_level if not rules or f["rule"] in rules]
    counts.update(f["severity"] for f in doc_level)
    by_rule.update(f["rule"] for f in doc_level)
    total = sum(counts.values())
    all_findings = doc_level + findings
    return {
        "looks_like_gonmun": gonmun,
        "standard": "공문 기준(엄격)" if not soften else "공문 기준 참고용(심각도 한 단계 낮춤)",
        "summary": {"total": total, "error": counts.get("error", 0),
                    "warning": counts.get("warning", 0), "info": counts.get("info", 0),
                    "by_rule": dict(by_rule.most_common())},
        "findings": all_findings[:max_findings],
        "truncated": total > max_findings,
        "note": "정규식 기반 자동 점검이라 오탐이 있을 수 있다. 문맥을 보고 최종 판단한다.",
    }
