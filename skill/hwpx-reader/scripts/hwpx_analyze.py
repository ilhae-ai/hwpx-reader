"""양식·서식 구조 분석(structure)과 공문 표기 점검(check).

점검 규칙은 「2025 행정업무운영 편람」 표기법을 정리한 jkf87/hwpx-skill(MIT)의
문서·린트 규칙을 참고해 새로 작성했다. 정규식 기반이라 오탐이 있을 수 있으므로
결과는 '확인 권장' 목록으로 다룬다.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import List, Optional

from hwpx_core import Document, Table, char_usage

# ---------------------------------------------------------------------------
# 공통
# ---------------------------------------------------------------------------

_MARKER = re.compile(r"\[(?:표|글상자|각주|미주) \d+\]|\[그림[^\]]*\]|\[수식: [^\]]*\]")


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
    ("날짜 빈칸", re.compile(r"년\s{2,}월\s{2,}일|(?<!\d)\s{2,}년\s+\d{0,2}\s*월")),
    ("서명·날인", re.compile(r"\(\s*(?:인|서명|서명 또는 인)\s*\)|\(인\)")),
]


def _is_label(text: str) -> bool:
    t = strip_markers(text).strip()
    return 0 < len(t) <= 20 and not t.endswith((".", "다")) and not re.fullmatch(r"[\d,.\s%~∼-]+", t)


def _cell_label(table: Table, grid, mmap, row: int, col: int) -> str:
    """빈칸의 이름표: 같은 행 왼쪽에서 가장 가까운 글자 칸, 없으면 같은 열 위쪽."""
    for k in range(col - 1, -1, -1):
        if mmap[row][k] == "cell" and strip_markers(grid[row][k]).strip():
            return strip_markers(grid[row][k]).strip()
    for r in range(row - 1, -1, -1):
        if mmap[r][col] == "cell" and strip_markers(grid[r][col]).strip():
            return strip_markers(grid[r][col]).strip()
    return ""


def structure(doc: Document, max_items: int = 200) -> dict:
    multi = len(doc.sections) > 1

    # 1) 표 안의 빈칸(채워 넣을 자리)
    empty_cells = []
    label_values = []
    for t in doc.tables:
        grid, mmap = t.grid(), t.merge_map()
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
                if not text.strip():
                    label = _cell_label(t, grid, mmap, r, c)
                    if label and len(label) <= 40:
                        empty_cells.append({"table": t.number, "row": r + 1, "col": c + 1,
                                            "label": label.replace("\n", " ")})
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
    for p in doc.paragraphs:
        text = strip_markers(p.text)
        for kind, rx in _PLACEHOLDERS:
            for m in rx.finditer(text):
                # 문단(또는 줄) 맨 앞의 □·■는 공문서 1단계 항목 기호이지 체크박스가 아니다
                if kind == "체크박스" and not text[:m.start()].split("\n")[-1].strip():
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
    ("DATE_NO_SPACE", "error", rf"(?<![\d.]){_YEAR}\.\d{{1,2}}\.(?:\d{{1,2}}\.?)?(?!\d)",
     "날짜는 온점 뒤를 한 칸씩 띄운다", "2025. 1. 6."),
    ("DATE_ZERO_PAD", "error", rf"{_YEAR}\.\s*0\d\.|{_YEAR}\.\s*\d{{1,2}}\.\s*0\d\.",
     "월·일 앞에 0을 붙이지 않는다", "2025. 1. 6. (2025. 01. 06. ✕)"),
    ("DATE_2DIGIT_YEAR", "error", r"[’'‘]\d{2}\.\s*\d{1,2}\.",
     "연도는 네 자리로 쓴다", "2025. 1. 6. ('25. 1. 6. ✕)"),
    ("DATE_NO_END_DOT", "warning", rf"{_YEAR}\.\s\d{{1,2}}\.\s\d{{1,2}}(?![\d.])",
     "날짜의 '일' 다음에도 마침표를 찍는다", "2025. 1. 6.(월)"),
    ("DATE_KOREAN", "info", rf"{_YEAR}\s*년\s*\d{{1,2}}\s*월\s*\d{{1,2}}\s*일",
     "공문 본문에서는 연·월·일 글자 대신 온점 표기를 권장한다", "2025. 1. 6."),
    ("TIME_AMPM", "error", r"(?:오전|오후)\s*\d{1,2}\s*시",
     "시각은 24시각제 숫자로 쓴다(오전·오후 ✕)", "09:00, 15:30"),
    ("TIME_COLON_SPACE", "error", r"(?<![\d.])\d{1,2}\s+:\s*\d{2}(?!\d)|(?<![\d.])\d{1,2}:\s+\d{2}(?!\d)",
     "시와 분 사이 쌍점은 붙여 쓴다", "13:20"),
    ("TIME_NO_ZERO", "warning", r"(?<![\d:.])(?<!비율\s)(?<!축척\s)(?<!비율)(?<!축척)\d:\d{2}(?![\d:,])",
     "10 미만의 시에는 0을 붙인다", "09:00"),
    ("MONEY_CHEONWON", "warning", r"\d[\d,]*\s*천\s*원",
     "금액은 '천원'으로 줄이지 않고 숫자로 쓴다(표의 '단위: 천원'은 예외)", "345,000원"),
    ("MONEY_WON_SPACE", "warning", r"\d[\d,]*\s+원(?![가-힣])",
     "숫자와 '원'은 붙여 쓴다", "113,560원"),
    ("BUNIM_COLON", "error", r"붙\s*임\s*:",
     "'붙임' 다음에 쌍점을 쓰지 않고 두 칸 띄운다", "붙임  계획서 1부.  끝."),
    ("RANGE_KKAJI", "warning", r"[∼~〜][^\n]{0,15}?까지",
     "물결표(∼)와 '까지'를 함께 쓰지 않는다", "2. 20.∼2. 24."),
    ("FOREIGN_FIRST", "info", r"\b[A-Z]{2,6}\s*\([가-힣]",
     "한글을 먼저 쓰고 외국 문자는 괄호 안에 쓴다", "업무 협약(MOU)"),
    ("COLON_SPACE_BEFORE", "warning", r"[가-힣A-Za-z)]\s+:\s",
     "쌍점은 앞말에 붙여 쓴다", "일시: 2025. 1. 6."),
    ("PLACEHOLDER_LEFT", "warning", r"○{2,}|[Xx]{3,}|△{2,}",
     "작성되지 않은 자리표시가 남아 있다", "실제 값으로 바꾸거나 삭제"),
]
_COMPILED = [(c, s, re.compile(p), m, g) for c, s, p, m, g in RULES]


def looks_like_gonmun(doc: Document) -> bool:
    lines = [strip_markers(p.text).strip() for p in doc.paragraphs if p.text.strip()]
    joined = "\n".join(lines)
    score = 0
    score += bool(re.search(r"(^|\n)\s*수\s*신\b", joined))
    score += bool(re.search(r"(^|\n)\s*제\s*목\b", joined))
    score += bool(re.search(r"(^|\n)\s*(시\s*행|접\s*수|기\s*안\s*자|결\s*재)", joined))
    score += bool(re.search(r"(^|\n)\s*붙\s*임\b", joined))
    score += bool(re.search(r"끝\.\s*$", joined, re.M))
    return score >= 2


_DOWNGRADE = {"error": "warning", "warning": "info", "info": "info"}


def check(doc: Document, rules: Optional[List[str]] = None, max_findings: int = 300, strict: bool = False) -> dict:
    """strict=False이고 공문으로 보이지 않으면 표기 규칙의 심각도를 한 단계 낮춘다
    (보고서·보도자료는 '24.12. 같은 약식 표기를 관행적으로 쓰기 때문)."""
    multi = len(doc.sections) > 1
    gonmun = looks_like_gonmun(doc)
    soften = not (gonmun or strict)
    findings = []
    seen = set()
    for idx, p in enumerate(doc.paragraphs):
        text = strip_markers(p.text)
        if not text.strip():
            continue
        for code, sev, rx, msg, sug in _COMPILED:
            if rules and code not in rules:
                continue
            for m in rx.finditer(text):
                if code == "MONEY_CHEONWON" and "단위" in text:
                    continue
                key = (idx, code, m.group(0))
                if key in seen:
                    continue
                seen.add(key)
                findings.append({
                    "rule": code,
                    "severity": _DOWNGRADE[sev] if soften and code != "PLACEHOLDER_LEFT" else sev, "where": where_label(p.section, p.where, multi),
                    "match": m.group(0).strip(), "context": snippet(text, m.start(), m.end()),
                    "message": msg, "suggest": sug,
                })

    doc_level = []
    if gonmun:
        body_text = "\n".join(strip_markers(p.text) for p in doc.paragraphs)
        if not re.search(r"끝\s*\.", body_text) and "이하 빈칸" not in body_text:
            doc_level.append({"rule": "END_MARK_MISSING", "severity": "warning", "where": "문서 전체",
                              "match": "", "context": "",
                              "message": "본문(또는 붙임) 끝에 '끝.' 표시가 없다",
                              "suggest": "마지막 글자 뒤 두 칸 띄우고 '끝.'"})
        texts = [strip_markers(p.text) for p in doc.paragraphs]
        start = next((i for i, t in enumerate(texts) if re.match(r"\s*붙\s*임\s+1\.", t)), None)
        if start is not None:
            window = "\n".join(texts[start:start + 4])
            if not re.search(r"(^|\s)2\.\s", window):
                first = texts[start].strip()
                doc_level.append({"rule": "BUNIM_SINGLE_NUMBER", "severity": "info", "where": "붙임",
                                  "match": first[:40], "context": first[:80],
                                  "message": "첨부물이 하나면 번호 '1.'을 붙이지 않는다",
                                  "suggest": "붙임  계획서 1부.  끝."})

    all_findings = doc_level + findings
    counts = Counter(f["severity"] for f in all_findings)
    by_rule = Counter(f["rule"] for f in all_findings)
    return {
        "looks_like_gonmun": gonmun,
        "standard": "공문 기준(엄격)" if not soften else "공문 기준 참고용(심각도 한 단계 낮춤)",
        "summary": {"total": len(all_findings), "error": counts.get("error", 0),
                    "warning": counts.get("warning", 0), "info": counts.get("info", 0),
                    "by_rule": dict(by_rule.most_common())},
        "findings": all_findings[:max_findings],
        "truncated": len(all_findings) > max_findings,
        "note": "정규식 기반 자동 점검이라 오탐이 있을 수 있다. 문맥을 보고 최종 판단한다.",
    }
