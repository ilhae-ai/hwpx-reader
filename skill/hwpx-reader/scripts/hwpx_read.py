#!/usr/bin/env python3
"""HWPX 읽기·분석 CLI (표준 라이브러리만 사용).

사용법:
    python3 hwpx_read.py info      문서.hwpx            # 파일 점검·개요 (항상 먼저)
    python3 hwpx_read.py text      문서.hwpx            # 본문(표는 마크다운으로 제자리에)
    python3 hwpx_read.py tables    문서.hwpx            # 모든 표를 행·열 격자로
    python3 hwpx_read.py structure 문서.hwpx            # 빈칸·양식 필드·서식 통계
    python3 hwpx_read.py check     문서.hwpx            # 공문 표기 점검
    python3 hwpx_read.py preview   문서.hwpx -o 미리보기.html  # 문서 모양을 HTML로 저장

공통 옵션: --format md|json (기본 md)
종료 코드: 0 정상, 2 읽기 실패(안내 메시지 출력), 1 사용법 오류
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import unicodedata
from typing import List, Optional, Set

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from hwpx_core import (  # noqa: E402
    MAX_FILL_CHARS, Document, HwpxError, Table, load, meaningful_title, text_char_count, use_utf8_output,
)
import hwpx_analyze  # noqa: E402
import hwpx_preview  # noqa: E402

MERGE_LEGEND = "(← 왼쪽 칸과 병합됨, ↑ 위 칸과 병합됨)"


# ---------------------------------------------------------------------------
# 출력 도우미
# ---------------------------------------------------------------------------

def csv_safe(value: str) -> str:
    """엑셀이 수식으로 실행하지 않게, =·+·-·@·탭으로 시작하는 칸 앞에 '를 붙인다.
    숫자(-3.5%, +5)와 '-' 한 글자(해당 없음)는 수식이 아니므로 그대로 둔다."""
    if not value or re.fullmatch(r"[-+]?\d[\d,]*(\.\d+)?%?|-", value):
        return value
    start = 0
    while start < len(value) and (value[start].isspace() or unicodedata.category(value[start]) in ("Cc", "Cf")):
        start += 1
    if value.startswith(("\t", "\r")) or value.startswith(("=", "+", "-", "@"), start):
        return "'" + value
    return value


def emit(text: str):
    sys.stdout.write(text if text.endswith("\n") else text + "\n")


def emit_json(obj):
    emit(json.dumps(obj, ensure_ascii=False, indent=2))


def md_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\r", "").replace("\n", "<br>").strip()


class UsageError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise UsageError("bad_arguments", f"명령이나 옵션을 확인해 주세요 ({message}).")


def _number(value):
    if not re.fullmatch(r"[0-9]{1,18}", value):
        raise argparse.ArgumentTypeError("0 이상의 정수를 입력해 주세요.")
    return int(value)


def parse_sections(spec: Optional[str], total: int) -> Optional[Set[int]]:
    """'1-3,5' (1부터) -> {0,1,2,4}. 끝 번호만 문서 범위로 줄인다."""
    if spec is None:
        return None
    chosen: Set[int] = set()
    for part in spec.split(","):
        m = re.fullmatch(r"([0-9]{1,18})(?:\s*-\s*([0-9]{0,18}))?", part.strip())
        if m:
            lo = int(m.group(1))
            hi = lo if m.group(2) is None else int(m.group(2) or total)
            if 1 <= lo <= total and lo <= hi:
                chosen.update(range(lo - 1, min(hi, total)))
                continue
        raise UsageError("bad_sections", f"--sections 범위를 확인해 주세요. 이 문서는 1~{total}번입니다 (입력: {part}).")
    return chosen


def _check_output(source, path):
    if not path or (os.path.exists(path) and not os.path.isfile(path)):
        raise UsageError("bad_output", f"저장할 파일 경로를 확인해 주세요 ({path}).")
    if os.path.exists(path) and os.path.samefile(source, path):
        raise UsageError("same_file", "입력 원본과 같은 파일에는 저장할 수 없습니다. 다른 경로를 지정해 주세요.")


def _output_file(source, path, **kwargs):
    # 사전 검사 뒤 링크가 바뀌어도 열린 파일을 확인하기 전에는 절대 비우지 않는다.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o666)
    try:
        if os.path.samestat(os.stat(source), os.fstat(fd)):
            raise UsageError("same_file", "입력 원본과 같은 파일에는 저장할 수 없습니다. 다른 경로를 지정해 주세요.")
        os.ftruncate(fd, 0)
        return os.fdopen(fd, "w", **kwargs)
    except Exception:
        os.close(fd)
        raise


# ---------------------------------------------------------------------------
# 표 렌더링
# ---------------------------------------------------------------------------

def table_title(t: Table) -> str:
    rows, cols = t.dimensions()
    extra = []
    if t.merged_cells:
        extra.append(f"병합 칸 {len(t.merged_cells)}개")
    if t.parent:
        extra.append(f"표 {t.parent} 안의 중첩 표")
    elif t.location != "body":
        extra.append(f"위치: {t.location}")
    if t.caption:
        extra.append(f"캡션: {t.caption}")
    tail = f" — {', '.join(extra)}" if extra else ""
    return f"**[표 {t.number}]** {rows}행 × {cols}열{tail}"


def table_md(t: Table) -> str:
    grid, mmap = t.grid(), t.merge_map()
    if not grid or not grid[0]:
        return f"{table_title(t)}\n(빈 표)"
    if len(grid) == 1 and len(grid[0]) == 1:
        body = grid[0][0].strip()
        return f"{table_title(t)}\n> " + (body.replace("\n", "\n> ") if body else "(빈 칸)")
    lines = [table_title(t)]
    rendered = []
    for r, row in enumerate(grid):
        cells = []
        for c, text in enumerate(row):
            state = mmap[r][c]
            cells.append("←" if state == "left" else "↑" if state == "up" else md_cell(text))
        rendered.append("| " + " | ".join(cells) + " |")
    lines.append(rendered[0])
    lines.append("|" + "|".join([" --- "] * len(grid[0])) + "|")
    lines.extend(rendered[1:])
    if t.merged_cells:
        lines.append(MERGE_LEGEND)
    return "\n".join(lines)


def children_of(doc: Document, location_prefix: str) -> List[Table]:
    # 칸과 캡션 모두 같은 상위 표에 속한다. 글상자 안의 표는 위치로 찾는다.
    if location_prefix.startswith("표 "):
        parent = int(location_prefix[2:])
        return [t for t in doc.tables if t.parent == parent]
    return [t for t in doc.tables if t.location == location_prefix]


def render_table_tree(doc: Document, t: Table, out: List[str], done: Set[int]):
    if t.number in done:
        return
    done.add(t.number)
    out.append(table_md(t))
    out.append("")
    for child in children_of(doc, f"표 {t.number}"):
        render_table_tree(doc, child, out, done)


# ---------------------------------------------------------------------------
# info
# ---------------------------------------------------------------------------

def cmd_info(doc: Document, args) -> int:
    body = doc.body_paragraphs()
    data = {
        "file": os.path.basename(doc.path),
        "ok": True,
        "format": "HWPX (OWPML)",
        "app_version": doc.version.get("appVersion", ""),
        "meta": {k: v for k, v in doc.meta.items() if k in ("title", "creator", "lastsaveby", "CreatedDate",
                                                             "ModifiedDate", "subject", "keyword")},
        "sections": len(doc.sections),
        "page_setup": doc.sections[0]["page"] if doc.sections else None,
        "counts": {
            "body_paragraphs": sum(1 for p in body if p.text.strip()),
            "all_paragraphs": sum(1 for p in doc.paragraphs if p.text.strip()),
            "characters": text_char_count(doc),
            "tables": len(doc.tables),
            "nested_tables": sum(1 for t in doc.tables if t.parent),
            "images": len(doc.images),
            "textboxes": len(doc.textboxes),
            "equations": len(doc.equations),
            "footnotes": sum(1 for n in doc.notes if n["kind"] == "각주"),
            "endnotes": sum(1 for n in doc.notes if n["kind"] == "미주"),
            "headers_footers": sum(1 for h in doc.headers if h["text"]),
            "fields": len(doc.fields),
        },
        "looks_like_gonmun": hwpx_analyze.looks_like_gonmun(doc),
        "first_lines": [hwpx_analyze.strip_markers(p.text).strip() for p in doc.text_paragraphs()
                        if hwpx_analyze.strip_markers(p.text).strip()][:8],
        "warnings": doc.warnings,
    }
    chars = data["counts"]["characters"]
    data["reading_hint"] = (
        "짧은 문서: text 한 번에 읽기" if chars < 20000 else
        "긴 문서: text --max-chars 10000으로 읽고 --start-char로 이어 읽기 (여러 섹션은 --sections로 선택)"
    )
    if args.format == "json":
        emit_json(data)
        return 0
    c = data["counts"]
    out = [f"# 문서 개요 — {data['file']}", ""]
    if meaningful_title(data["meta"].get("title", "")):
        out.append(f"- 제목(파일 속성값, 본문 제목과 다를 수 있음): {data['meta']['title']}")
    page = data["page_setup"]
    if page:
        m = page.get("margin_mm", {})
        out.append(f"- 용지: {page['paper']} {page['orientation']} ({page['width_mm']}×{page['height_mm']}mm), "
                   f"여백 위{m.get('top')}·아래{m.get('bottom')}·왼{m.get('left')}·오른{m.get('right')}mm")
    out.append(f"- 섹션 {data['sections']}개 · 본문 문단 {c['body_paragraphs']}개 · 전체 글자 약 {chars:,}자")
    out.append(f"- 표 {c['tables']}개(중첩 {c['nested_tables']}) · 그림 {c['images']}개 · 글상자 {c['textboxes']}개 · "
               f"수식 {c['equations']}개 · 각주 {c['footnotes']}개 · 미주 {c['endnotes']}개")
    out.append(f"- 머리말·꼬리말 {c['headers_footers']}개 · 필드(누름틀·링크) {c['fields']}개")
    if data["meta"].get("ModifiedDate"):
        out.append(f"- 마지막 수정: {data['meta']['ModifiedDate']}")
    out.append(f"- 공문 형식으로 보임: {'예' if data['looks_like_gonmun'] else '아니오'}")
    out.append(f"- 읽기 방법: {data['reading_hint']}")
    if data["warnings"]:
        out.append("- 경고: " + " / ".join(data["warnings"]))
    out += ["", "## 앞부분", ""] + [f"> {line}" for line in data["first_lines"]]
    emit("\n".join(out))
    return 0


# ---------------------------------------------------------------------------
# text
# ---------------------------------------------------------------------------

def cmd_text(doc: Document, args) -> int:
    chosen = parse_sections(args.sections, len(doc.sections))
    multi = len(doc.sections) > 1

    def selected(index):
        return chosen is None or index in chosen

    def numbered(item):
        return {**item, "section": item["section"] + 1}

    notes = [n for n in doc.notes if selected(n["section"])]
    heads = [h for h in doc.headers if h["text"] and selected(h["section"])]
    boxes = [b for b in doc.textboxes if b["where"] != "body" and selected(b["section"])
             and not (args.no_tables and b["where"].startswith("표 "))]
    if args.format == "json":
        if args.start_char:
            raise UsageError("bad_arguments", "--start-char는 마크다운 출력에서만 사용할 수 있습니다.")
        sections = []
        shown: Set[int] = set()
        for s in doc.sections:
            if not selected(s["index"]):
                continue
            blocks = []
            for p in s["body"]:
                if p.text.strip():
                    blocks.append({"type": "paragraph", "text": p.text,
                                   "style": doc.styles.get(p.style, {}).get("name", "")})
                for kind, num in p.objects:
                    if kind == "table" and not args.no_tables:
                        blocks.append({"type": "table", **doc.tables[num - 1].to_dict()})
                        shown.add(num)
                    elif kind == "textbox":
                        blocks.append({"type": "textbox", **numbered(doc.textboxes[num - 1])})
            sections.append({"index": s["index"] + 1, "blocks": blocks})
        warnings = list(doc.warnings)
        if args.max_chars:
            warnings.append("JSON은 --max-chars를 적용하지 않고 선택한 섹션 전체를 출력합니다.")
        emit_json({
            "file": os.path.basename(doc.path),
            "sections": sections,
            "notes": [numbered(n) for n in notes],
            "headers_footers": [numbered(h) for h in heads],
            "other_textboxes": [numbered(b) for b in boxes],
            **({"warnings": warnings} if warnings else {}),
            "nested_tables": [t.to_dict() for t in doc.tables if t.parent and selected(t.section)] if not args.no_tables else [],
            # 각주·머리말·글상자 안의 표처럼 본문 블록에 나오지 않은 표
            "other_tables": [t.to_dict() for t in doc.tables if not t.parent and t.number not in shown
                             and selected(t.section)] if not args.no_tables else [],
        })
        return 0

    out: List[str] = [f"# {os.path.basename(doc.path)} — 본문", ""]
    if doc.warnings:
        out += ["- 경고: " + " / ".join(doc.warnings), ""]
    done: Set[int] = set()
    for s in doc.sections:
        if not selected(s["index"]):
            continue
        if multi:
            out += [f"## 섹션 {s['index'] + 1}", ""]
        for p in s["body"]:
            # 실제로 펼치는 개체만으로 된 문단은 중복 표시하지 않는다. 직접 쓴 대괄호는 원문이다.
            expanded = "".join(f"[표 {n}]" if kind == "table" else f"[글상자 {n}]"
                               for kind, n in p.objects if kind in ("table", "textbox"))
            visible = p.text.strip() and p.text.strip() != expanded
            if visible:
                out.append(p.text.rstrip())
                out.append("")
            for kind, num in p.objects:
                if kind == "table":
                    if args.no_tables:
                        if not visible:
                            out += [f"[표 {num}]", ""]
                        continue
                    render_table_tree(doc, doc.tables[num - 1], out, done)
                elif kind == "textbox":
                    tb = doc.textboxes[num - 1]
                    if tb["text"]:
                        out.append(f"> **[글상자 {num}]** " + tb["text"].replace("\n", "\n> "))
                        out.append("")
                    if not args.no_tables:
                        for t in children_of(doc, f"글상자 {num}"):
                            render_table_tree(doc, t, out, done)

    for b in boxes:
        out += [f"> **[글상자 {b['number']}]** ({b['where']}) " + b["text"].replace("\n", "\n> "), ""]
    if notes:
        out += ["## 각주·미주", ""] + [f"- [{n['kind']} {n['number']}] {n['text']}" for n in notes] + [""]
    if heads:
        out += ["## 머리말·꼬리말", ""] + [f"- {h['kind']}: {h['text']}" for h in heads] + [""]
    rest = [t for t in doc.tables if t.number not in done and not t.parent
            and selected(t.section)] if not args.no_tables else []
    if rest:
        out += ["## 그 밖의 표 (각주·머리말·글상자 안)", ""]
        for t in rest:
            render_table_tree(doc, t, out, done)

    text = "\n".join(out)
    total = len(text)
    if args.start_char > total:
        raise UsageError("bad_arguments", f"--start-char가 출력 길이({total}자)를 넘었습니다.")
    end = args.start_char + args.max_chars if args.max_chars else total
    text = text[args.start_char:end]
    if end < total:
        text += (f"\n\n… (이하 생략: 전체 {total:,}자 중 {len(text):,}자 출력. "
                 f"이어 읽기 옵션 --start-char {end})")
    emit(text)
    return 0


# ---------------------------------------------------------------------------
# tables
# ---------------------------------------------------------------------------

def cmd_tables(doc: Document, args) -> int:
    tables = doc.tables
    if args.table:
        wanted = set(args.table)
        missing = sorted(wanted - {t.number for t in tables})
        if missing:
            if not tables:
                raise UsageError("bad_table", "이 문서에는 표가 없습니다.")
            raise UsageError("bad_table", f"표 번호 {missing}이(가) 없습니다. 이 문서의 표는 1~{len(tables)}번입니다.")
        tables = [t for t in tables if t.number in wanted]

    if args.fill_merged and sum(t.fill_chars() for t in tables) > MAX_FILL_CHARS:
        raise HwpxError("too_large", "병합 칸의 반복 글자 수가 한도를 넘습니다. --fill-merged를 빼 주세요.")
    written = []
    if args.csv_dir is not None:
        if not args.csv_dir:
            raise UsageError("bad_output", "CSV 파일을 저장할 폴더를 지정해 주세요.")
        folder = os.path.realpath(args.csv_dir)
        stem = os.path.splitext(os.path.basename(doc.path))[0]
        written = [os.path.join(folder, f"{stem}_표{t.number}.csv") for t in tables]
        for path in written:
            _check_output(doc.path, path)
        os.makedirs(folder, exist_ok=True)
        for t, path in zip(tables, written):
            with _output_file(doc.path, path, encoding="utf-8-sig", newline="") as fh:
                csv.writer(fh).writerows([csv_safe(v) for v in row] for row in t.grid(fill_merged=args.fill_merged))

    if args.format == "json":
        emit_json({"file": os.path.basename(doc.path), "table_count": len(doc.tables),
                   "tables": [t.to_dict(fill_merged=args.fill_merged) for t in tables],
                   "csv_files": written})
        return 0

    out = [f"# {os.path.basename(doc.path)} — 표 {len(tables)}개", ""]
    if not tables:
        out.append("이 문서에는 표가 없습니다.")
    for t in tables:
        out.append(table_md(t))
        out.append("")
    if written:
        out += ["## 저장한 CSV 파일", ""] + [f"- {p}" for p in written]
    emit("\n".join(out))
    return 0


# ---------------------------------------------------------------------------
# structure
# ---------------------------------------------------------------------------

def cmd_structure(doc: Document, args) -> int:
    data = hwpx_analyze.structure(doc, max_items=args.max_items)
    if args.format == "json":
        # writer가 쓰는 내부 좌표는 0부터, CLI가 보여 주는 섹션 번호는 1부터다.
        data["click_here_fields"] = [{**f, "section": f["section"] + 1} for f in data["click_here_fields"]]
        emit_json({"file": os.path.basename(doc.path), **data})
        return 0
    s, f, o = data["summary"], data["formatting"], data["objects"]
    out = [f"# {os.path.basename(doc.path)} — 양식·서식 구조", "", "## 채워 넣을 자리(빈칸 후보)", ""]
    out.append(f"- 표 안의 빈 칸: {s['empty_cells']}개")
    for kind, n in s["placeholders"].items():
        out.append(f"- {kind}: {n}곳")
    out.append(f"- 이름 붙은 셀(양식 필드): {s['named_cells']}개 · 누름틀: {s['click_here_fields']}개")
    if data["empty_cells"]:
        out += ["", "### 표 안의 빈 칸 (이름표 = 같은 행 왼쪽 또는 같은 열 위쪽 글자)", "",
                "| 표 | 행 | 열 | 이름표 |", "| --- | --- | --- | --- |"]
        out += [f"| {e['table']} | {e['row']} | {e['col']} | {md_cell(e['label'])} |" for e in data["empty_cells"]]
    if data["placeholders"]:
        out += ["", "### 문장 속 자리표시·체크박스·서명란", ""]
        out += [f"- [{p['kind']}] {p['where']}: “{p['context']}”" for p in data["placeholders"]]
    if data["named_cells"]:
        out += ["", "### 이름 붙은 셀", ""]
        out += [f"- 표 {c['table']} ({c['row']},{c['col']}) 이름 “{c['name']}” — {'채워짐' if c['filled'] else '비어 있음'}"
                for c in data["named_cells"]]
    if data["click_here_fields"]:
        out += ["", "### 누름틀", ""] + [f"- “{c['name']}” ({c['where']})" for c in data["click_here_fields"]]
    if data["label_value_pairs"]:
        out += ["", "## 표의 항목-값 쌍(추정)", "", "| 표 | 항목 | 값 |", "| --- | --- | --- |"]
        out += [f"| {lv['table']} | {md_cell(lv['label'])} | {md_cell(lv['value'])} |" for lv in data["label_value_pairs"]]

    out += ["", "## 서식", ""]
    for i, page in enumerate(f["page_setup"]):
        m = page.get("margin_mm", {})
        out.append(f"- 쪽 설정{'' if len(f['page_setup']) == 1 else ' ' + str(i + 1)}: {page['paper']} "
                   f"{page['orientation']}, 여백 위{m.get('top')}·아래{m.get('bottom')}·왼{m.get('left')}·"
                   f"오른{m.get('right')}mm, 머리말{m.get('header')}·꼬리말{m.get('footer')}mm")
    if f["fonts_by_share"]:
        out += ["", "| 글꼴 | 크기(pt) | 굵게 | 비중 |", "| --- | --- | --- | --- |"]
        out += [f"| {x['font']} | {x['size_pt']} | {'예' if x['bold'] else ''} | {x['share']} |" for x in f["fonts_by_share"]]
    out.append("")
    out.append("- 본문 문단 정렬: " + ", ".join(f"{k} {v}" for k, v in f["paragraph_align"].items()))
    if f["line_spacing"]:
        out.append("- 줄 간격: " + ", ".join(f"{k} {v}개" for k, v in f["line_spacing"].items()))
    if f["named_styles"]:
        out.append("- 사용한 스타일: " + ", ".join(f"{k} {v}" for k, v in f["named_styles"].items()))

    out += ["", "## 개체", ""]
    out.append(f"- 표 {o['tables']}개(중첩 {o['nested_tables']}) · 그림 배치 {o['images_placed']}곳 · 글상자 {o['textboxes']}개 · "
               f"수식 {o['equations']}개 · 각주 {o['footnotes']} · 미주 {o['endnotes']} · 하이퍼링크 {o['hyperlinks']}개")
    if o["image_files"]:
        out.append("- 그림 파일: " + ", ".join(
            f"{i['file'].split('/')[-1]}({(i['bytes'] or 0) // 1024}KB)" for i in o["image_files"]))
    for h in o["headers_footers"]:
        out.append(f"- {h['kind']}(섹션 {h['section']}): {h['text']}")
    if o["empty_paragraph_runs_3plus"]:
        out.append(f"- 빈 문단이 3개 이상 연달아 있는 곳: {o['empty_paragraph_runs_3plus']}군데")
    emit("\n".join(out))
    return 0


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------

def cmd_check(doc: Document, args) -> int:
    unknown = set(args.rule or []) - hwpx_analyze.RULE_CODES
    if unknown:
        raise UsageError("bad_rule", "알 수 없는 점검 규칙입니다. " + ", ".join(sorted(unknown)))
    data = hwpx_analyze.check(doc, rules=args.rule, max_findings=args.max_items, strict=args.strict)
    if args.format == "json":
        emit_json({"file": os.path.basename(doc.path), **data})
        return 0
    s = data["summary"]
    sev_name = {"error": "오류", "warning": "주의", "info": "참고"}
    out = [f"# {os.path.basename(doc.path)} — 공문 표기 점검", ""]
    out.append(f"- 공문 형식으로 보임: {'예' if data['looks_like_gonmun'] else '아니오'} → 적용 기준: {data['standard']}")
    out.append(f"- 발견 {s['total']}건: 오류 {s['error']} · 주의 {s['warning']} · 참고 {s['info']}")
    if s["by_rule"]:
        out.append("- 규칙별: " + ", ".join(f"{k} {v}" for k, v in s["by_rule"].items()))
    out.append(f"- {data['note']}")
    out.append("- 괄호 안 '예:'는 규칙의 일반 예시다. 고친 표기는 문제 부분에 규칙을 적용해 직접 쓴다.")
    if data["findings"]:
        out += ["", "| 수준 | 규칙 | 위치 | 문제 부분(문맥) | 설명 (표기 예시) |", "| --- | --- | --- | --- | --- |"]
        for x in data["findings"]:
            out.append(f"| {sev_name[x['severity']]} | {x['rule']} | {md_cell(x['where'])} | "
                       f"{md_cell(x['context'] or x['match'])} | {md_cell(x['message'])} (예: {md_cell(x['suggest'])}) |")
    if data["truncated"]:
        out.append(f"\n(결과가 많아 {args.max_items}건까지만 표시했습니다. --max-items 로 늘릴 수 있습니다)")
    emit("\n".join(out))
    return 0


# ---------------------------------------------------------------------------
# 진입점
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    ap = _ArgumentParser(description="HWPX(한글) 문서 읽기·분석")
    sub = ap.add_subparsers(dest="command", required=True)

    def add(name, help_text):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("file", help=".hwpx 파일 경로")
        p.add_argument("--format", choices=["md", "json"], default="md", help="출력 형식(기본 md)")
        return p

    add("info", "파일 점검과 문서 개요")
    p = add("text", "본문 추출(표는 제자리에 마크다운으로)")
    p.add_argument("--sections", help="읽을 섹션(1부터), 예: 1-3,5")
    p.add_argument("--max-chars", type=_number, default=0, help="마크다운 글자 수 상한(0=무제한, JSON에는 미적용)")
    p.add_argument("--start-char", type=_number, default=0, help="마크다운에서 건너뛸 글자 수(기본 0)")
    p.add_argument("--no-tables", action="store_true", help="표 내용 대신 [표 N] 자리표시만")
    p = add("tables", "표를 행·열 격자로 추출")
    p.add_argument("--table", type=_number, action="append", help="표 번호(여러 번 지정 가능)")
    p.add_argument("--csv-dir", help="표마다 CSV 파일(UTF-8 BOM)로 저장할 폴더")
    p.add_argument("--fill-merged", action="store_true", help="CSV·JSON 격자에서 병합 칸에 같은 값을 채움")
    p = add("structure", "빈칸·양식 필드·서식 통계")
    p.add_argument("--max-items", type=_number, default=200, help="목록별 최대 항목 수")
    p = add("check", "공문 표기 점검")
    p.add_argument("--rule", action="append", help="특정 규칙만 검사(여러 번 지정 가능)")
    p.add_argument("--max-items", type=_number, default=300, help="최대 표시 건수")
    p.add_argument("--strict", action="store_true", help="공문이 아니어도 공문 기준 심각도 그대로 적용")
    p = add("preview", "문서 모양을 HTML 미리보기 파일로 저장")
    p.add_argument("--out", "-o", help="저장할 .html 경로(기본: 현재 폴더의 '<파일이름>_미리보기.html')")
    p.add_argument("--no-images", action="store_true", help="그림을 넣지 않고 자리만 표시(파일 크기 줄이기)")
    return ap


def cmd_preview(doc: Document, args) -> int:
    out = args.out if args.out is not None else f"{os.path.splitext(os.path.basename(args.file))[0]}_미리보기.html"
    # abspath는 링크를 따라가기 전에 ..를 지운다. 실제로 쓸 부모 폴더부터 확정한다.
    folder, name = os.path.split(out)
    folder = os.path.realpath(folder or ".")
    out = os.path.join(folder, name)
    _check_output(args.file, out)
    html_text, stats = hwpx_preview.render_document(doc, images=not args.no_images)
    os.makedirs(folder, exist_ok=True)
    with _output_file(args.file, out, encoding="utf-8", newline="") as f:
        f.write(html_text)
    result = {"ok": True, "file": out, **stats}
    if args.format == "json":
        emit_json(result)
        return 0
    lines = [
        "# 미리보기 저장",
        "",
        f"- 파일: {result['file']} ({stats['html_bytes'] / 1024:,.0f}KB)",
        f"- 쪽 단위: {stats['pages']} (문서에 넣은 쪽 나눔 기준)",
        f"- 표 {stats['tables']}개, 글상자 {stats['textboxes']}개, 그림 {stats['images']}개",
    ]
    for warning in stats["warnings"]:
        lines.append(f"- 경고: {warning}")
    if stats["images_skipped"]:
        lines.append(f"- 표시하지 못한 그림 {stats['images_skipped']}개(지원하지 않는 형식·용량 초과·--no-images): 자리만 표시")
    lines.append("- 근사치 미리보기입니다. 자동 쪽 나눔·글꼴·떠 있는 개체 위치는 한컴오피스와 다를 수 있습니다.")
    emit("\n".join(lines))
    return 0


COMMANDS = {"info": cmd_info, "text": cmd_text, "tables": cmd_tables, "structure": cmd_structure, "check": cmd_check,
            "preview": cmd_preview}


def main(argv: Optional[List[str]] = None) -> int:
    use_utf8_output()
    argv = sys.argv[1:] if argv is None else argv
    # 인수 해석 도중에도 요청한 오류 형식을 지킨다.
    as_json = "--format=json" in argv or any(a == "--format" and b == "json" for a, b in zip(argv, argv[1:]))

    def fail(code: str, message: str, status: int) -> int:
        if as_json:
            emit_json({"ok": False, "error": code, "message": message})
        else:
            emit(f"{'읽기 실패' if status == 2 else '사용법 오류'} [{code}]: {message}")
        return status

    try:
        args = build_parser().parse_args(argv)
        as_json = args.format == "json"
        doc = load(args.file)
        return COMMANDS[args.command](doc, args)
    except HwpxError as exc:
        return fail(exc.code, exc.message, 2)
    except RecursionError:
        return fail("too_deep", "문서 구조가 비정상적으로 깊어 읽기를 중단했습니다.", 2)
    except UsageError as exc:
        return fail(exc.code, str(exc), 1)
    except OSError as exc:
        return fail("bad_output", f"파일을 저장할 수 없습니다. 출력 경로와 권한을 확인해 주세요 ({exc}).", 1)


if __name__ == "__main__":
    sys.exit(main())
