#!/usr/bin/env python3
"""HWPX 양식 채우기 (표준 라이브러리만 사용).

원본 서식은 그대로 두고 채울 자리의 글자만 바꿔 새 .hwpx로 저장한다.

사용법:
    python3 hwpx_fill.py slots 양식.hwpx                      # 채울 자리 목록(+ 바로 쓸 수 있는 JSON 예시)
    python3 hwpx_fill.py fill  양식.hwpx --values 값.json -o 결과.hwpx [--preview 결과_미리보기.html]

값 JSON (목록 또는 {"fills": [...]}) — 항목마다 대상 하나와 value:
    {"label": "성명", "value": "홍길동"}               표에서 '성명' 칸의 오른쪽(없으면 아래) 칸
    {"label": "성명", "table": 2, "value": "…"}         같은 이름표가 여러 표에 있을 때 표 지정
    {"cell": "표 2 (1,3)", "value": "…"}                표 번호와 행·열(1부터). slots 출력 그대로
    {"name": "신청인", "value": "…"}                    이름 붙은 칸 또는 누름틀
    {"find": "○○○", "value": "홍길동", "all": false}   본문 글자 바꾸기(기본: 첫 번째만)
    {"find": "□ 예", "value": "■ 예"}                  체크박스 표시
값 안의 줄바꿈(\\n)은 칸 안에서 새 문단이 된다. 글자가 이미 있는 칸을 덮어쓰려면 "overwrite": true.

종료 코드: 0 저장함, 1 채우지 못한 항목이 있어 저장하지 않음(또는 사용법 오류), 2 읽기·저장 실패
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from typing import Dict, List, Optional, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
if not os.path.exists(os.path.join(_HERE, "hwpx_core.py")):  # 저장소에서 바로 실행할 때
    sys.path.insert(0, os.path.join(_HERE, "..", "..", "hwpx-reader", "scripts"))

from hwpx_core import (  # noqa: E402
    MAX_FILE_BYTES, Document, HwpxError, Package, _parse_xml, children, first_child, load, local, to_int,
    unscript, use_utf8_output,
)
import hwpx_analyze  # noqa: E402

_OBJECTS = {"tbl", "pic", "equation", "rect", "ellipse", "polygon", "arc", "curve", "connectLine",
            "line", "container", "textart", "ole"}


def norm(text: str) -> str:
    return re.sub(r"[\s:：]", "", unscript(hwpx_analyze.strip_markers(text or "")))


def emit(text: str):
    sys.stdout.write(text.rstrip("\n") + "\n")


def emit_json(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


# ---------------------------------------------------------------------------
# 섹션 XML 편집기
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# 문단 글자 바꾸기 (양식 채우기·새 문서 만들기 공용)
# ---------------------------------------------------------------------------

def _pieces(p: ET.Element) -> List[Tuple[ET.Element, str, ET.Element]]:
    """문단에 직접 속한 글자 조각 (담은 요소, 'text'|'tail', 소속 hp:t). 표 안 문단은 제외."""
    pieces = []
    for run in children(p, "run"):
        for t in children(run, "t"):
            pieces.append((t, "text", t))
            pieces.extend((c, "tail", t) for c in t)
    return pieces


def same_file(a: str, b: str) -> bool:
    """두 경로가 같은 파일인지. 대소문자를 가리지 않는 디스크(macOS·Windows)와 바로가기 경로도 같은 파일로 본다."""
    if os.path.realpath(a) == os.path.realpath(b):
        return True
    try:
        return os.path.exists(a) and os.path.exists(b) and os.path.samefile(a, b)
    except OSError:
        return False


def _line_breaks(holder: ET.Element, attr: str, t: ET.Element):
    """조각 글자의 \n을 한글 줄바꿈 요소(hp:lineBreak)로 바꾼다."""
    text = getattr(holder, attr) or ""
    if "\n" not in text:
        return
    parts = text.split("\n")
    setattr(holder, attr, parts[0])
    index = 0 if attr == "text" else list(t).index(holder) + 1
    ns = t.tag[1:].split("}")[0] if t.tag.startswith("{") else ""
    for part in reversed(parts[1:]):
        br = ET.Element(f"{{{ns}}}lineBreak" if ns else "lineBreak")
        br.tail = part
        t.insert(index, br)


def paragraph_text(p: ET.Element) -> str:
    return "".join(getattr(h, a) or "" for h, a, _ in _pieces(p))


def find_hits(p: ET.Element, find: str) -> List[int]:
    """문단 글자에서 find가 나오는 위치(겹치지 않게). 줄바꿈·탭 같은 요소를 사이에 둔 일치는 뺀다
    (글자만 바꾸면 요소가 엉뚱한 자리에 남는다)."""
    pieces = _pieces(p)
    texts = [getattr(h, a) or "" for h, a, _ in pieces]
    joined = "".join(texts)
    if not find or find not in joined:
        return []
    walls, pos = [], 0
    for (_, attr, _), tx in zip(pieces, texts):
        if attr == "tail":
            walls.append(pos)
        pos += len(tx)
    hits = []
    i = joined.find(find)
    while i >= 0:
        if any(i < w < i + len(find) for w in walls):
            i = joined.find(find, i + 1)
            continue
        hits.append(i)
        i = joined.find(find, i + len(find))
    return hits


def replace_in_paragraph(p: ET.Element, find: str, value: str, every: bool, only: Optional[int] = None) -> int:
    """문단에서 find를 value로 바꾼다. every면 모두, 아니면 첫 번째만, only가 있으면 그 순번(0부터)만."""
    hits = find_hits(p, find)
    if only is not None:
        hits = hits[only:only + 1]
    elif not every:
        hits = hits[:1]
    if not hits:
        return 0
    pieces = _pieces(p)
    texts = [getattr(h, a) or "" for h, a, _ in pieces]
    starts, pos = [], 0
    for tx in texts:
        starts.append(pos)
        pos += len(tx)
    touched = []
    for hit in reversed(hits):          # 뒤에서부터 바꿔야 앞쪽 위치가 유지된다
        end = hit + len(find)
        first = True
        for k, (holder, attr, _) in enumerate(pieces):
            a, b = starts[k], starts[k] + len(texts[k])
            if b <= hit or a >= end or a == b:
                continue
            lo, hi = max(hit, a) - a, min(end, b) - a
            texts[k] = texts[k][:lo] + (value if first else "") + texts[k][hi:]
            if first:
                touched.append(k)
            first = False
            setattr(holder, attr, texts[k])
    if "\n" in value:
        for k in touched:
            _line_breaks(*pieces[k])
    return len(hits)


def replace_in(el: ET.Element, find: str, value: str, every: bool = True) -> int:
    """el 아래 모든 문단(표 안 포함)에서 바꾼다."""
    return sum(replace_in_paragraph(p, find, value, every) for p in el.iter() if local(p.tag) == "p")


def drop_linesegs(el: ET.Element):
    for p in el.iter():
        for seg in [c for c in p if local(c.tag) == "linesegarray"]:
            p.remove(seg)


class Editor:
    """섹션 XML을 트리로 고친 뒤, 원래 머리(XML 선언·루트 태그의 네임스페이스 선언)를 그대로 살려 저장한다."""

    def __init__(self, path: str, doc: Document):
        self.path = path
        self.doc = doc
        self.pkg = Package(path)
        self.names = self.pkg.section_names()
        self.raw: Dict[str, bytes] = {}
        self.roots: Dict[str, ET.Element] = {}
        self.parents: Dict[ET.Element, ET.Element] = {}
        self.dirty: set = set()
        self.owner: Dict[ET.Element, str] = {}
        for name in self.names:
            data = self.pkg.read_bytes(name)
            for prefix, uri in re.findall(rb'xmlns:([A-Za-z_][\w.\-]*)="([^"]+)"', data):
                ET.register_namespace(prefix.decode(), uri.decode())
            if re.search(rb'\sxmlns="', data[:4096]):
                raise HwpxError("unsupported", f"{name}에 기본 네임스페이스가 있어 안전하게 고칠 수 없습니다.")
            root = _parse_xml(data, name)
            self.raw[name], self.roots[name] = data, root
            for parent in root.iter():
                for child in parent:
                    self.parents[child] = parent
                    self.owner[child] = name
        # 표 번호: 읽기 스킬(hwpx_core)과 같은 문서 순서
        self.tables = [el for name in self.names for el in self.roots[name].iter() if local(el.tag) == "tbl"]
        self.tables_match = len(self.tables) == len(doc.tables) and all(
            to_int(el.get("rowCnt")) == t.rows for el, t in zip(self.tables, doc.tables))

    # 공통 ---------------------------------------------------------------
    def touch(self, el: ET.Element):
        """el이 속한 문단들의 줄 배치 캐시(linesegarray)를 지워 한글이 다시 계산하게 한다."""
        self.dirty.add(self.owner.get(el, self.names[0]))
        node = el
        while node is not None:
            if local(node.tag) == "p":
                for seg in [c for c in node if local(c.tag) == "linesegarray"]:
                    node.remove(seg)
            node = self.parents.get(node)

    def _new(self, like: ET.Element, name: str, attrib=None) -> ET.Element:
        ns = like.tag[1:].split("}")[0] if like.tag.startswith("{") else ""
        el = ET.Element(f"{{{ns}}}{name}" if ns else name, attrib or {})
        return el

    def _register(self, parent: ET.Element, child: ET.Element):
        for el in child.iter():
            self.owner[el] = self.owner.get(parent, self.names[0])
        self.parents[child] = parent
        for p in child.iter():
            for c in p:
                self.parents[c] = p

    # 표 칸 ----------------------------------------------------------------
    def cell(self, table: int, row: int, col: int) -> ET.Element:
        if not self.tables_match:
            raise FillError("table_mismatch", "표 번호를 읽기 결과와 맞출 수 없어 칸 지정을 쓸 수 없습니다. find로 바꿔 주세요.")
        if not 1 <= table <= len(self.tables):
            raise FillError("not_found", f"표 {table}이(가) 없습니다(1~{len(self.tables)}).")
        for tr in children(self.tables[table - 1], "tr"):
            for tc in children(tr, "tc"):
                addr = first_child(tc, "cellAddr")
                if addr is not None and to_int(addr.get("rowAddr")) == row - 1 and to_int(addr.get("colAddr")) == col - 1:
                    return tc
        raise FillError("not_found", f"표 {table} ({row},{col}) 칸이 없습니다(병합으로 가려진 칸일 수 있음).")

    def set_cell(self, tc: ET.Element, value: str, overwrite: bool) -> str:
        sub = first_child(tc, "subList")
        if sub is None:
            raise FillError("unsupported", "칸 안에 글 영역(subList)이 없습니다.")
        if any(local(el.tag) in _OBJECTS for el in sub.iter()):
            raise FillError("has_objects", "칸 안에 표·그림 같은 개체가 있어 글자만 바꿀 수 없습니다.")
        before = "\n".join(
            "".join(x for t in p.iter() if local(t.tag) == "t" for x in [t.text or ""] + [c.tail or "" for c in t])
            for p in children(sub, "p")).strip()
        if before and not overwrite:
            raise FillError("not_empty", f"이미 글자가 있는 칸입니다(현재: {before[:40]}). 덮어쓰려면 \"overwrite\": true.")
        paras = children(sub, "p")
        if not paras:
            raise FillError("unsupported", "칸 안에 문단이 없습니다.")
        first = paras[0]
        for extra in paras[1:]:
            sub.remove(extra)
        runs = children(first, "run")
        if runs:
            run = runs[0]
            for extra in runs[1:]:
                first.remove(extra)
        else:
            run = self._new(first, "run", {"charPrIDRef": "0"})
            first.insert(0, run)
            self._register(first, run)
        for c in list(run):
            run.remove(c)
        self.touch(first)
        lines = value.split("\n")
        t = self._new(run, "t")
        t.text = lines[0]
        run.append(t)
        self._register(run, t)
        index = list(sub).index(first)
        for i, line in enumerate(lines[1:], start=1):
            clone = copy.deepcopy(first)
            for tt in clone.iter():
                if local(tt.tag) == "t":
                    tt.text = line
            sub.insert(index + i, clone)
            self._register(sub, clone)
        return before

    # 누름틀 ---------------------------------------------------------------
    def fields(self, name: str) -> List[Tuple[ET.Element, ET.Element]]:
        """(문단, fieldBegin) 목록."""
        found = []
        for sec in self.names:
            for p in self.roots[sec].iter():
                if local(p.tag) != "p":
                    continue
                for run in children(p, "run"):
                    for ctrl in children(run, "ctrl"):
                        for fb in children(ctrl, "fieldBegin"):
                            if fb.get("name") == name:
                                found.append((p, fb))
        return found

    def set_field(self, p: ET.Element, begin: ET.Element, value: str) -> str:
        """fieldBegin과 fieldEnd 사이의 글자를 value로 바꾼다(같은 문단 안)."""
        texts: List[ET.Element] = []
        inside = False
        anchor_run = None
        anchor_ctrl = None
        for run in children(p, "run"):
            for c in list(run):
                name = local(c.tag)
                if name == "ctrl":
                    if any(fb is begin for fb in c):
                        inside, anchor_run, anchor_ctrl = True, run, c
                        continue
                    if inside and any(local(x.tag) == "fieldEnd" for x in c):
                        inside = False
                elif inside and name == "t":
                    texts.append(c)
            if anchor_run is not None and not inside:
                break
        before = "".join("".join(t.itertext()) for t in texts)
        if texts:
            for i, t in enumerate(texts):
                for c in list(t):
                    t.remove(c)
                t.text = value if i == 0 else ""
        else:
            t = self._new(anchor_run, "t")
            t.text = value
            anchor_run.insert(list(anchor_run).index(anchor_ctrl) + 1, t)
            self._register(anchor_run, t)
        self.touch(p)
        return before

    # 글자 바꾸기 ----------------------------------------------------------
    def paragraphs(self):
        for sec in self.names:
            for p in self.roots[sec].iter():
                if local(p.tag) == "p":
                    yield p

    def replace(self, find: str, value: str, every: bool, nth: Optional[int] = None) -> int:
        """문단 안의 글자를 서식 조각(run)에 걸쳐서도 찾아 바꾼다. 바뀐 글자는 첫 조각의 서식을 따른다.
        nth(1부터)를 주면 문서 전체에서 그 번째 것만 바꾼다."""
        count = 0
        if nth is not None:
            seen = 0
            for p in self.paragraphs():
                n = len(find_hits(p, find))
                if seen + n >= nth:
                    replace_in_paragraph(p, find, value, False, only=nth - seen - 1)
                    self.touch(p)
                    return 1
                seen += n
            return 0
        for p in self.paragraphs():
            n = replace_in_paragraph(p, find, value, every)
            if n:
                count += n
                self.touch(p)
                if not every:
                    return count
        return count

    # 저장 ------------------------------------------------------------------
    def serialize(self, name: str) -> bytes:
        text = self.raw[name].decode("utf-8")
        m = re.search(r"<(?![?!])[^>]*>", text)
        head = text[:m.end()]
        body = ET.tostring(self.roots[name], encoding="unicode")
        qname = re.match(r"<([^\s>/]+)", m.group(0)).group(1)
        if not body.startswith("<" + qname):
            raise HwpxError("save_failed", f"{name}의 루트 태그 이름이 바뀌어 저장을 중단했습니다.")
        return (head + body[body.index(">") + 1:]).encode("utf-8")

    def save(self, out: str, extra: Optional[Dict[str, bytes]] = None, drop: Optional[set] = None):
        """바뀐 섹션(+ extra로 바꿀 항목)을 반영해 새 파일로 저장. drop의 항목은 뺀다."""
        changed = {name: self.serialize(name) for name in self.dirty}
        changed.update(extra or {})
        infos = [i for i in self.pkg.zf.infolist() if i.filename not in (drop or set())]
        infos.sort(key=lambda i: i.filename != "mimetype")  # mimetype은 맨 앞
        folder = os.path.dirname(os.path.abspath(out))
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(suffix=".hwpx", dir=folder)
        os.close(fd)
        try:
            with zipfile.ZipFile(tmp, "w") as z:
                for info in infos:
                    data = changed.get(info.filename)
                    if data is None:
                        data = self.pkg.read_bytes(info.filename, limit=MAX_FILE_BYTES)
                    new = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                    new.compress_type = zipfile.ZIP_STORED if info.filename == "mimetype" else info.compress_type
                    new.external_attr = info.external_attr
                    z.writestr(new, data)
            umask = os.umask(0)
            os.umask(umask)
            os.chmod(tmp, 0o666 & ~umask)   # 임시 파일은 0600으로 만들어지므로 보통 파일 권한으로 바꾼다
            os.replace(tmp, out)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)


class FillError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------------------
# 대상 찾기
# ---------------------------------------------------------------------------

def find_label(doc: Document, label: str, table: Optional[int]) -> List[Tuple[int, int, int]]:
    """이름표 칸 → 채울 칸(표 번호, 행, 열; 1부터) 후보."""
    want = norm(label)
    result = []
    for t in doc.tables:
        if table and t.number != table:
            continue
        grid, mmap = t.grid(), t.merge_map()
        for c in t.cells:
            if norm(c["text"]) != want:
                continue
            r, k = c["row"], c["col"] + c["colspan"]
            if k < len(grid[r]) and mmap[r][k] == "cell":
                result.append((t.number, r + 1, k + 1))
                continue
            r2 = c["row"] + c["rowspan"]
            if r2 < len(grid) and mmap[r2][c["col"]] == "cell":
                result.append((t.number, r2 + 1, c["col"] + 1))
    return result


def parse_cell_ref(ref: str) -> Tuple[int, int, int]:
    m = re.fullmatch(r"\s*표\s*(\d+)\s*\(\s*(\d+)\s*,\s*(\d+)\s*\)\s*", ref or "")
    if not m:
        raise FillError("bad_target", f"칸 지정 형식이 아닙니다: {ref!r} (예: \"표 2 (1,3)\")")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def apply_one(ed: Editor, doc: Document, item: dict) -> dict:
    value = item.get("value")
    if not isinstance(value, str):
        raise FillError("bad_value", "value는 문자열이어야 합니다.")
    for key in ("overwrite", "all"):
        if key in item and not isinstance(item[key], bool):
            raise FillError("bad_value", f"{key}는 true 또는 false여야 합니다(따옴표 없이).")
    for key in ("cell", "label", "name"):
        if key in item and (not isinstance(item[key], str) or not item[key].strip()):
            raise FillError("bad_target", f"{key}는 비어 있지 않은 문자열이어야 합니다.")
    if "table" in item and (isinstance(item["table"], bool) or not isinstance(item["table"], int)):
        raise FillError("bad_target", "table은 표 번호(숫자)여야 합니다.")
    overwrite = item.get("overwrite", False)
    if "find" in item:
        find = item["find"]
        if not isinstance(find, str) or not find:
            raise FillError("bad_target", "find는 비어 있지 않은 문자열이어야 합니다.")
        nth = item.get("nth")
        if nth is not None and (isinstance(nth, bool) or not isinstance(nth, int) or nth < 1):
            raise FillError("bad_value", "nth는 1 이상의 숫자여야 합니다(같은 글자 중 몇 번째인지).")
        if nth is not None and item.get("all"):
            raise FillError("bad_value", "nth와 all은 함께 쓸 수 없습니다.")
        n = ed.replace(find, value, item.get("all", False), nth)
        if not n and nth is not None:
            raise FillError("not_found", f"'{find}'의 {nth}번째 자리가 없습니다. slots 목록의 nth를 확인하세요.")
        if not n:
            raise FillError("not_found", f"'{find}'을(를) 찾지 못했습니다(줄바꿈·탭을 사이에 둔 글자와 표 칸 경계를 넘는 글자는 찾지 않음).")
        where = f"본문 글자 '{find}'" + (f" ({nth}번째)" if nth else "")
        return {"where": where, "before": find, "count": n}
    if "name" in item:
        name = item["name"]
        cells = [(t.number, c["row"] + 1, c["col"] + 1) for t in doc.tables for c in t.cells if c["name"] == name]
        if len(cells) == 1:
            before = ed.set_cell(ed.cell(*cells[0]), value, overwrite)
            return {"where": f"표 {cells[0][0]} ({cells[0][1]},{cells[0][2]}) [{name}]", "before": before}
        fields = ed.fields(name)
        if len(cells) + len(fields) > 1:
            raise FillError("ambiguous", f"이름 '{name}'인 칸·누름틀이 {len(cells) + len(fields)}개입니다. cell로 지정해 주세요.")
        if not fields:
            raise FillError("not_found", f"이름 '{name}'인 칸이나 누름틀이 없습니다.")
        before = ed.set_field(*fields[0], value)
        return {"where": f"누름틀 [{name}]", "before": before}
    if "cell" in item:
        table, row, col = parse_cell_ref(item["cell"])
    elif "label" in item:
        found = find_label(doc, item["label"], item.get("table"))
        if not found:
            raise FillError("not_found", f"이름표 '{item['label']}' 칸을 찾지 못했습니다.")
        if len(found) > 1:
            where = ", ".join(f"표 {a} ({b},{c})" for a, b, c in found[:6])
            raise FillError("ambiguous", f"이름표 '{item['label']}'에 해당하는 칸이 여러 개입니다: {where}. table이나 cell로 지정해 주세요.")
        table, row, col = found[0]
    else:
        raise FillError("bad_target", "label·cell·name·find 중 하나가 있어야 합니다.")
    before = ed.set_cell(ed.cell(table, row, col), value, overwrite)
    return {"where": f"표 {table} ({row},{col})", "before": before}


# ---------------------------------------------------------------------------
# 명령
# ---------------------------------------------------------------------------

def collect_slots(doc: Document, max_items: int, editor: "Optional[Editor]" = None) -> dict:
    st = hwpx_analyze.structure(doc, max_items=max_items)
    multi = len(doc.sections) > 1
    cells = [{"label": c["label"], "fill": {"cell": f"표 {c['table']} ({c['row']},{c['col']})", "value": ""}}
             for c in st["empty_cells"]]
    named = [{"name": c["name"], "filled": c["filled"], "fill": {"name": c["name"], "value": ""}}
             for c in st["named_cells"]]
    fields = [{"name": f["name"], "where": hwpx_analyze.where_label(f["section"], f["where"], multi),
               "fill": {"name": f["name"], "value": ""}} for f in st["click_here_fields"] if f.get("name")]
    # 자리표시 종류·글자는 읽기 결과에서 찾고, 위치 순번(nth)은 실제로 바꿀 때와 같은 방식(Editor)으로 센다
    found = []
    for p in doc.paragraphs:
        text = hwpx_analyze.strip_markers(p.text)
        for kind, rx in hwpx_analyze._PLACEHOLDERS:
            for m in rx.finditer(text):
                if kind == "체크박스" and not text[:m.start()].split("\n")[-1].strip():
                    continue
                if (kind, m.group(0)) not in found:
                    found.append((kind, m.group(0)))
    marks = []
    ed = editor or Editor(doc.path, doc)
    paras = list(ed.paragraphs())
    table_no = {id(t): k for k, t in enumerate(ed.tables, start=1)} if ed.tables_match else {}

    def where(p) -> str:
        node = ed.parents.get(p)
        while node is not None and local(node.tag) != "tbl":
            node = ed.parents.get(node)
        return f"표 {table_no[id(node)]}" if node is not None and id(node) in table_no else "본문"
    for kind, mark in found:
        places = [(p, i) for p in paras for i in find_hits(p, mark)]
        for k, (p, i) in enumerate(places, start=1):
            if len(marks) >= max_items:
                break
            # 순번(k)은 모든 일치로 매기되(바꿀 때와 같게), 자리표시가 아닌 것은 보여 주지 않는다:
            # 줄 맨 앞 □(글머리 기호), ○○○ 안쪽의 ○○처럼 같은 기호가 이어진 더 긴 표시의 일부
            whole = paragraph_text(p)
            if kind == "체크박스" and not whole[:i].split("\n")[-1].strip():
                continue
            sym = set(mark)
            if len(sym) == 1 and ((i > 0 and whole[i - 1] in sym) or whole[i + len(mark):i + len(mark) + 1] in sym):
                continue
            fill = {"find": mark, "value": ""}
            if len(places) > 1:
                fill["nth"] = k
            marks.append({"kind": kind, "text": mark, "nth": k if len(places) > 1 else None, "total": len(places),
                          "where": where(p),
                          "context": hwpx_analyze.snippet(paragraph_text(p), i, i + len(mark)), "fill": fill})
    return {"empty_cells": cells, "named_cells": named, "click_fields": fields, "placeholders": marks,
            "label_values": st["label_value_pairs"][:max_items]}


def cmd_slots(args) -> int:
    doc = load(args.file)
    slots = collect_slots(doc, args.max_items)
    if args.format == "json":
        emit_json({"ok": True, **slots})
        return 0
    out = [f"# 채울 자리: {os.path.basename(args.file)}", ""]

    def block(title, rows, fmt):
        out.append(f"## {title} ({len(rows)})")
        out.extend(fmt(r) for r in rows) if rows else out.append("- 없음")
        out.append("")

    block("빈 표 칸", slots["empty_cells"],
          lambda r: f"- {r['label']} → `{json.dumps(r['fill'], ensure_ascii=False)}`")
    block("이름 붙은 칸", slots["named_cells"],
          lambda r: f"- {r['name']}{' (채워져 있음)' if r['filled'] else ''} → `{json.dumps(r['fill'], ensure_ascii=False)}`")
    block("누름틀", slots["click_fields"],
          lambda r: f"- {r['name']} ({r['where']}) → `{json.dumps(r['fill'], ensure_ascii=False)}`")
    block("본문 자리표시·체크박스", slots["placeholders"],
          lambda r: (f"- {r['kind']} `{r['text']}`" + (f" {r['nth']}/{r['total']}번째" if r["nth"] else "")
                     + f" ({r['where']}): {r['context']} → `{json.dumps(r['fill'], ensure_ascii=False)}`"))
    if slots["label_values"]:
        out.append("## 이미 채워진 항목(참고)")
        out.extend(f"- 표 {r['table']} {r['label']}: {r['value']}" for r in slots["label_values"][:30])
        out.append("")
    if any(r["nth"] for r in slots["placeholders"]):
        out.append("같은 글자가 여러 곳에 있으면 `nth`로 몇 번째인지 지정한다. 모두 같은 값이면 nth 대신 `\"all\": true`.")
    if len(slots["placeholders"]) >= args.max_items:
        out.append(f"자리표시가 많아 {args.max_items}개까지만 보였습니다. --max-items로 늘릴 수 있습니다.")
    out.append("값 JSON 예: `[{\"label\": \"성명\", \"value\": \"홍길동\"}, {\"find\": \"○○○\", \"value\": \"…\"}]`")
    emit("\n".join(out))
    return 0


def load_values(path: str) -> List[dict]:
    try:
        with open(path, encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise FillError("bad_values", f"값 파일을 읽지 못했습니다: {exc}")
    items = data.get("fills") if isinstance(data, dict) else data
    if not isinstance(items, list) or not all(isinstance(x, dict) for x in items):
        raise FillError("bad_values", "값 파일은 항목 목록(또는 {\"fills\": [...]})이어야 합니다.")
    return items


def cmd_fill(args) -> int:
    if same_file(args.out, args.file):
        emit("원본을 덮어쓰지 않습니다. -o에 다른 파일 이름을 주세요.")
        return 1
    try:
        items = load_values(args.values)
    except FillError as exc:
        emit(f"사용법 오류 [{exc.code}]: {exc.message}")
        return 1
    doc = load(args.file)
    ed = Editor(args.file, doc)
    results = []
    # nth(같은 글자 중 몇 번째)는 원래 문서 기준이다. 앞 자리를 먼저 바꾸면 뒤 순번이 밀리므로,
    # nth 항목을 다른 항목보다 먼저, 뒤 순번부터 처리한다. 결과는 원래 순서로 보여 준다.
    def order(pair):
        nth = pair[1].get("nth")
        return (0, -nth) if isinstance(nth, int) and not isinstance(nth, bool) and "find" in pair[1] else (1, 0)
    for i, item in sorted(enumerate(items, start=1), key=order):
        try:
            r = apply_one(ed, doc, item)
            results.append({"index": i, "ok": True, "value": item.get("value"), **r})
        except FillError as exc:
            results.append({"index": i, "ok": False, "error": exc.code, "message": exc.message, "item": item})
    results.sort(key=lambda r: r["index"])
    failed = [r for r in results if not r["ok"]]
    saved = None
    check = {}
    if not failed or args.partial:
        if ed.dirty:
            ed.save(args.out)
            saved = os.path.abspath(args.out)
            try:
                new_doc = load(args.out)
            except HwpxError as exc:
                os.remove(args.out)
                raise HwpxError("save_failed", f"저장한 파일을 다시 읽지 못해 지웠습니다: {exc.message}")
            text = "\n".join(p.text for p in new_doc.paragraphs)
            missing = [r["index"] for r in results if r["ok"] and any(
                line.strip() and line.strip() not in text for line in r["value"].split("\n"))]
            st = hwpx_analyze.structure(new_doc)
            check = {"reopened": True, "values_missing": missing, "empty_cells_left": st["summary"]["empty_cells"],
                     "placeholders_left": sum(st["summary"]["placeholders"].values())}
            if args.preview:
                import hwpx_preview
                html_text, _ = hwpx_preview.render(args.out)
                os.makedirs(os.path.dirname(os.path.abspath(args.preview)), exist_ok=True)
                with open(args.preview, "w", encoding="utf-8") as fh:
                    fh.write(html_text)
                check["preview"] = os.path.abspath(args.preview)
    report = {"ok": not failed, "saved": saved, "results": results, "check": check}
    if args.format == "json":
        emit_json(report)
    else:
        out = ["# 양식 채우기 결과", ""]
        out.append(f"- 저장: {saved}" if saved else "- 저장하지 않음" + (" (채우지 못한 항목이 있음, --partial로 나머지만 저장 가능)" if failed else " (바뀐 곳 없음)"))
        out.append(f"- 채움 {len(results) - len(failed)}건, 실패 {len(failed)}건")
        if check:
            out.append(f"- 다시 열어 확인: 남은 빈 표 칸 {check['empty_cells_left']}개, 남은 자리표시·체크박스 {check['placeholders_left']}개"
                       + (f", 값이 보이지 않는 항목 {check['values_missing']}" if check["values_missing"] else ""))
            if check.get("preview"):
                out.append(f"- 미리보기: {check['preview']}")
        out.append("")
        out.append("| # | 위치 | 이전 | 새 값 / 오류 |")
        out.append("|---|---|---|---|")
        for r in results:
            cell = lambda s: str(s).replace("|", "\\|").replace("\n", " / ")[:60]  # noqa: E731
            if r["ok"]:
                out.append(f"| {r['index']} | {cell(r['where'])} | {cell(r['before']) or '(빈칸)'} | {cell(r['value'])}"
                           + (f" ×{r['count']}" if r.get("count", 1) > 1 else "") + " |")
            else:
                out.append(f"| {r['index']} | {cell(json.dumps(r['item'], ensure_ascii=False))} | | 실패 [{r['error']}] {cell(r['message'])} |")
        out.append("")
        out.append("한컴오피스에서 열어 글꼴·줄바꿈·쪽 배치를 확인해 주세요.")
        emit("\n".join(out))
    return 0 if saved and not failed else (0 if saved and args.partial else 1)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="HWPX(한글) 양식 채우기")
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("slots", help="채울 자리 목록")
    p.add_argument("file")
    p.add_argument("--format", choices=["md", "json"], default="md")
    p.add_argument("--max-items", type=int, default=200)
    p = sub.add_parser("fill", help="값을 채워 새 파일로 저장")
    p.add_argument("file")
    p.add_argument("--values", required=True, help="채울 값 JSON 파일")
    p.add_argument("--out", "-o", required=True, help="저장할 .hwpx 경로(원본과 달라야 함)")
    p.add_argument("--preview", help="결과 미리보기 HTML 경로")
    p.add_argument("--partial", action="store_true", help="일부 항목이 실패해도 나머지를 채워 저장")
    p.add_argument("--format", choices=["md", "json"], default="md")
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    use_utf8_output()
    args = build_parser().parse_args(argv)
    try:
        return cmd_slots(args) if args.command == "slots" else cmd_fill(args)
    except HwpxError as exc:
        if args.format == "json":
            emit_json({"ok": False, "error": exc.code, "message": exc.message})
        else:
            emit(f"실패 [{exc.code}]: {exc.message}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
