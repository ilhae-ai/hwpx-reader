#!/usr/bin/env python3
"""템플릿으로 새 HWPX 문서 만들기 (표준 라이브러리만 사용).

템플릿은 한글로 저장한 .hwpx이다. 그 안의 '견본 문단'을 복제해 내용을 채우므로
글꼴·문단 모양·표 테두리는 모두 템플릿(=한컴오피스가 만든 서식) 그대로 쓰인다.

템플릿 표시 규칙
    {{@역할}}   견본 문단. 문단 전체가 그 역할의 서식 견본이 된다(예: "□ {{@□}}", 표 안의 "{{@장}}").
                견본 문단들은 결과에서 빠지고, 첫 견본이 있던 자리에 내용 블록이 차례로 들어간다.
                견본 안의 {{키}}는 블록의 같은 키 값으로 바뀐다(예: 절 번호 {{번호}}).
    {{@표}}     표 견본(2행 이상인 표의 첫 행에 표시). 1행은 머리행, 2행은 본문행 서식이 된다.
                역할 이름은 자유다(예: {{@일정표}}). 표 상자 안 문단(제목 상자 등)은 일반 견본으로 본다.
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
import os
import re
import sys
import xml.etree.ElementTree as ET
from html import escape
from typing import Dict, List, Optional, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
if not os.path.exists(os.path.join(_HERE, "hwpx_core.py")):  # 저장소에서 바로 실행할 때
    sys.path.insert(0, os.path.join(_HERE, "..", "..", "hwpx-reader", "scripts"))

from hwpx_core import HwpxError, children, first_child, load, local, to_int, use_utf8_output  # noqa: E402
from hwpx_fill import (  # noqa: E402
    Editor, FillError, _line_breaks, _pieces, drop_linesegs, emit, emit_json, replace_in, replace_in_paragraph,
    same_file,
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
        ET.SubElement(run, f"{{{ns}}}t").text = text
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

class Template:
    def __init__(self, path: str):
        self.path = path
        self.doc = load(path)
        self.ed = Editor(path, self.doc)
        self.samples: Dict[str, ET.Element] = {}
        self.markers: Dict[str, str] = {}        # 역할 → 문서에 적힌 표시 그대로(공백 포함)
        self.anchor: Optional[Tuple[str, int]] = None
        self.warnings: List[str] = []
        for sec in self.ed.names:
            root = self.ed.roots[sec]
            for p in list(children(root, "p")):
                roles = _ROLE.findall(subtree_text(p))
                if not roles:
                    continue
                distinct = sorted(set(r.strip() for r in roles))
                if len(distinct) > 1:
                    raise HwpxError("bad_template", "한 견본 안에 표시가 여러 개 있습니다("
                                    + ", ".join("{{@" + r + "}}" for r in distinct)
                                    + "). 견본마다 본문의 문단 하나에 따로 두세요. 제목 상자처럼 문서에 한 번만 나오는 곳은 "
                                    "견본 대신 {{제목}}·{{부제}}처럼 @ 없이 고정 자리로 쓰면 됩니다.")
                structural = sorted({local(e.tag) for e in p.iter()} & _STRUCTURAL)
                if structural:
                    raise HwpxError("bad_template", f"'{{{{@{distinct[0]}}}}}' 견본 문단에 쪽 설정·머리말 같은 문서 설정"
                                    f"({', '.join(structural)})이 함께 들어 있어 견본으로 쓸 수 없습니다. 보통 문서의 첫 줄입니다. "
                                    "한글에서 첫 줄은 비워 두거나 고정 내용을 두고, 견본은 그 아래 줄부터 넣으세요.")
                if self.anchor is None:
                    self.anchor = (sec, list(root).index(p))
                if roles[0].strip() not in self.samples:
                    self.samples[roles[0].strip()] = p
                    self.markers[roles[0].strip()] = "{{@" + roles[0] + "}}"
                else:
                    self.warnings.append(f"'{roles[0].strip()}' 견본이 여러 개라 첫 번째만 씁니다.")
                root.remove(p)
                self.ed.dirty.add(sec)
        if self.anchor is None:
            raise HwpxError("bad_template", "템플릿에 견본 문단({{@역할}})이 없습니다.")
        rest = "\n".join(subtree_text(self.ed.roots[s]) for s in self.ed.names)
        self.fields = sorted(set(k.strip() for k in _KEY.findall(rest)))

    def data_table(self, role: str) -> Optional[ET.Element]:
        """데이터 표 견본: 2행 이상인 표의 첫 행에 역할 표시가 있으면 그 표."""
        for el in self.samples[role].iter():
            if local(el.tag) == "tbl":
                trs = children(el, "tr")
                if len(trs) >= 2 and self.markers[role] in subtree_text(trs[0]):
                    return el
        return None

    def is_table(self, role: str) -> bool:
        return self.data_table(role) is not None

    def describe(self) -> dict:
        roles = []
        for role, p in self.samples.items():
            keys = sorted(set(k.strip() for k in _KEY.findall(subtree_text(p))))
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
    def __init__(self, tpl: Template):
        self.tpl = tpl
        header = tpl.ed.pkg.read_bytes(HEADER).decode("utf-8") if tpl.ed.pkg.has(HEADER) else None
        self.shapes = _CharShapes(header)
        self.body_width = _body_width(tpl)
        ids = [to_int(el.get("id")) for s in tpl.ed.names for el in tpl.ed.roots[s].iter()
               if local(el.tag) in _SHAPE_TAGS]
        ids += [to_int(el.get("id")) for p in tpl.samples.values() for el in p.iter() if local(el.tag) in _SHAPE_TAGS]
        self.next_id = max(ids + [1000]) + 1

    def _renumber(self, el: ET.Element):
        """복제한 표·그림에 새 개체 번호를 준다(같은 번호가 겹치지 않게)."""
        for obj in el.iter():
            if local(obj.tag) in _SHAPE_TAGS and obj.get("id") is not None:
                obj.set("id", str(self.next_id))
                if obj.get("instid") is not None:
                    obj.set("instid", str(self.next_id + 1))
                self.next_id += 2

    def block(self, b: dict) -> ET.Element:
        style = str(b.get("style", "")).strip()
        if style not in self.tpl.samples:
            raise FillError("unknown_style", f"'{style}' 견본이 템플릿에 없습니다. 쓸 수 있는 것: {', '.join(self.tpl.samples)}, 쪽나눔")
        clone = copy.deepcopy(self.tpl.samples[style])
        clone.set("pageBreak", "0")
        # 견본의 {{키}}를 먼저 채운다(사용자 글 속 {{…}}가 키로 오인되어 지워지지 않게)
        for key in set(_KEY.findall(subtree_text(clone))):
            value = b.get(key.strip())
            if isinstance(value, (dict, list)):
                raise FillError("bad_value", f"'{style}' 블록의 {key.strip()} 값은 글자나 숫자여야 합니다.")
            replace_in(clone, "{{" + key + "}}", "" if value is None else str(value))
        if self.tpl.is_table(style):
            self._table(clone, style, b)
        else:
            text = b.get("text", "")
            if not isinstance(text, str):
                raise FillError("bad_value", f"'{style}' 블록의 text는 문자열이어야 합니다.")
            text = self._drop_repeated_bullet(style, text)
            replace_in(clone, self.tpl.markers[style], text)
        if not self.tpl.is_table(style) and b.get("fit", True):
            self._fit_boxes(clone)
        drop_linesegs(clone)
        self._renumber(clone)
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
            if sz is not None and to_int(tbl.get("rowCnt")) == 1 and self.body_width:
                grow = int(min(need - avail, self.body_width - to_int(sz.get("width"))) / FIT_SAFETY) + 1
                if grow > 0:
                    csz.set("width", str(to_int(csz.get("width")) + grow))
                    sz.set("width", str(to_int(sz.get("width")) + grow))
                    avail += grow * FIT_SAFETY
            if need <= avail:
                continue
            scale = avail / need
            biggest = max([self.shapes.info[r.get("charPrIDRef", "0")]["height"] for q in paras
                           for r in children(q, "run") if r.get("charPrIDRef", "0") in self.shapes.info] or [0])
            if not biggest or scale < max(FIT_MIN_SCALE, FIT_MIN_HEIGHT / biggest):
                continue
            for q in paras:
                for run in children(q, "run"):
                    cid = run.get("charPrIDRef", "0")
                    if cid in self.shapes.info:
                        height = int(self.shapes.info[cid]["height"] * scale) // 10 * 10
                        run.set("charPrIDRef", self.shapes.resized(cid, height))

    def _table(self, clone: ET.Element, style: str, b: dict):
        tbl = next(el for el in clone.iter() if local(el.tag) == "tbl" and len(children(el, "tr")) >= 2
                   and self.tpl.markers[style] in subtree_text(children(el, "tr")[0]))
        trs = children(tbl, "tr")
        if len(trs) < 2:
            raise FillError("bad_template", "표 견본은 2행(머리행·본문행) 이상이어야 합니다.")
        header = b.get("header") or []
        rows = b.get("rows") or []
        if not isinstance(header, list) or not isinstance(rows, list) or not all(isinstance(r, list) for r in rows):
            raise FillError("bad_value", "표 header는 목록(여러 줄 머리행이면 행 목록), rows는 행 목록이어야 합니다.")
        head_rows = header if header and all(isinstance(h, list) for h in header) else ([header] if header else [])
        if any(isinstance(v, list) for h in head_rows for v in h):
            raise FillError("bad_value", "header 안에 목록과 값을 섞어 쓸 수 없습니다.")
        data = [list(r) for r in head_rows + rows]
        ncols = max([len(r) for r in data] + [0])
        if ncols == 0:
            raise FillError("bad_value", "표에 header나 rows가 있어야 합니다.")
        for r in data:
            r.extend([""] * (ncols - len(r)))
        widths = b.get("widths") or [1] * ncols
        if len(widths) != ncols or not all(isinstance(w, (int, float)) and w > 0 for w in widths):
            raise FillError("bad_value", f"widths는 양수 {ncols}개여야 합니다.")
        spans = merge_spans(data)
        sz = first_child(tbl, "sz")
        hdr_cells, body_cells = children(trs[0], "tc"), children(trs[1], "tc")
        total = to_int(sz.get("width")) if sz is not None else 0
        if not total:
            total = sum(to_int(first_child(tc, "cellSz").get("width")) for tc in hdr_cells
                        if first_child(tc, "cellSz") is not None) or 40000
        col_w = [int(total * w / sum(widths)) for w in widths]
        col_w[-1] += total - sum(col_w)

        def proto(cells: List[ET.Element], j: int, span: int) -> ET.Element:
            """칸 견본: 첫 열·가운데 열·끝 열의 테두리가 다를 수 있어 위치에 맞는 것을 쓴다."""
            if ncols == 1 or len(cells) == 1 or j == 0:
                return cells[0]
            if j + span - 1 == ncols - 1:
                return cells[-1]
            return cells[1] if len(cells) > 2 else cells[0]

        def height(tc: ET.Element) -> int:
            cs = first_child(tc, "cellSz")
            return to_int(cs.get("height")) if cs is not None else 0

        def row_height(cells: List[ET.Element]) -> int:
            hs = [height(tc) for tc in cells if height(tc) > 0]
            return min(hs) if hs else 0

        tr_templates = (trs[0], trs[1])
        # 병합 칸을 견본으로 쓰면 높이가 크게 남으므로 행 높이로 맞춘다(한글이 글자에 맞춰 늘림)
        row_h = [row_height(hdr_cells) if r < len(head_rows) else row_height(body_cells) for r in range(len(data))]
        for tr in trs:
            tbl.remove(tr)
        for r, values in enumerate(data):
            is_head = r < len(head_rows)
            tr = copy.deepcopy(tr_templates[0 if is_head else 1])
            for tc in children(tr, "tc"):
                tr.remove(tc)
            cells = hdr_cells if is_head else body_cells
            for j in range(ncols):
                if (r, j) not in spans:
                    continue  # 다른 칸에 합쳐진 자리는 쓰지 않는다(한글 저장 방식)
                rs, cs = spans[(r, j)]
                tc = copy.deepcopy(proto(cells, j, cs))
                addr, span, csz = first_child(tc, "cellAddr"), first_child(tc, "cellSpan"), first_child(tc, "cellSz")
                if addr is not None:
                    addr.set("colAddr", str(j))
                    addr.set("rowAddr", str(r))
                if span is not None:
                    span.set("colSpan", str(cs))
                    span.set("rowSpan", str(rs))
                if csz is not None:
                    csz.set("width", str(sum(col_w[j:j + cs])))
                    csz.set("height", str(sum(row_h[r:r + rs])))
                value = values[j]
                set_cell_text(tc, "" if value is None else str(value))
                tr.append(tc)
            tbl.append(tr)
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

def _plain_text(b: dict) -> str:
    """미리보기 글(PrvText)용 블록 글자. 블록 검사를 통과한 뒤 부르지만 형식이 달라도 오류를 내지 않는다."""
    if isinstance(b.get("text"), str) and b["text"]:
        return b["text"]
    head = b.get("header")
    if isinstance(head, list) and head and isinstance(head[0], list):
        head = head[0]
    return " | ".join(str(x) for x in head) if isinstance(head, list) else ""


def make(template: str, content: dict, out: str, preview: Optional[str] = None) -> dict:
    tpl = Template(resolve_template(template))
    blocks = content.get("blocks")
    if not isinstance(blocks, list) or not blocks:
        raise FillError("bad_content", "content에 blocks 목록이 있어야 합니다.")
    if content.get("title") is not None and not isinstance(content.get("title"), str):
        raise FillError("bad_content", "title은 문자열이어야 합니다.")
    fields = content.get("fields") or {}
    if not isinstance(fields, dict) or any(isinstance(v, (dict, list)) for v in fields.values()):
        raise FillError("bad_content", "fields는 {\"이름\": \"값\"} 형태의 객체여야 합니다.")
    builder = Builder(tpl)
    made: List[ET.Element] = []
    data_tables = 0
    errors = []
    pending_break = False
    plain: List[str] = []
    for i, b in enumerate(blocks, start=1):
        if not isinstance(b, dict):
            errors.append({"index": i, "error": "bad_value", "message": "블록은 객체여야 합니다."})
            continue
        if str(b.get("style", "")).strip() in PAGE_BREAK:
            pending_break = True
            continue
        try:
            el = builder.block(b)
        except FillError as exc:
            errors.append({"index": i, "error": exc.code, "message": exc.message})
            continue
        if pending_break:
            el.set("pageBreak", "1")
            pending_break = False
        made.append(el)
        if builder.tpl.is_table(str(b.get("style", "")).strip()):
            data_tables += 1
        plain.append(_plain_text(b))
    if errors:
        return {"ok": False, "saved": None, "errors": errors}

    sec, index = tpl.anchor
    root = tpl.ed.roots[sec]
    for k, el in enumerate(made):
        root.insert(index + k, el)
    missing_fields = []
    for key in tpl.fields:
        value = fields.get(key)
        if value is None:
            missing_fields.append(key)
            value = ""
        for s in tpl.ed.names:
            for p in tpl.ed.roots[s].iter():
                if local(p.tag) == "p" and replace_in_paragraph(p, "{{" + key + "}}", str(value), True):
                    tpl.ed.dirty.add(s)
                    drop_linesegs(p)

    title = content.get("title") or next((b.get("text") for b in blocks if b.get("style") == "제목"), "") or "새 문서"
    extra = {}
    if tpl.ed.pkg.has("Contents/content.hpf"):
        hpf = tpl.ed.pkg.read_bytes("Contents/content.hpf").decode("utf-8")
        hpf = re.sub(r"<opf:title>.*?</opf:title>|<opf:title/>",
                     lambda m: f"<opf:title>{escape(title.splitlines()[0][:200])}</opf:title>", hpf, count=1, flags=re.S)
        extra["Contents/content.hpf"] = hpf.encode("utf-8")
    if tpl.ed.pkg.has("Preview/PrvText.txt"):
        extra["Preview/PrvText.txt"] = "\r\n".join(plain)[:1000].encode("utf-8")
    header = builder.shapes.patched()
    if header is not None:
        extra[HEADER] = header.encode("utf-8")
    drop = {"Preview/PrvImage.png"}
    tpl.ed.save(out, extra=extra, drop=drop)

    try:
        new_doc = load(out)
    except HwpxError as exc:
        os.remove(out)
        raise HwpxError("save_failed", f"만든 파일을 다시 읽지 못해 지웠습니다: {exc.message}")
    leftover = sorted(set(re.findall(r"\{\{[^{}]+\}\}", "\n".join(p.text for p in new_doc.paragraphs))))
    if pending_break:
        tpl.warnings.append("마지막 '쪽나눔' 뒤에 내용이 없어 쪽나눔을 넣지 않았습니다.")
    unused = sorted(k for k in fields if k not in tpl.fields)
    if unused:
        tpl.warnings.append(f"템플릿에 없는 고정 자리라 쓰지 않은 fields: {', '.join(unused)}"
                            + (f" (이 템플릿의 고정 자리: {', '.join(tpl.fields)})" if tpl.fields else " (이 템플릿에는 고정 자리가 없음)"))
    report = {"ok": True, "saved": os.path.abspath(out), "blocks": len(made), "data_tables": data_tables,
              "tables": len(new_doc.tables),
              "warnings": tpl.warnings,
              "missing_fields": missing_fields, "leftover_markers": leftover}
    if preview:
        import hwpx_preview
        html_text, st = hwpx_preview.render(out)
        os.makedirs(os.path.dirname(os.path.abspath(preview)), exist_ok=True)
        with open(preview, "w", encoding="utf-8") as fh:
            fh.write(html_text)
        report["preview"] = os.path.abspath(preview)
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
        template_path = resolve_template(args.template)
    except FillError as exc:
        emit(f"사용법 오류 [{exc.code}]: {exc.message}")
        return 1
    if same_file(args.out, template_path):
        emit("템플릿을 덮어쓰지 않습니다. -o에 다른 파일 이름을 주세요.")
        return 1
    try:
        with open(args.content, encoding="utf-8-sig") as fh:
            content = json.load(fh)
        if not isinstance(content, dict):
            raise ValueError("최상위는 객체여야 합니다")
    except (OSError, ValueError) as exc:
        emit(f"사용법 오류 [bad_content]: 내용 파일을 읽지 못했습니다: {exc}")
        return 1
    try:
        report = make(args.template, content, args.out, args.preview)
    except FillError as exc:
        report = {"ok": False, "saved": None, "errors": [{"index": 0, "error": exc.code, "message": exc.message}]}
    if args.format == "json":
        emit_json(report)
    else:
        if not report["ok"]:
            out = ["# 새 문서 만들기 실패 (저장하지 않음)", ""]
            out.extend(f"- 블록 {e['index']}: [{e['error']}] {e['message']}" for e in report["errors"])
        else:
            out = ["# 새 문서 만들기 결과", "", f"- 저장: {report['saved']}",
                   f"- 내용 블록 {report['blocks']}개(쪽나눔 제외), 그중 데이터 표 {report['data_tables']}개"]
            if report["missing_fields"]:
                out.append(f"- 값을 주지 않아 비운 고정 자리: {', '.join(report['missing_fields'])}")
            if report["leftover_markers"]:
                out.append(f"- 남은 표시(확인 필요): {', '.join(report['leftover_markers'])}")
            out.extend(f"- 주의: {w}" for w in report["warnings"])
            if report.get("preview"):
                out.append(f"- 미리보기: {report['preview']}")
            out += ["", "한컴오피스에서 열어 글꼴·줄바꿈·쪽 배치를 확인해 주세요."]
        emit("\n".join(out))
    return 0 if report["ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="템플릿으로 새 HWPX 문서 만들기")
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
    args = build_parser().parse_args(argv)
    try:
        return {"templates": cmd_templates, "roles": cmd_roles, "new": cmd_new}[args.command](args)
    except (HwpxError, FillError) as exc:
        if args.format == "json":
            emit_json({"ok": False, "error": exc.code, "message": exc.message})
        else:
            emit(f"실패 [{exc.code}]: {exc.message}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
