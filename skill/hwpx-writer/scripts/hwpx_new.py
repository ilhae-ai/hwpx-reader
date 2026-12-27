#!/usr/bin/env python3
"""템플릿으로 새 HWPX 문서 만들기 (표준 라이브러리만 사용).

템플릿은 한글로 저장한 .hwpx이다. 그 안의 '견본 문단'을 복제해 내용을 채우므로
글꼴·문단 모양·표 테두리는 모두 템플릿(=한컴오피스가 만든 서식) 그대로 쓰인다.

템플릿 표시 규칙
    {{@역할}}   견본 문단. 문단 전체가 그 역할의 서식 견본이 된다(예: "□ {{@□}}", 표 안의 "{{@장}}").
                견본 문단들은 결과에서 빠지고, 첫 견본이 있던 자리에 내용 블록이 차례로 들어간다.
                견본 안의 {{키}}는 블록의 같은 키 값으로 바뀐다(예: 절 번호 {{번호}}).
    {{@표}}     표 견본(2행 이상인 표의 첫 행에 표시). 1행은 머리행, 2행은 본문행 서식이 된다.
                쪽나눔·page_break는 예약어다. 표 상자 안 문단(제목 상자 등)은 일반 견본으로 본다.
    {{이름}}    견본 밖의 고정 자리(기관명, 작성일 등). content의 fields 값으로 바뀐다.

사용법
    python3 hwpx_new.py templates                       # 내장 템플릿과 역할 목록
    python3 hwpx_new.py roles 템플릿.hwpx               # 사용자 템플릿의 역할·고정 자리 확인
    python3 hwpx_new.py new --template 보고서 --content 내용.json -o 결과.hwpx [--preview 결과.html]

내용 JSON
    {"title": "문서 제목(파일 속성)",
     "fields": {"기관명": "…"},
     "blocks": [
        {"style": "제목", "text": "2026년 업무계획"},
        {"style": "장", "text": "Ⅰ. 추진 배경"},
        {"style": "절", "번호": "1", "text": "기본 방향"},
        {"style": "□", "text": "…"},
        {"style": "표", "header": ["구분", "내용"], "rows": [["가", "나"]], "widths": [1, 3]},
        {"style": "표", "header": [["구분", "일정", "<"], ["^", "상반기", "하반기"]],   # 병합: '<' 왼쪽, '^' 위
         "rows": [["교육", "○", ""], ["합계", "1회", "<"]]},
        {"style": "쪽나눔"}
     ]}

종료 코드: 0 저장함, 1 내용 오류로 저장하지 않음, 2 읽기·저장 실패
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import os
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from html import escape
from typing import Dict, List, Optional, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
if not os.path.exists(os.path.join(_HERE, "hwpx_core.py")):  # 저장소에서 바로 실행할 때
    sys.path.insert(0, os.path.join(_HERE, "..", "..", "hwpx-reader", "scripts"))

from hwpx_core import (  # noqa: E402
    MAX_GRID_CELLS, MAX_TABLE_COLS, MAX_TABLE_ROWS, MAX_XML_BYTES, MAX_XML_TAGS, HwpxError,
    MAX_TOTAL_XML_BYTES, MAX_TOTAL_XML_TAGS, children, first_child, load, local, to_int, use_utf8_output,
)
from hwpx_read import _ArgumentParser  # noqa: E402
from hwpx_fill import (  # noqa: E402
    IO_ERRORS, Editor, FillError, ParagraphSearch, _line_breaks, _pieces, check_paths, check_strings, drop_linesegs,
    add_preview, emit, emit_json, field_nodes, find_hits, output_path, parse_args, preview_summary, replace_ranges,
    report_error, xml_text_size,
)

TEMPLATE_DIR = os.path.join(os.path.dirname(_HERE), "templates")
BUILTIN = {"보고서": "report.hwpx"}
PAGE_BREAK = {"쪽나눔", "page_break"}
_ROLE = re.compile(r"\{\{@([^{}]+)\}\}")
_KEY = re.compile(r"\{\{([^@{}][^{}]*)\}\}")
# 문단에 들어 있지만 문서 전체에 한 번만 있어야 하는 설정(구역·단·머리말·꼬리말·쪽 번호 등)
_STRUCTURAL = {"secPr", "colPr", "header", "footer", "pageNum"}
_SHAPE_TAGS = {"tbl", "pic", "rect", "ellipse", "line", "container", "polygon", "arc", "curve",
               "connectLine", "textart", "equation", "ole"}


def subtree_text(el: ET.Element) -> str:
    return "".join((getattr(h, a) or "") for p in el.iter() if local(p.tag) == "p" for h, a, _ in _pieces(p))


# ---------------------------------------------------------------------------
# 문단·칸 글자 설정 (템플릿 빌드에서도 씀)
# ---------------------------------------------------------------------------

_BULLET = re.compile(r"^\s*(?:[□■○●◦ㅇ◇◆▪▫￭※⇒→\-–·•]|\*{1,3}|\d+[.)]|[가-힣][.)])\s*")


def set_para_text(p: ET.Element, text: str, keep_bullet: bool = True) -> None:
    """문단 글자를 text로 바꾼다. 앞머리 글머리 기호(□, ㅇ, - 등)는 서식째 남긴다.

    글머리가 따로 된 조각이면 그 조각을 두고, 본문은 글자가 가장 많은 조각의 서식을 쓴다.
    """
    runs = [r for r in children(p, "run") if children(r, "t")]
    if not runs:
        run = first_child(p, "run")
        if run is None:
            ns = p.tag[1:].split("}")[0]
            run = ET.SubElement(p, f"{{{ns}}}run", {"charPrIDRef": "0"})
        ns = run.tag[1:].split("}")[0]
        t = ET.SubElement(run, f"{{{ns}}}t")
        t.text = text
        _line_breaks(t, "text", t)
        return
    texts = ["".join((t.text or "") + "".join(c.tail or "" for c in t) for t in children(r, "t")) for r in runs]
    joined = "".join(texts)
    m = _BULLET.match(joined) if keep_bullet else None
    prefix = m.group(0) if m else ""
    bullet_run = runs[0] if prefix and texts[0].strip() and texts[0].strip() == prefix.strip() else None
    candidates = [(len(tx), i) for i, tx in enumerate(texts) if runs[i] is not bullet_run]
    main = runs[max(candidates)[1]] if candidates else runs[0]
    for r in runs:
        if r is not bullet_run and r is not main:
            # 글자만 있는 조각은 지우고, 다른 개체(표·그림·조판 부호)가 있는 조각은 글자만 비운다
            if all(local(c.tag) == "t" for c in r):
                p.remove(r)
            else:
                for t in children(r, "t"):
                    r.remove(t)
    for t in children(main, "t"):
        main.remove(t)
    ns = main.tag[1:].split("}")[0]
    t = ET.Element(f"{{{ns}}}t")
    t.text = (prefix if prefix and bullet_run is None else "") + text
    # 조판 부호(ctrl 등) 뒤에 글자가 오도록 맨 끝에 붙인다
    main.append(t)
    _line_breaks(t, "text", t)


def set_cell_text(tc: ET.Element, text: str) -> None:
    sub = first_child(tc, "subList")
    paras = children(sub, "p") if sub is not None else []
    if not paras:
        raise FillError("bad_template", "표 견본 칸에 문단이 없습니다.")
    for extra in paras[1:]:
        sub.remove(extra)
    set_para_text(paras[0], text, keep_bullet=False)


# ---------------------------------------------------------------------------
# 템플릿
# ---------------------------------------------------------------------------

def _keys(search):
    """roles와 new에서 같은 기준으로 고정 자리와 견본의 추가 키를 확인한다."""
    wall = 0
    for m in _KEY.finditer(search.text):
        while wall < len(search.walls) and search.walls[wall] <= m.start():
            wall += 1
        if ("\n" in m.group() or "\t" in m.group()
                or wall < len(search.walls) and search.walls[wall] < m.end()):
            raise HwpxError("bad_template", f"{m.group()} 표시 안의 줄바꿈·탭·개체·필드 경계를 빼 주세요.")
        yield m


def _substitute(p, values, role=None, text=None, measure=None):
    """원래 문단의 표시만 한꺼번에 바꾼다. 삽입한 값은 다시 검색하지 않는다."""
    edits = []
    search = ParagraphSearch(p)
    for m in _keys(search):
        key = m.group(1).strip()
        value = values.get(key)
        if isinstance(value, (dict, list)):
            raise FillError("bad_value", f"'{key}' 값은 글자나 숫자여야 합니다.")
        edits.append((m.start(), m.end(), "" if value is None else str(value)))
    if role:
        edits.extend((i, i + len(role), text) for i in search.hits(role))
    if edits:
        if measure is not None:
            # 빈 태그 축약까지 실제 치환과 같게 두고 긴 값은 한 글자로 대신한다.
            measure.update(value for _, _, value in edits if value)
            edits = [(a, b, "x" if value else "") for a, b, value in edits]
        replace_ranges(p, edits)
    return bool(edits)


def _expansion(counts, prefix_size):
    tags = size = 0
    for value, count in counts.items():
        # 같은 조각의 이웃 값·원문과 합쳐질 수 있는 양 끝은 세지 않는다.
        # 임시 글자 x가 두 원문 줄바꿈 사이를 가르므로 양쪽 모두 뺄 수 있다.
        inner = value[int(value.startswith("\n")):len(value) - int(value.endswith("\r"))]
        text = inner.replace("\r\n", "\n").replace("\r", "\n")
        tags += count * text.count("\n")
        size += count * (xml_text_size(text, prefix_size) - 1)
    return tags, size


def _attr_size(value):
    # 숫자로 바꿀 원래 속성도 이스케이프된 바이트 수로 뺀다.
    return len(ET.tostring(ET.Element("e", a=value), encoding="utf-8")) - len(b'<e a="" />')


def _prefix_size(ed, name, samples=()):
    # 저장할 섹션의 등록 순서를 따른다. xml은 선언 없이도 항상 같은 접두어다.
    ns = ed.namespaces[name]
    bindings = dict(ns)
    prefixes = {uri: key for key, uri in ns if bindings[key] == uri}
    prefixes["http://www.w3.org/XML/1998/namespace"] = "xml"
    sizes = set()
    uncertain = False
    for part in (ed.roots[name], *samples):
        for node in part.iter():
            for key in (node.tag, *node.attrib):
                if key.startswith("{") and key[1:].partition("}")[0] not in prefixes:
                    uncertain = True
            if local(node.tag) in ("p", "run", "t"):
                key = prefixes.get(node.tag[1:].partition("}")[0]) if node.tag.startswith("{") else None
                sizes.add(len(key.encode("utf-8")) + 1 if key else 0)
    known = {k.encode("utf-8") + b":" for k in prefixes.values()} if uncertain else None
    return min(sizes, default=0), known


def _structural_size(raw, known, section=False):
    # 조각과 섹션에서 달라질 수 있는 접두어만 뺀다. 글자와 따옴표 안의 속성값은 그대로 센다.
    size = len(raw)
    if known is not None:
        # 섹션 머리는 원문 그대로 저장한다. 견본 조각에는 머리가 없다.
        start = re.search(rb"<(?![?!])[^>]*>", raw).end() if section else 0
        for tag in re.compile(rb"<[^>]+>").finditer(raw, start):
            for m in re.finditer(rb'"[^"]*"|(?:</?| )([^\s:=<>/"]+:)', tag[0]):
                if m[1] and m[1] not in known:
                    size -= len(m[1])
    return size


def _check_limits(tags, size, total_tags, total_size):
    if tags > MAX_XML_TAGS or total_tags > MAX_TOTAL_XML_TAGS:
        raise HwpxError("too_complex", "예상 XML 태그 수가 한도를 넘습니다. 표의 행·열 수나 블록 수를 줄여 주세요.")
    if size > MAX_XML_BYTES or total_size > MAX_TOTAL_XML_BYTES:
        raise HwpxError("too_large", "예상 XML 크기가 한도를 넘습니다. 표의 칸 수나 글자 수를 줄여 주세요.")


def _validate_fields(root, name):
    try:
        for _ in field_nodes(root, name):
            pass
    except FillError as exc:
        raise HwpxError("bad_template", exc.message)


def _sample_paragraphs(sample, tbl):
    # 데이터 행은 내용으로 통째로 교체한다. 나머지 문단만 검사·치환한다.
    discarded = set(children(tbl, "tr")) if tbl is not None else set()

    def walk(node):
        if node in discarded:
            return
        if local(node.tag) == "p":
            yield node
        for child in node:
            yield from walk(child)

    return walk(sample)


def _validate_sample_rows(tbl, marker, parents):
    # 행 안의 표시는 키로 쓰지 않는다. 복제할 개체의 표시 경계와 버릴 문단의 숨은 설명만 검사한다.
    rows = children(tbl, "tr")
    removed, replaced = set(rows[2:]), set()
    for tr in rows[:2]:
        for tc in children(tr, "tc"):
            sub = first_child(tc, "subList")
            paras = children(sub, "p") if sub is not None else []
            if paras:
                replaced.add(paras[0])
                removed.update(paras[1:])
    if any(local(e.tag) == "hiddenComment" for part in removed for e in part.iter()):
        raise HwpxError("bad_template", f"{marker} 견본의 지워질 행이나 칸의 둘째 이후 문단에 숨은 설명이 있습니다. "
                        "머리행·본문행 칸의 첫 문단으로 옮겨 주세요.")

    def walk(node):
        if node in removed:
            return
        if local(node.tag) == "p" and node not in replaced:
            yield node
        for child in node:
            yield from walk(child)

    _template_keys((p for tr in rows[:2] for p in walk(tr)), parents)


def _template_keys(paras, parents):
    # 같은 글 영역의 문단끼리만 잇는다. 칸이나 각주 사이의 서로 무관한 중괄호는 제외한다.
    keys, pending = set(), {}
    for p in paras:
        search = ParagraphSearch(p)
        keys.update(m.group(1).strip() for m in _keys(search))
        area = parents[p]
        text = search.text
        if area in pending and "{" not in text and "}" not in text:
            pending[area].append(text)
            continue
        if area in pending:
            fragment = "".join(pending.pop(area))
            joined = fragment + text
            match = _KEY.match(joined)
            if match and match.end() > len(fragment):
                raise HwpxError("bad_template", f"{match.group()} 표시가 문단에 걸쳐 있습니다. 한 문단에 넣으세요.")
            text = joined
        tail = re.search(r"\{\{[^{}]*$|\{\{[^{}]+\}$|\{$", text)
        if tail:
            pending[area] = [tail.group()]
    return keys


class Template:
    def __init__(self, path: str):
        self.path = path
        self.doc = load(path)
        self.ed = Editor(path, self.doc)
        self.samples: Dict[str, ET.Element] = {}
        self.markers: Dict[str, str] = {}        # 역할 → 문서에 적힌 표시 그대로(공백 포함)
        self.anchor: Optional[Tuple[str, int]] = None
        self.warnings: List[str] = list(self.ed.warnings)
        for sec in self.ed.names:
            root = self.ed.roots[sec]
            for p in list(children(root, "p")):
                sample_text = subtree_text(p)
                roles = _ROLE.findall(sample_text)
                if sample_text.count("{{@") != len(roles):
                    raise HwpxError("bad_template", "역할 표시가 비어 있거나 닫히지 않았습니다. 한 문단 안에 {{@역할}}을 쓰세요.")
                if not roles:
                    continue
                distinct = sorted(set(r.strip() for r in roles))
                if len(distinct) > 1:
                    raise HwpxError("bad_template", "한 견본 안에 표시가 여러 개 있습니다("
                                    + ", ".join("{{@" + r + "}}" for r in distinct)
                                    + "). 견본마다 본문의 문단 하나에 따로 두세요. 제목 상자처럼 문서에 한 번만 나오는 곳은 "
                                    "견본 대신 {{제목}}·{{부제}}처럼 @ 없이 고정 자리로 쓰면 됩니다.")
                role = distinct[0]
                if not role or role in PAGE_BREAK:
                    raise HwpxError("bad_template", f"빈 이름이나 쪽나눔 예약어({role})는 견본 이름으로 쓸 수 없습니다.")
                marker = "{{@" + roles[0] + "}}"
                if len(roles) != 1 or sum(len(find_hits(q, marker)) for q in p.iter() if local(q.tag) == "p") != 1:
                    raise HwpxError("bad_template", f"{marker} 표시를 한 문단에 한 번만, 줄바꿈·탭 없이 넣으세요.")
                structural = sorted({local(e.tag) for e in p.iter()} & _STRUCTURAL)
                if structural:
                    raise HwpxError("bad_template", f"'{{{{@{distinct[0]}}}}}' 견본 문단에 쪽 설정·머리말 같은 문서 설정"
                                    f"({', '.join(structural)})이 함께 들어 있어 견본으로 쓸 수 없습니다. 보통 문서의 첫 줄입니다. "
                                    "한글에서 첫 줄은 비워 두거나 고정 내용을 두고, 견본은 그 아래 줄부터 넣으세요.")
                if self.anchor is None:
                    self.anchor = (sec, list(root).index(p))
                if role not in self.samples:
                    self.samples[role] = p
                    self.markers[role] = marker
                else:
                    self.warnings.append(f"'{role}' 견본이 여러 개라 첫 번째만 씁니다.")
                # 각 견본은 단독으로 빼거나 여러 번 복제해도 필드 짝이 맞아야 한다.
                _validate_fields(p, f"{marker} 견본")
                root.remove(p)
                self.ed.dirty.add(sec)
        if self.anchor is None:
            raise HwpxError("bad_template", "템플릿에 견본 문단({{@역할}})이 없습니다.")
        self.fields = sorted(_template_keys(self.ed.paragraphs(), self.ed.parents))
        self.keys = {}
        for role, sample in self.samples.items():
            tbl = self.data_table(role)
            if tbl is not None:
                _validate_sample_rows(tbl, self.markers[role], self.ed.parents)
            self.keys[role] = _template_keys(_sample_paragraphs(sample, tbl), self.ed.parents)

    def data_table(self, role: str, sample=None) -> Optional[ET.Element]:
        """데이터 표 견본: 2행 이상인 표의 첫 행에 역할 표시가 있으면 그 표."""
        for el in (self.samples[role] if sample is None else sample).iter():
            if local(el.tag) == "tbl":
                trs = children(el, "tr")
                if len(trs) >= 2 and self.markers[role] in subtree_text(trs[0]):
                    return el
        return None

    def is_table(self, role: str) -> bool:
        return self.data_table(role) is not None

    def describe(self) -> dict:
        roles = []
        for role in self.samples:
            keys = sorted(self.keys[role])
            roles.append({"style": role, "kind": "표" if self.is_table(role) else "문단", "keys": keys})
        return {"roles": roles, "fields": self.fields, "warnings": self.warnings}


def resolve_template(name: str) -> str:
    if name in BUILTIN:
        return os.path.join(TEMPLATE_DIR, BUILTIN[name])
    if os.path.exists(name):
        return name
    raise FillError("bad_template", f"템플릿 '{name}'을(를) 찾을 수 없습니다. 내장 템플릿: {', '.join(BUILTIN)} 또는 .hwpx 경로")


# ---------------------------------------------------------------------------
# 블록 만들기
# ---------------------------------------------------------------------------

HEADER = "Contents/header.xml"
FIT_MIN_SCALE = 0.6      # 상자 안 글자는 원래 크기의 60%까지 줄여 한 줄에 맞춘다
FIT_MIN_HEIGHT = 1300    # 다만 13pt(본문 크기 정도)보다 작게는 줄이지 않는다. 더 줄여야 하면 줄을 바꾼다
FIT_SAFETY = 0.9         # 글꼴마다 실제 너비가 달라 칸 폭의 90%만 쓴다고 보고 계산


def _char_em(ch: str) -> Tuple[float, str]:
    """글자 하나의 대략 너비(글자 크기 대비)와 언어 종류. 한글 글꼴의 보통 비율을 쓴 근사치다."""
    if ch == " ":
        return 0.5, "latin"
    if ord(ch) < 0x2000:
        return (0.7 if ch.isupper() else 0.6), "latin"
    return 1.0, "hangul"


class _CharShapes:
    """header.xml의 글자 모양(charPr)을 읽고, 크기만 바꾼 사본을 추가한다(원문 텍스트를 직접 고쳐 저장)."""

    def __init__(self, text: Optional[str]):
        self.text = text
        self.info: Dict[str, dict] = {}
        self.added: Dict[Tuple[str, int], str] = {}
        if not text:
            return
        for m in re.finditer(r"<hh:charPr\b[^>]*\bid=\"(\d+)\"[^>]*>.*?</hh:charPr>", text, re.S):
            body = m.group(0)

            def attr(tag, key, default):
                t = re.search(r"<hh:%s\b[^>]*\b%s=\"(-?\d+)\"" % (tag, key), body)
                return int(t.group(1)) if t else default
            height = re.search(r"\bheight=\"(\d+)\"", body)
            self.info[m.group(1)] = {
                "xml": body, "height": int(height.group(1)) if height else 1000,
                "ratio": {k: attr("ratio", k, 100) for k in ("hangul", "latin")},
                "spacing": {k: attr("spacing", k, 0) for k in ("hangul", "latin")},
                "relSz": {k: attr("relSz", k, 100) for k in ("hangul", "latin")},
            }
        self.next_id = max([int(k) for k in self.info] + [0]) + 1

    def width(self, text: str, cid: str, height: Optional[int] = None) -> float:
        """HWPUNIT 단위 대략 너비."""
        cp = self.info.get(cid)
        if cp is None:
            return 0.0
        h = height or cp["height"]
        total = 0.0
        for ch in text:
            em, lang = _char_em(ch)
            total += h * cp["relSz"][lang] / 100 * (em * cp["ratio"][lang] / 100 + cp["spacing"][lang] / 100)
        return total

    def resized(self, cid: str, height: int) -> str:
        key = (cid, height)
        if key not in self.added:
            self.added[key] = str(self.next_id)
            self.next_id += 1
        return self.added[key]

    def patched(self) -> Optional[str]:
        if not self.added or not self.text:
            return None
        clones = []
        for (cid, height), new_id in sorted(self.added.items(), key=lambda kv: int(kv[1])):
            xml = self.info[cid]["xml"]
            xml = re.sub(r"(<hh:charPr\b[^>]*\bid=\")\d+", lambda m: m.group(1) + new_id, xml, count=1)
            xml = re.sub(r"(<hh:charPr\b[^>]*\bheight=\")\d+", lambda m: m.group(1) + str(height), xml, count=1)
            clones.append(xml)
        text = self.text.replace("</hh:charProperties>", "".join(clones) + "</hh:charProperties>", 1)
        return re.sub(r'(<hh:charProperties\b[^>]*\bitemCnt=")(\d+)',
                      lambda m: m.group(1) + str(int(m.group(2)) + len(clones)), text, count=1)


def _body_width(tpl: "Template") -> int:
    for s in tpl.ed.names:
        for el in tpl.ed.roots[s].iter():
            if local(el.tag) == "pagePr":
                margin = first_child(el, "margin")
                w = to_int(el.get("width"))
                if margin is not None:
                    w -= to_int(margin.get("left")) + to_int(margin.get("right")) + to_int(margin.get("gutter"))
                return w
    return 0


class Builder:
    def __init__(self, tpl: Template, fields=None, extra=None):
        self.tpl = tpl
        header = tpl.ed.pkg.read_bytes(HEADER).decode("utf-8") if tpl.ed.pkg.has(HEADER) else None
        self.shapes = _CharShapes(header)
        self.body_width = _body_width(tpl)
        self.grid_cells = 0
        self.costs = {}
        self.next_id = tpl.ed.next_id
        self.size_margin = 0
        self.prefix_size, self.known = _prefix_size(tpl.ed, tpl.anchor[0], tpl.samples.values())
        self.closing = 0
        self.fit_margin = 0
        # itemCnt가 0으로 시작하면 글자 모양을 더해도 자릿수가 줄 수 있다.
        count = re.search(r'<hh:charProperties\b[^>]*\bitemCnt="(\d+)', header or "")
        self.header_margin = len(count[1].encode("utf-8")) if count else 0
        self._base_cost(fields or {}, extra or {})

    def _base_cost(self, fields, extra):
        # validate_package가 원본 XML을 파트마다 한 번씩 센 합계에서 바뀔 부분만 뺀다.
        ed = self.tpl.ed
        sec = self.tpl.anchor[0]
        self.other_tags, self.other_size = ed.pkg._tag_total, ed.pkg._xml_total
        counts, restore = {}, []
        if self.tpl.fields:
            for p in ed.paragraphs():
                if "{{" not in ParagraphSearch(p).text:
                    continue
                # 원문에 줄바꿈 문자가 있으면 임시 치환에서 생기는 요소도 되돌린다.
                restore.extend((h, a, getattr(h, a), list(h) if h is t else None) for h, a, t in _pieces(p))
                if _substitute(p, fields, measure=counts.setdefault(ed.owner[p], Counter())):
                    ed.touch(p)
        for name in list(ed.dirty - {sec}) + [sec] + list(extra):
            orig = ed.raw[name] if name in ed.raw else ed.pkg.read_bytes(name)
            raw = extra[name] if name in extra else ed.serialize(name)
            prefix, known = _prefix_size(ed, name) if name in ed.roots else (0, None)
            tags, size = _expansion(counts.get(name, {}), prefix)
            tags += raw.count(b"<")
            size += _structural_size(raw, known, section=True)
            self.other_tags -= orig.count(b"<")
            self.other_size -= len(orig)
            if name == sec:
                if not len(ed.roots[sec]) and not ed.roots[sec].text:
                    self.closing = len(re.search(rb"<([^?!\s>/][^\s>/]*)", raw).group(1)) + 3
                self.tags, self.size = tags, size
            else:
                _check_limits(tags, size, 0, 0)
                self.other_tags += tags
                self.other_size += size
        for h, a, value, original in restore:
            if original is not None:
                h[:] = original
            setattr(h, a, value)
        self._limits()

    def _limits(self):
        size = self.size - self.fit_margin
        _check_limits(self.tags, size, self.tags + self.other_tags, size + self.other_size - self.header_margin)

    def _renumber(self, el: ET.Element):
        """표의 같은 견본 칸을 여러 번 복제할 때도 필드 시작·끝을 한 쌍씩 갱신한다."""
        pending = {}
        fresh = self.tpl.ed.fresh_id
        for obj in el.iter():
            tag = local(obj.tag)
            if tag == "p" or (tag in _SHAPE_TAGS and obj.get("id") is not None):
                obj.set("id", fresh())
                if obj.get("instid") is not None:
                    obj.set("instid", fresh())
            elif tag == "fieldBegin":
                old = obj.get("id")
                if not old or old in pending:
                    raise FillError("bad_template", "견본 필드 시작 번호가 없거나 겹칩니다.")
                obj.set("id", fresh())
                # fieldid는 같은 종류의 필드가 공유하는 한글 제어 코드다.
                pending[old] = obj
            elif tag == "fieldEnd":
                begin = pending.pop(obj.get("beginIDRef"), None)
                if begin is None:
                    raise FillError("bad_template", "견본 필드의 시작 표시를 찾을 수 없습니다.")
                obj.set("beginIDRef", begin.get("id"))
        if pending:
            raise FillError("bad_template", "견본 필드의 끝 표시를 찾을 수 없습니다.")

    def plan(self, b: dict):
        style = str(b.get("style", "")).strip()
        if style not in self.tpl.samples:
            raise FillError("unknown_style", f"'{style}' 견본이 템플릿에 없습니다. 쓸 수 있는 것: {', '.join(self.tpl.samples)}, 쪽나눔")
        is_table = self.tpl.is_table(style)
        allowed = {"header", "rows", "widths"} if is_table else {"text", "fit"}
        unused = set(b) - {"style"} - allowed - self.tpl.keys[style]
        if unused:
            raise FillError("bad_value", f"'{style}' 블록에서 쓰지 않는 키입니다({', '.join(sorted(unused))}).")
        if not is_table and not isinstance(b.get("text", ""), str):
            raise FillError("bad_value", f"'{style}' 블록의 text는 문자열이어야 합니다.")
        data = self._table_data(b) if is_table else None
        self._check_cost(style, b, data)
        return style, data

    def _text_block(self, b, style):
        clone = copy.deepcopy(self.tpl.samples[style])
        text = self._drop_repeated_bullet(style, b.get("text", ""))
        for p in clone.iter():
            if local(p.tag) == "p":
                _substitute(p, b, self.tpl.markers[style], text)
        if b.get("fit", True):
            self._fit_boxes(clone)
        return clone

    def prepare_boxes(self, planned, extra):
        # 데이터 표를 펼치기 전에 제목 상자만 맞춘다. 번호는 나중에 원래 블록 순서로 붙인다.
        boxes = {i: self._text_block(b, style) for i, b, style, data, _ in planned
                 if data is None and b.get("fit", True)
                 and any(local(e.tag) == "tc" for e in self.tpl.samples[style].iter())}
        header = self.shapes.patched()
        if header is not None:
            raw = extra[HEADER] = header.encode("utf-8")
            tags = raw.count(b"<")
            _check_limits(tags, len(raw), 0, 0)
            self.other_tags += tags - self.shapes.text.count("<")
            self.other_size += len(raw) - len(self.shapes.text.encode("utf-8"))
        self.fit_margin = self.header_margin = 0
        self._limits()
        return boxes

    def block(self, b, style, data, prepared=None) -> ET.Element:
        is_table = data is not None
        if is_table:
            clone = copy.deepcopy(self.tpl.samples[style])
            tbl = self.tpl.data_table(style, clone)
            for p in _sample_paragraphs(clone, tbl):
                _substitute(p, b)
            self._table(tbl, b, *data)
        else:
            clone = prepared if prepared is not None else self._text_block(b, style)
        clone.set("pageBreak", "0")
        drop_linesegs(clone)
        self._renumber(clone)
        if is_table:
            # 큰 표를 재독할 때 같은 서식 속성 사전을 칸마다 보관하지 않는다.
            # 번호 갱신이 끝나 더는 고치지 않는 속성만, 직렬화 순서까지 같을 때 공유한다.
            shared = {}
            for node in tbl.iter():
                if local(node.tag) in ("tc", "subList", "run", "cellSpan", "cellSz", "cellMargin"):
                    key = tuple(node.items())
                    if key in shared or len(shared) < MAX_TABLE_COLS:
                        node.attrib = shared.setdefault(key, node.attrib)
        return clone

    def _drop_repeated_bullet(self, style: str, text: str) -> str:
        """견본에 이미 있는 글머리 기호(□, ㅇ, - 등)를 text 앞에 또 쓰면 한 번만 남긴다("□ □ 항목" 방지)."""
        prefix = subtree_text(self.tpl.samples[style]).split(self.tpl.markers[style])[0].strip()
        m = _BULLET.match(prefix) if prefix else None
        if not m or m.group(0).strip() != prefix:
            return text
        body = text.lstrip()
        rest = body[len(prefix):]
        symbol_only = prefix in "□■○●◦◇◆▪▫￭※⇒→•·"   # 기호 바로 뒤에 글자가 붙어도 중복으로 본다
        if body.startswith(prefix) and (not rest or rest[0].isspace() or symbol_only):
            note = f"'{style}' 블록 글 앞의 '{prefix}'는 견본에 이미 있어 뺐습니다."
            if note not in self.tpl.warnings:
                self.tpl.warnings.append(note)
            return rest.lstrip()
        return text

    # 상자 안 글자 맞추기 ------------------------------------------------
    def _lines(self, p: ET.Element) -> List[float]:
        """문단의 줄마다 대략 너비(HWPUNIT). 줄바꿈(lineBreak)에서 줄을 나눈다."""
        widths = [0.0]
        for run in children(p, "run"):
            cid = run.get("charPrIDRef", "0")
            for t in children(run, "t"):
                widths[-1] += self.shapes.width(t.text or "", cid)
                for c in t:
                    if local(c.tag) == "lineBreak":
                        widths.append(0.0)
                    widths[-1] += self.shapes.width(c.tail or "", cid)
        return widths

    def _fit_boxes(self, clone: ET.Element):
        """제목 상자·소제목 칸처럼 표 칸에 든 글자가 넘치면, 칸(1행 표)을 본문 폭까지 넓히고
        그래도 넘치면 글자 크기를 줄여 한 줄에 맞춘다. 많이 줄여야 하면 원래 크기로 두고 줄을 바꾼다."""
        def resize(node, key, value):
            old = node.get(key)
            self.size += len(value) - (_attr_size(old) if old is not None else -len(key) - 4)
            node.set(key, value)

        parent = {c: p for p in clone.iter() for c in p}
        for tc in [el for el in clone.iter() if local(el.tag) == "tc"]:
            sub, csz = first_child(tc, "subList"), first_child(tc, "cellSz")
            if sub is None or csz is None:
                continue
            paras = [q for q in children(sub, "p") if subtree_text(q).strip()]
            if not paras or any(local(x.tag) == "tbl" for q in paras for x in q.iter()):
                continue
            tbl = tc
            while tbl is not None and local(tbl.tag) != "tbl":
                tbl = parent.get(tbl)
            margin = first_child(tc, "cellMargin") if tc.get("hasMargin") == "1" else None
            if margin is None and tbl is not None:
                margin = first_child(tbl, "inMargin")
            pad = (to_int(margin.get("left")) + to_int(margin.get("right"))) if margin is not None else 0
            avail = (to_int(csz.get("width")) - pad) * FIT_SAFETY
            need = max(w for q in paras for w in self._lines(q))
            if need <= avail or avail <= 0:
                continue
            sz = first_child(tbl, "sz") if tbl is not None else None
            if sz is not None and to_int(tbl.get("rowCnt")) == 1 and self.body_width > 0:
                grow = min(math.ceil((need - avail) / FIT_SAFETY), self.body_width - to_int(sz.get("width")))
                if grow > 0:
                    resize(csz, "width", str(to_int(csz.get("width")) + grow))
                    resize(sz, "width", str(to_int(sz.get("width")) + grow))
                    avail += grow * FIT_SAFETY
            if need <= avail:
                continue
            scale = avail / need
            if scale < FIT_MIN_SCALE:
                continue
            resized = []
            for q in paras:
                for run in children(q, "run"):
                    cid = run.get("charPrIDRef", "0")
                    if cid in self.shapes.info and children(run, "t"):
                        old = self.shapes.info[cid]["height"]
                        resized.append((run, cid, old, int(old * scale) // 10 * 10))
            if any(h < min(old, FIT_MIN_HEIGHT) or h < old * FIT_MIN_SCALE for _, _, old, h in resized):
                continue  # 한 조각이라도 너무 작아지면 원래 크기로 줄바꿈
            for run, cid, _, h in resized:
                resize(run, "charPrIDRef", self.shapes.resized(cid, h))

    def _table_data(self, b):
        """견본 복제나 빈칸 확장 전에 읽기 한도를 확인한다."""
        header = b.get("header", [])
        rows = b.get("rows", [])
        if not isinstance(header, list) or not isinstance(rows, list) or not all(isinstance(r, list) for r in rows):
            raise FillError("bad_value", "표 header는 목록(여러 줄 머리행이면 행 목록), rows는 행 목록이어야 합니다.")
        head_rows = header if header and all(isinstance(h, list) for h in header) else ([header] if header else [])
        if any(isinstance(v, list) for h in head_rows for v in h):
            raise FillError("bad_value", "header 안에 목록과 값을 섞어 쓸 수 없습니다.")
        nrows = len(head_rows) + len(rows)
        ncols = max((len(r) for r in head_rows + rows), default=0)
        if nrows > MAX_TABLE_ROWS or ncols > MAX_TABLE_COLS:
            raise FillError("bad_value", f"머리행 포함 표 크기는 {MAX_TABLE_ROWS}행·{MAX_TABLE_COLS}열까지입니다.")
        # reader는 실제 격자 외에 행 배열도 한도에 포함한다.
        if self.grid_cells + nrows * (ncols + 1) > MAX_GRID_CELLS:
            raise FillError("bad_value", f"데이터 표의 전체 격자가 {MAX_GRID_CELLS}칸을 넘습니다.")
        data = [list(r) for r in head_rows + rows]
        for i, row in enumerate(data, 1):
            for j, v in enumerate(row, 1):
                if v is not None and (not isinstance(v, (str, int, float)) or isinstance(v, float) and not math.isfinite(v)):
                    raise FillError("bad_value", f"표 {i}행 {j}열에 객체·목록이나 유한하지 않은 숫자를 쓸 수 없습니다.")
        if ncols == 0:
            raise FillError("bad_value", "표에 header나 rows가 있어야 합니다.")
        self.grid_cells += nrows * (ncols + 1)
        return data, len(head_rows), ncols

    @staticmethod
    def _proto(cells, j, span, ncols):
        """첫 열·가운데 열·끝 열의 테두리가 다를 수 있어 위치에 맞는 것을 쓴다."""
        if ncols == 1 or len(cells) == 1 or j == 0:
            return cells[0]
        if j + span == ncols:
            return cells[-1]
        return cells[1] if len(cells) > 2 else cells[0]

    def _cost(self, el, values, omit=(), role=None, text=None):
        if el in self.costs:
            return self.costs[el]

        # 표 틀·행·칸을 따로 잰다. 반복할 부분은 빼되 부모 태그가 축약되지 않게 한다.
        padding = 0

        def sample(node):
            nonlocal padding
            clone = ET.Element(node.tag, node.attrib)
            clone.text, clone.tail = node.text, node.tail
            for child in node:
                if child not in omit:
                    clone.append(sample(child))
                elif not clone.text:
                    clone.text = " "
                    padding += 1
            return clone

        clean = sample(el)
        if local(el.tag) == "tc":
            set_cell_text(clean, "")
        elif local(el.tag) == "p":
            clean.set("pageBreak", "0")

        drop_linesegs(clean)
        counts = Counter()
        if values is not None:
            for p in clean.iter():
                if local(p.tag) == "p":
                    _substitute(p, values, role, text, counts)
        tags, size = _expansion(counts, self.prefix_size)
        # 표 틀과 칸을 따로 세면 번호 순서는 달라도 전체 자릿수는 같다.
        # 필드 끝에서 재사용하는 시작 번호는 최소 네 자리만 센다.
        ids = 0
        for node in clean.iter():
            tag = local(node.tag)
            if tag == "p" or (tag in _SHAPE_TAGS and node.get("id") is not None):
                for key in ("id", "instid"):
                    if key == "id" or key in node.attrib:
                        node.set(key, "1001")
                        ids += 1
            elif tag == "fieldBegin":
                node.set("id", "1001")
                ids += 1
            elif tag == "fieldEnd":
                node.set("beginIDRef", "1001")
        # 조각마다 xmlns 선언이 반복되지 않도록 임시 루트 안쪽만 잰다.
        wrapper = ET.Element("root")
        wrapper.append(clean)
        raw = self.tpl.ed.xml_bytes(wrapper).split(b">", 1)[1][:-len(b"</root>")]
        self.costs[el] = (tags + raw.count(b"<"), size + _structural_size(raw, self.known) - padding, ids)
        return self.costs[el]

    def _add_cost(self, cost):
        tags, size, ids = cost
        self.tags += tags
        self.size += size
        if self.closing:
            self.tags += 1
            self.size += self.closing
            self.closing = 0
        for _ in range(ids):
            while self.next_id in self.tpl.ed.used_ids:
                self.next_id += 1
            self.size += len(str(self.next_id)) - 4
            self.next_id += 1

    def _check_cost(self, style, b, data):
        """입력값을 복제하지 않고 치환 횟수와 실제 주소·번호 자릿수까지 센다."""
        sample = self.tpl.samples[style]
        # 추가 키의 값과 빈 태그 축약 여부는 블록마다 달라질 수 있다.
        if self.tpl.keys[style] or data is None:
            self.costs.clear()
        if data is None:
            text = self._drop_repeated_bullet(style, b.get("text", ""))
            # 자동 맞춤으로 줄어들 수 있는 속성값은 맞춤이 끝날 때까지 보류한다.
            if b.get("fit", True) and any(local(e.tag) == "tc" for e in sample.iter()):
                for node in sample.iter():
                    key = {"sz": "width", "cellSz": "width", "run": "charPrIDRef"}.get(local(node.tag))
                    if key and key in node.attrib:
                        self.fit_margin += _attr_size(node.get(key))
            self._add_cost(self._cost(sample, b, role=self.tpl.markers[style], text=text))
            self._limits()
            return

        rows, nhead, ncols = data
        tbl = self.tpl.data_table(style)
        trs = children(tbl, "tr")
        spans, widths, heights = self._layout(tbl, b, *data)
        self._add_cost(self._cost(sample, b, set(trs)))

        def digits(node, key, value):
            # 견본 속성이 없으면 공백·이름·등호·따옴표도 새로 붙는다.
            old = node.get(key)
            return len(str(value)) - (_attr_size(old) if old is not None else -len(key) - 4)

        self.size += digits(tbl, "rowCnt", len(rows)) + digits(tbl, "colCnt", ncols)
        sz = first_child(tbl, "sz")
        if sz is not None and sum(heights):
            self.size += digits(sz, "height", sum(heights))
        prototypes = [children(tr, "tc") for tr in trs[:2]]
        row_costs = [self._cost(tr, None, set(cells)) for tr, cells in zip(trs, prototypes)]
        bases = {}
        for r, row in enumerate(rows):
            index = 0 if r < nhead else 1
            self._add_cost(row_costs[index])
            for j, v in enumerate(row):
                if spans is not None and (r, j) not in spans:
                    continue
                rs, cs = spans[r, j] if spans is not None else (1, 1)
                tc = self._proto(prototypes[index], j, cs, ncols)
                if tc not in bases:
                    addr, span, csz = (first_child(tc, tag) for tag in ("cellAddr", "cellSpan", "cellSz"))
                    if addr is None or span is None or (sz is not None and csz is None):
                        raise FillError("bad_template", "표 견본 칸에 주소·병합 범위 또는 크기가 없습니다.")
                    base = sum(digits(el, key, 0) for el, key in (
                        (addr, "rowAddr"), (addr, "colAddr"), (span, "rowSpan"), (span, "colSpan")))
                    if csz is not None:
                        base += digits(csz, "width", 0) + digits(csz, "height", 0)
                    bases[tc] = base, csz is not None, self._cost(tc, None)
                base, has_size, cost = bases[tc]
                self._add_cost(cost)
                extra = len(str(r)) + len(str(j)) + len(str(rs)) + len(str(cs)) - 4
                if has_size:
                    extra += len(str(sum(widths[j:j + cs]))) + len(str(sum(heights[r:r + rs]))) - 2
                self.size += base + extra
                self.size_margin += extra  # 한 자리 주소만 셌을 때와의 차이(진단용)
                if v is not None and v != "":
                    text = str(v).replace("\r\n", "\n").replace("\r", "\n")
                    self.tags += 1 + text.count("\n")
                    added = len(b"</t>") + self.prefix_size - 2 + xml_text_size(text, self.prefix_size)
                    self.size += added
            self._limits()

    def _layout(self, tbl, b, data, nhead, ncols):
        trs = children(tbl, "tr")
        for row in data:
            row.extend([""] * (ncols - len(row)))
        widths = b.get("widths", [1] * ncols)
        try:
            valid = (isinstance(widths, list) and len(widths) == ncols
                     and all(type(w) in (int, float) and math.isfinite(w) and w > 0 for w in widths)
                     and math.isfinite(sum(widths)))
        except OverflowError:
            valid = False
        if not valid:
            raise FillError("bad_value", f"widths는 합계도 유한한 양수 {ncols}개의 목록이어야 합니다.")
        # 병합이 없으면 희소 입력도 칸마다 주소 사전을 만들지 않는다.
        merged = sum(isinstance(v, str) and v.strip() in (MERGE_LEFT, MERGE_UP) for row in data for v in row)
        # 각 칸은 최소 tc·subList·p·run의 여닫는 태그와 t·주소·병합 범위가 필요하다.
        _check_limits((len(data) * ncols - merged) * 11, 0, 0, 0)
        spans = merge_spans(data) if merged else None
        sz = first_child(tbl, "sz")
        hdr_cells, body_cells = children(trs[0], "tc"), children(trs[1], "tc")
        if not hdr_cells or not body_cells:
            raise FillError("bad_template", "표 견본의 머리행과 본문행에 각각 칸이 있어야 합니다.")
        total = to_int(sz.get("width")) if sz is not None else 0
        if not total:
            total = sum(to_int(first_child(tc, "cellSz").get("width")) for tc in hdr_cells
                        if first_child(tc, "cellSz") is not None) or 40000
        weight = sum(widths)
        col_w = [int(total * (w / weight)) for w in widths]
        if min(col_w) < 100:
            raise FillError("bad_value", "widths 비율로 계산한 열 너비가 최소 100 HWPUNIT(1pt)보다 작습니다.")
        col_w[-1] += total - sum(col_w)

        def height(tc: ET.Element) -> int:
            cs = first_child(tc, "cellSz")
            return to_int(cs.get("height")) if cs is not None else 0

        def row_height(cells: List[ET.Element]) -> int:
            hs = [height(tc) for tc in cells if height(tc) > 0]
            return min(hs) if hs else 0

        # 병합 칸을 견본으로 쓰면 높이가 크게 남으므로 행 높이로 맞춘다(한글이 글자에 맞춰 늘림)
        row_h = [row_height(hdr_cells)] * nhead + [row_height(body_cells)] * (len(data) - nhead)
        return spans, col_w, row_h

    def _table(self, tbl, b, data, nhead, ncols):
        spans, col_w, row_h = self._layout(tbl, b, data, nhead, ncols)
        sz = first_child(tbl, "sz")
        trs = children(tbl, "tr")
        tr_templates = trs[:2]
        hdr_cells, body_cells = [children(tr, "tc") for tr in tr_templates]
        for tr in trs:
            tbl.remove(tr)
        # 행마다 모든 견본 칸을 복제했다가 버리지 않도록 행 서식만 남긴다.
        for tr in tr_templates:
            for tc in children(tr, "tc"):
                tr.remove(tc)
        for r, values in enumerate(data):
            is_head = r < nhead
            tr = copy.deepcopy(tr_templates[0 if is_head else 1])
            cells = hdr_cells if is_head else body_cells
            for j in range(ncols):
                if spans is not None and (r, j) not in spans:
                    continue  # 다른 칸에 합쳐진 자리는 쓰지 않는다(한글 저장 방식)
                rs, cs = spans[r, j] if spans is not None else (1, 1)
                tc = copy.deepcopy(self._proto(cells, j, cs, ncols))
                addr, span, csz = first_child(tc, "cellAddr"), first_child(tc, "cellSpan"), first_child(tc, "cellSz")
                if addr is None or span is None or (sz is not None and csz is None):
                    raise FillError("bad_template", "표 견본 칸에 주소·병합 범위 또는 크기가 없습니다.")
                addr.set("colAddr", str(j))
                addr.set("rowAddr", str(r))
                span.set("colSpan", str(cs))
                span.set("rowSpan", str(rs))
                if csz is not None:
                    csz.set("width", str(sum(col_w[j:j + cs])))
                    csz.set("height", str(sum(row_h[r:r + rs])))
                value = values[j]
                set_cell_text(tc, "" if value is None else str(value))
                tr.append(tc)
            tbl.append(tr)
        self.tpl.ed.expected_tables[tbl] = (len(data), ncols)
        tbl.set("rowCnt", str(len(data)))
        tbl.set("colCnt", str(ncols))
        if sz is not None and sum(row_h):
            sz.set("height", str(sum(row_h)))


MERGE_LEFT, MERGE_UP = "<", "^"


def merge_spans(data: List[List]) -> Dict[Tuple[int, int], Tuple[int, int]]:
    """표 값 격자에서 병합 칸을 찾는다. '<'는 왼쪽 칸과, '^'는 위 칸과 합친다.

    돌려주는 값: 실제로 쓰는 칸 (행, 열) → (행 수, 열 수). 합쳐진 자리는 들어 있지 않다.
    합친 모양은 직사각형이어야 한다(오른쪽으로 '<', 아래로 '^', 그 안쪽은 '<'나 '^').
    """
    def mark(v):
        return v.strip() if isinstance(v, str) and v.strip() in (MERGE_LEFT, MERGE_UP) else None

    nrows, ncols = len(data), len(data[0])
    covered = set()
    spans = {}
    for r in range(nrows):
        for c in range(ncols):
            if (r, c) in covered:
                continue
            m = mark(data[r][c])
            if m is not None:
                where = "왼쪽" if m == MERGE_LEFT else "위"
                raise FillError("bad_value", f"표 {r + 1}행 {c + 1}열의 '{m}'은 합칠 {where} 칸이 없거나, 합친 모양이 직사각형이 아닙니다.")
            cs = 1
            while c + cs < ncols and mark(data[r][c + cs]) == MERGE_LEFT:
                cs += 1
            rs = 1
            while r + rs < nrows and mark(data[r + rs][c]) == MERGE_UP:
                rs += 1
            for rr in range(r, r + rs):
                for cc in range(c, c + cs):
                    if (rr, cc) == (r, c):
                        continue
                    if mark(data[rr][cc]) is None or (rr, cc) in covered:
                        raise FillError("bad_value", f"표 {rr + 1}행 {cc + 1}열: 합친 모양이 직사각형이 아닙니다. "
                                        f"{r + 1}행 {c + 1}열부터 {rs}행×{cs}열 안은 모두 '<'나 '^'여야 합니다.")
                    covered.add((rr, cc))
            spans[(r, c)] = (rs, cs)
    for r in range(nrows):
        if not any((r, c) in spans for c in range(ncols)):
            raise FillError("bad_value", f"표 {r + 1}행이 모두 위 칸과 합쳐져 있습니다. 행을 지우거나 값을 넣어 주세요.")
    return spans


# ---------------------------------------------------------------------------
# 명령
# ---------------------------------------------------------------------------

def make(template: str, content: dict, out: str, preview: Optional[str] = None, json_path=None) -> dict:
    path = resolve_template(template)
    out = output_path(out)
    if preview is not None:
        preview = output_path(preview)
    check_paths(path, out, preview, json_path)
    check_strings(content, "content")
    tpl = Template(path)
    blocks = content.get("blocks")
    if not isinstance(blocks, list) or not blocks:
        raise FillError("bad_content", "content에 blocks 목록이 있어야 합니다.")
    if content.get("title") is not None and not isinstance(content.get("title"), str):
        raise FillError("bad_content", "title은 문자열이어야 합니다.")
    fields = content.get("fields") or {}
    if not isinstance(fields, dict) or any(isinstance(v, (dict, list)) for v in fields.values()):
        raise FillError("bad_content", "fields는 {\"이름\": \"값\"} 형태의 객체여야 합니다.")
    title = content.get("title") or next((b.get("text") for b in blocks if isinstance(b, dict)
                                          and b.get("style") == "제목"), "")
    if not isinstance(title, str) or not title:
        title = "새 문서"
    extra = {}
    if tpl.ed.pkg.has("Contents/content.hpf"):
        hpf = tpl.ed.pkg.read_bytes("Contents/content.hpf").decode("utf-8")
        hpf = re.sub(r"<opf:title>.*?</opf:title>|<opf:title/>",
                     lambda m: f"<opf:title>{escape(title.splitlines()[0][:200])}</opf:title>", hpf, count=1, flags=re.S)
        extra["Contents/content.hpf"] = hpf.encode("utf-8")
    builder = Builder(tpl, fields, extra)
    planned = []
    made: List[ET.Element] = []
    data_tables = 0
    errors = []
    pending_break = False
    for i, b in enumerate(blocks, start=1):
        if not isinstance(b, dict):
            errors.append({"index": i, "error": "bad_value", "message": "블록은 객체여야 합니다."})
            continue
        if str(b.get("style", "")).strip() in PAGE_BREAK:
            unused = sorted(set(b) - {"style"})
            if unused:
                errors.append({"index": i, "error": "bad_value",
                               "message": f"쪽나눔 블록에서 쓰지 않는 키입니다({', '.join(unused)})."})
                continue
            pending_break = True
            continue
        try:
            style, data = builder.plan(b)
            planned.append((i, b, style, data, pending_break))
            pending_break = False
        except FillError as exc:
            errors.append({"index": i, "error": exc.code, "message": exc.message})
    boxes = builder.prepare_boxes(planned, extra)
    for i, b, style, data, page_break in planned:
        try:
            el = builder.block(b, style, data, boxes.pop(i, None))
        except FillError as exc:
            errors.append({"index": i, "error": exc.code, "message": exc.message})
            continue
        if page_break:
            el.set("pageBreak", "1")
        made.append(el)
        if data is not None:
            data_tables += 1
    if errors:
        errors.sort(key=lambda e: e["index"])
        return {"ok": False, "saved": None, "errors": errors, "warnings": tpl.warnings}

    missing_fields = [key for key in tpl.fields if fields.get(key) is None]
    for p in tpl.ed.paragraphs():
        if _substitute(p, fields):
            tpl.ed.touch(p)
    sec, index = tpl.anchor
    root = tpl.ed.roots[sec]
    for k, el in enumerate(made):
        root.insert(index + k, el)

    for name in tpl.ed.dirty:
        _validate_fields(tpl.ed.roots[name], name)
    new_doc = tpl.ed.save(out, extra=extra, preview=preview, json_path=json_path)
    leftover = sorted(set(re.findall(r"\{\{[^{}]+\}\}", "\n".join(p.text for p in new_doc.paragraphs))))
    if pending_break:
        tpl.warnings.append("마지막 '쪽나눔' 뒤에 내용이 없어 쪽나눔을 넣지 않았습니다.")
    unused = sorted(k for k in fields if k not in tpl.fields)
    if unused:
        tpl.warnings.append(f"템플릿에 없는 고정 자리라 쓰지 않은 fields: {', '.join(unused)}"
                            + (f" (이 템플릿의 고정 자리: {', '.join(tpl.fields)})" if tpl.fields else " (이 템플릿에는 고정 자리가 없음)"))
    report = {"ok": True, "saved": out, "blocks": len(made), "data_tables": data_tables,
              "tables": len(new_doc.tables),
              "warnings": tpl.warnings,
              "missing_fields": missing_fields, "leftover_markers": leftover}
    if preview:
        add_preview(report, report, path, out, preview, json_path)
    return report


def cmd_templates(args) -> int:
    result = []
    for name, file in BUILTIN.items():
        info = Template(os.path.join(TEMPLATE_DIR, file)).describe()
        result.append({"name": name, **info})
    if args.format == "json":
        emit_json({"ok": True, "templates": result})
        return 0
    out = ["# 내장 템플릿", ""]
    for t in result:
        out.append(f"## {t['name']}")
        for r in t["roles"]:
            keys = f" (추가 키: {', '.join(r['keys'])})" if r["keys"] else ""
            out.append(f"- `{r['style']}` — {r['kind']}{keys}")
        if t["fields"]:
            out.append(f"- 고정 자리(fields): {', '.join(t['fields'])}")
        out.append("- `쪽나눔` — 다음 블록을 새 쪽에서 시작")
        out.append("")
    emit("\n".join(out))
    return 0


def cmd_roles(args) -> int:
    info = Template(resolve_template(args.file)).describe()
    if args.format == "json":
        emit_json({"ok": True, **info})
        return 0
    out = [f"# 템플릿 역할: {os.path.basename(args.file)}", ""]
    out.extend(f"- `{r['style']}` — {r['kind']}" + (f" (추가 키: {', '.join(r['keys'])})" if r["keys"] else "")
               for r in info["roles"])
    out.append(f"- 고정 자리(fields): {', '.join(info['fields']) or '없음'}")
    out.extend(f"- 주의: {w}" for w in info["warnings"])
    emit("\n".join(out))
    return 0


def cmd_new(args) -> int:
    try:
        with open(args.content, encoding="utf-8-sig") as fh:
            content = json.load(fh)
        if not isinstance(content, dict):
            raise ValueError("최상위는 객체여야 합니다")
    except ValueError as exc:
        return report_error(args, FillError("bad_content", f"내용 파일을 읽지 못했습니다({exc})."), 1)
    try:
        report = make(args.template, content, args.out, args.preview, args.content)
    except FillError as exc:
        return report_error(args, exc, 1)
    if args.format == "json":
        emit_json(report)
    else:
        if not report["saved"]:
            out = ["# 새 문서 만들기 실패 (저장하지 않음)", ""]
            out.extend(f"- 블록 {e['index']}: [{e['error']}] {e['message']}" for e in report["errors"])
        else:
            out = ["# 새 문서 만들기 결과", "", f"- 저장: {report['saved']}",
                   f"- 내용 블록 {report['blocks']}개(쪽나눔 제외), 그중 데이터 표 {report['data_tables']}개"]
            if "error" in report:
                out.append(f"- 실패 [{report['error']}]: {report['message']}")
            if report["missing_fields"]:
                out.append(f"- 값을 주지 않아 비운 고정 자리: {', '.join(report['missing_fields'])}")
            if report["leftover_markers"]:
                out.append(f"- 남은 표시(확인 필요): {', '.join(report['leftover_markers'])}")
            if report.get("preview"):
                out.append(f"- 미리보기: {report['preview']}")
                out.append(preview_summary(report["preview_stats"]))
        out.extend(f"- **주의**: {w}" for w in report["warnings"])
        if report["ok"]:
            out += ["", "한컴오피스에서 열어 글꼴·줄바꿈·쪽 배치를 확인해 주세요."]
        emit("\n".join(out))
    return 2 if "error" in report else (0 if report["ok"] else 1)


def build_parser() -> argparse.ArgumentParser:
    ap = _ArgumentParser(description="템플릿으로 새 HWPX 문서 만들기")
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("templates", help="내장 템플릿과 역할 목록")
    p.add_argument("--format", choices=["md", "json"], default="md")
    p = sub.add_parser("roles", help="템플릿의 역할·고정 자리 확인")
    p.add_argument("file", help="템플릿 .hwpx 경로 또는 내장 템플릿 이름")
    p.add_argument("--format", choices=["md", "json"], default="md")
    p = sub.add_parser("new", help="새 문서 만들기")
    p.add_argument("--template", required=True, help="내장 템플릿 이름(보고서) 또는 .hwpx 경로")
    p.add_argument("--content", required=True, help="내용 JSON 파일")
    p.add_argument("--out", "-o", required=True, help="저장할 .hwpx 경로")
    p.add_argument("--preview", help="미리보기 HTML 경로")
    p.add_argument("--format", choices=["md", "json"], default="md")
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    use_utf8_output()
    args = parse_args(build_parser(), argv)
    if args is None:
        return 1
    try:
        return {"templates": cmd_templates, "roles": cmd_roles, "new": cmd_new}[args.command](args)
    except (HwpxError, FillError) + IO_ERRORS as exc:
        return report_error(args, exc)


if __name__ == "__main__":
    sys.exit(main())
