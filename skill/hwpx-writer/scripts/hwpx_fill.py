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
    {"name": "신청인", "kind": "field", "value": "…"}   누름틀(이름 붙은 칸은 kind=cell, 유일하면 kind 생략)
    {"find": "○○○", "value": "홍길동", "all": false}   본문 글자 바꾸기(기본: 첫 번째만)
    {"find": "□ 예", "value": "■ 예"}                  체크박스 표시
값 안의 줄바꿈(\\n)은 칸 안에서 새 문단이 된다. 기존 칸 글자나 누름틀 입력값을 덮어쓰려면 "overwrite": true.

종료 코드: 0 저장함, 1 채우지 못한 항목이 있어 저장하지 않음(또는 사용법 오류), 2 읽기·저장 실패
"""

from __future__ import annotations

import argparse
import copy
import io
import json
import os
import posixpath
import re
import sys
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
import xml.parsers.expat as expat
import zipfile
import zlib
from bisect import bisect_right
from collections import Counter, defaultdict
from functools import lru_cache
from typing import Dict, List, Optional, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
if not os.path.exists(os.path.join(_HERE, "hwpx_core.py")):  # 저장소에서 바로 실행할 때
    sys.path.insert(0, os.path.join(_HERE, "..", "..", "hwpx-reader", "scripts"))

from hwpx_core import (  # noqa: E402
    HWPX_MIMETYPE, MAX_FILE_BYTES, MAX_TABLE_COLS, MAX_TABLE_ROWS, MAX_XML_BYTES, MAX_XML_TAGS,
    Document, HwpxError, Package, _INLINE_TEXT, _parse_xml, children, first_child, load, local, to_int, unscript, use_utf8_output,
)
import hwpx_analyze  # noqa: E402
from hwpx_read import UsageError, _ArgumentParser, _number  # noqa: E402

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
    left, right = os.path.realpath(a), os.path.realpath(b)
    if left == right:
        return True
    if os.path.exists(a) and os.path.exists(b):
        return os.path.samefile(a, b)
    # 아직 없는 두 출력도 기본 macOS 볼륨의 대소문자·한글 정규화 차이를 고려한다.
    if sys.platform == "darwin":
        return unicodedata.normalize("NFC", left).casefold() == unicodedata.normalize("NFC", right).casefold()
    return os.path.normcase(left) == os.path.normcase(right)


def output_path(path):
    # 마지막 파일명은 링크여도 따라가지 않고, 부모의 링크와 ..만 실제 순서대로 푼다.
    folder, name = os.path.split(path)
    return os.path.join(os.path.realpath(folder or "."), name)


def check_paths(src, out, preview=None, json_path=None):
    paths = [("원본", src)]
    if json_path is not None:
        paths.append(("입력 JSON", json_path))
    paths.append(("-o", out))
    if preview is not None:
        paths.append(("--preview", preview))
    for i, (key, path) in enumerate(paths):
        for other, target in paths[:i]:
            if same_file(path, target):
                raise FillError("path_collision", f"같은 파일을 지정했습니다({other}, {key}). 서로 다른 경로를 지정하세요.")


def check_strings(data, key="입력"):
    """JSON 키와 값 모두 XML 1.0에서 허용되는 문자만 받는다."""
    if isinstance(data, str):
        bad = re.search(r"[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", data)
        if bad:
            raise FillError("bad_value", f"{key}에 XML에 쓸 수 없는 문자가 있습니다(U+{ord(bad.group()):04X}).")
    elif isinstance(data, dict):
        for k, v in data.items():
            check_strings(k, f"{key}의 키 {k!r}")
            check_strings(v, f"{key}.{k}")
    elif isinstance(data, list):
        for i, v in enumerate(data, 1):
            check_strings(v, f"{key}[{i}]")


def validate_package(pkg, unresolved_spine=(), verify=None):
    """읽기 전용 복구로 넘어갈 수 있는 손상도 쓰기 전에는 거부한다."""
    infos = pkg.zf.infolist()
    if len(infos) != len({i.filename for i in infos}):
        raise HwpxError("broken_zip", "ZIP 안에 이름이 중복된 항목이 있습니다.")
    if pkg.read_bytes("mimetype", limit=1024) != HWPX_MIMETYPE.encode("ascii"):
        raise HwpxError("bad_package", "mimetype이 한글 HWPX 형식과 다릅니다.")
    required = {"Contents/content.hpf": "package", "Contents/header.xml": "head",
                "META-INF/manifest.xml": "manifest"}
    for name in required:
        if not pkg.has(name):
            raise HwpxError("missing_part", f"문서에 필요한 {name}이(가) 없습니다.")
    required["settings.xml"] = "HWPApplicationSetting"
    for info in infos:
        name = info.filename
        if info.flag_bits & 1:
            raise HwpxError("encrypted", f"암호화된 ZIP 항목을 읽을 수 없습니다({name}).")
        if name in ("Preview/PrvImage.png", "Preview/PrvText.txt"):
            pkg.read_bytes(name, limit=MAX_FILE_BYTES)  # 교체·삭제할 항목도 CRC 검사
        if not name.lower().endswith((".xml", ".hpf", ".rdf")):
            continue
        root = verify(name) if verify else pkg.read_xml(name)
        expected = "sec" if re.fullmatch(r"Contents/section\d+\.xml", name) else required.get(name)
        if expected and local(root.tag) != expected:
            raise HwpxError("bad_package", f"{name}의 루트 요소가 {expected}이(가) 아닙니다.")
        if name == "Contents/content.hpf":
            items = {e.get("id"): posixpath.normpath(e.get("href", "")) for e in root.iter() if local(e.tag) == "item"}
            for k, href in items.items():
                if re.fullmatch(r"(?:section\d+|header)\.xml", href):
                    items[k] = "Contents/" + href
            refs = [e.get("idref") for e in root.iter() if local(e.tag) == "itemref"]
            if not unresolved_spine and not any(re.fullmatch(r"Contents/section\d+\.xml", items.get(k, "")) for k in refs):
                raise HwpxError("bad_package", "content.hpf에 본문 섹션 참조가 없습니다.")
            # 해석하지 못한 spine 참조는 reader의 경고를 전달한다. 그 밖의 누락은 계속 거부한다.
            for k, href in items.items():
                if k not in unresolved_spine and (href.startswith(("Contents/", "BinData/")) or href == "settings.xml"):
                    if not pkg.has(href):
                        raise HwpxError("missing_part", f"content.hpf가 가리키는 {href}이(가) 없습니다.")
        del root


# ZIP 손상·압축 방식·파일 시스템·XML 인코딩 관련 표준 라이브러리 예외
IO_ERRORS = (OSError, ValueError, LookupError, RuntimeError, EOFError, OverflowError,
             zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error, ET.ParseError)


def report_error(args, exc, code=2):
    error = getattr(exc, "code", "io_error")
    message = getattr(exc, "message", f"문서를 읽거나 저장할 수 없습니다({exc}).")
    out = getattr(args, "out", None)
    saved = None
    if out is not None:
        if getattr(exc, "saved", None):
            saved = exc.saved
            message += f" 결과 파일을 저장했습니다({saved})."
        elif os.path.isfile(out):
            message += " 기존 출력 경로의 파일은 그대로 남아 있습니다."
        else:
            message += " 저장된 결과 파일이 없습니다."
    if args.format == "json":
        report = {"ok": False, "error": error, "message": message, "saved": saved}
        if hasattr(exc, "results"):
            report["results"] = exc.results
        if args.command == "new" and code == 1:
            report["errors"] = [{"index": 0, "error": error, "message": message}]
        emit_json(report)
    else:
        emit(f"실패 [{error}]: {message}")
    return code


def write_preview(src, out, preview, json_path=None):
    try:
        import hwpx_preview
        preview = output_path(preview)
        check_paths(src, out, preview, json_path)
        html_text, stats = hwpx_preview.render(out)
        folder = os.path.dirname(preview)
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(suffix=".html", dir=folder)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(html_text)
            check_paths(src, out, preview, json_path)
            os.replace(tmp, preview)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        return stats
    except (HwpxError, FillError) + IO_ERRORS as exc:
        error = HwpxError("preview_failed", f"HTML 미리보기를 저장하지 못했습니다({exc}). "
                         "임시 파일을 만들고 교체할 수 있는 폴더를 지정하세요.")
        error.saved = out
        raise error


def add_preview(report, dest, src, out, preview, json_path):
    try:
        stats = write_preview(src, out, preview, json_path)
    except HwpxError as exc:
        report.update(ok=False, error=exc.code, message=f"{exc.message} 결과 파일을 저장했습니다({out}).")
        return
    preview_warnings(stats, report["warnings"])
    dest.update(preview_stats=stats, preview=preview)


def preview_warnings(stats, warnings):
    known = set(warnings)
    for warning in stats.get("warnings", []):
        if warning not in known:
            warnings.append(warning)
            known.add(warning)
    skipped = stats.get("images_skipped", 0)
    if skipped:
        warnings.append(f"HTML 미리보기에 그림 {skipped}개를 표시하지 못했습니다.")


def preview_summary(stats):
    skipped = stats.get("images_skipped", 0)
    return (f"- 미리보기 통계: {stats['pages']}쪽, 표 {stats['tables']}개, 그림 {stats['images']}개, "
            f"글상자 {stats['textboxes']}개, 표시 못 한 그림 {skipped}개")


def _line_breaks(holder: ET.Element, attr: str, t: ET.Element):
    """조각 글자의 \n을 한글 줄바꿈 요소(hp:lineBreak)로 바꾼다."""
    text = (getattr(holder, attr) or "").replace("\r\n", "\n").replace("\r", "\n")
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


_SEARCH_INLINE = {"lineBreak": "\n"}  # 검색·치환 좌표에는 줄바꿈만 한 글자로 센다.


def _text(t, inline=_SEARCH_INLINE):
    return (t.text or "") + "".join(inline.get(local(c.tag), "") + (c.tail or "") for c in t)


def paragraph_text(p: ET.Element, inline=_SEARCH_INLINE) -> str:
    return "".join(_text(t, inline) for run in children(p, "run") for t in children(run, "t"))


def _comment_only(ctrl):
    """숨은 설명만 든 조판 부호는 원래 자리에 두고 검색·누름틀 범위를 잇는다."""
    return local(ctrl.tag) == "ctrl" and len(ctrl) > 0 and all(local(c.tag) == "hiddenComment" for c in ctrl)


def _bullets(text):
    # 줄 첫머리의 □·■만 공문 글머리다. 표시되는 하이픈은 공백이 아니다.
    return {m.end() - 1 for m in re.finditer(r"(?m)^[^\S\n]*[□■]", text)}


def _merge_dates(others, dates, limit):
    """기존 날짜 순번을 비워 두고 나머지는 검색 구간 순으로 채운다."""
    if not dates:
        return others
    rows = iter(others)
    result = []
    for i, date in dates.items():
        while len(result) < i:
            row = next(rows, None)
            if row is None:
                break
            result.append(row)
        result.append(date)
    result.extend(rows)
    return result[:limit]


class ParagraphSearch:
    """원문에서 글자 위치와 조판 부호 경계를 한 번만 계산한다."""

    def __init__(self, p):
        parts, self.walls, self.spans = [], [], []
        self.hyphens = []
        self.extra_boxes = ()
        pos = start = 0
        anchor = None

        def boundary():
            nonlocal start, anchor
            if start < pos:
                self.spans.append((start, pos, anchor))
            self.walls.append(pos)
            start, anchor = pos, None

        def append(text, t):
            nonlocal anchor, pos, start
            if not text:
                return
            parts.append(text)
            for m in re.finditer(r"[\t\r\n]", text):
                stop = pos + m.start()
                if start < stop:
                    self.spans.append((start, stop, anchor if anchor is not None else t))
                start, anchor = stop + 1, None
            pos += len(text)
            if anchor is None and start < pos:
                anchor = t

        # 조각의 서식만 바뀌면 연결한다. 개체 앞뒤는 분리하고 첫 글자의 XML 위치를 남긴다.
        for run in p:
            if local(run.tag) != "run":
                boundary()
                continue
            for t in run:
                if local(t.tag) != "t":
                    if not _comment_only(t):
                        boundary()
                    continue
                append(t.text, t)
                for c in t:
                    boundary()
                    if local(c.tag) == "lineBreak":
                        append("\n", t)
                    elif local(c.tag) == "hyphen":
                        self.hyphens.append(pos)
                    append(c.tail, t)
        boundary()
        self.text = "".join(parts)
        self.starts = [a for a, _, _ in self.spans]
        self._marks = None
        self._display = None

    def span(self, pos):
        return self.spans[bisect_right(self.starts, pos) - 1]

    def context(self, start, end):
        # 검색 위치는 원문 기준으로 두고, 표시할 때만 탭·개체 등으로 나뉜 구간을 공백으로 잇는다.
        if self._display is None:
            parts, self._offsets = [], []
            pos = 0
            for a, b, _ in self.spans:
                self._offsets.append(pos - a)
                parts.append(self.text[a:b])
                pos += b - a + 1
            self._display = " ".join(parts)
        offset = self._offsets[bisect_right(self.starts, start) - 1]
        return hwpx_analyze.snippet(self._display, start + offset, end + offset)

    def marks(self):
        if self._marks is None:
            self._marks = {}
            bullets = _bullets(self.text)
            # 검색 좌표에 없는 하이픈도 화면에서는 같은 줄의 □·■ 앞에 보인다.
            if self.hyphens:
                self.extra_boxes = set()
                for i in bullets:
                    k = bisect_right(self.hyphens, i)
                    if k and self.hyphens[k - 1] > self.text.rfind("\n", 0, i):
                        self.extra_boxes.add(i)
                bullets -= self.extra_boxes
            for a, b, _ in self.spans:
                text = self.text[a:b]
                for kind, rx in hwpx_analyze._PLACEHOLDERS:
                    for m in rx.finditer(text):
                        if kind != "체크박스" or a + m.start() not in bullets:
                            self._marks[a + m.start(), a + m.end()] = kind
        return self._marks

    def hits(self, find, filter_marks=False):
        if not find or find not in self.text:
            return []
        whole = filter_marks and any(rx.fullmatch(find) for _, rx in hwpx_analyze._PLACEHOLDERS)
        short = filter_marks and not whole and re.fullmatch(r"[○△_Xx]+", find)
        covered = sorted(self.marks()) if short else []
        hits = []
        span = 0
        for a, b, _ in self.spans:
            i = self.text.find(find, a, b)
            while i >= 0:
                end = i + len(find)
                while span < len(covered) and covered[span][1] <= i:
                    span += 1
                if whole:
                    keep = (i, end) in self.marks()
                else:
                    keep = span == len(covered) or covered[span][0] >= end
                if keep:
                    hits.append(i)
                i = self.text.find(find, end, b)
        return hits


def find_hits(p: ET.Element, find: str) -> List[int]:
    return ParagraphSearch(p).hits(find)


def replace_in_paragraph(p: ET.Element, find: str, value: str, every: bool, only: Optional[int] = None) -> int:
    """문단에서 find를 value로 바꾼다. every면 모두, 아니면 첫 번째만, only가 있으면 그 순번(0부터)만."""
    hits = find_hits(p, find)
    if only is not None:
        hits = hits[only:only + 1]
    elif not every:
        hits = hits[:1]
    if hits:
        replace_ranges(p, [(i, i + len(find), value) for i in hits])
    return len(hits)


def replace_ranges(p, edits):
    """정렬된 치환 범위와 글자 조각을 한 번씩 훑고 첫 조각의 서식을 쓴다."""
    edits = sorted(edits, key=lambda e: e[0])
    pos = k = 0
    for holder, attr, t in _pieces(p):
        if k == len(edits):
            break
        if attr == "tail" and local(holder.tag) == "lineBreak":
            pos += 1
        tx = getattr(holder, attr) or ""
        stop = pos + len(tx)
        parts, cursor = [], pos
        while pos < stop and k < len(edits) and edits[k][0] < stop:
            a, b, value = edits[k]
            if a >= pos:
                parts.extend((tx[cursor - pos:a - pos], value))
            cursor = min(stop, b)
            if b > stop:
                break
            k += 1
        if cursor > pos:
            parts.append(tx[cursor - pos:])
            setattr(holder, attr, "".join(parts))
            _line_breaks(holder, attr, t)
        pos = stop


def replace_in(el: ET.Element, find: str, value: str, every: bool = True) -> int:
    """el 아래 모든 문단(표 안 포함)에서 바꾼다."""
    return sum(replace_in_paragraph(p, find, value, every) for p in el.iter() if local(p.tag) == "p")


def drop_linesegs(el: ET.Element):
    for p in el.iter():
        for seg in [c for c in p if local(c.tag) == "linesegarray"]:
            p.remove(seg)


def field_nodes(root, name):
    """필드를 스택으로 검증하며 시작 표시와 글자에 가장 가까운 바깥 필드를 돌려준다."""
    stack, active = [], set()
    for node in root.iter():
        tag = local(node.tag)
        if tag == "fieldBegin":
            key = node.get("id")
            if not key or key in active:
                raise FillError("unsupported", f"{name}에서 필드 시작 번호가 없거나 겹칩니다({key}).")
            yield node, stack[-1] if stack else None
            stack.append(node)
            active.add(key)
        elif tag == "fieldEnd":
            key = node.get("beginIDRef")
            if not stack or stack[-1].get("id") != key:
                raise FillError("unsupported", f"{name}에서 필드 시작·끝의 짝이나 중첩 순서가 맞지 않습니다({key}).")
            active.remove(key)
            stack.pop()
        elif tag == "t":
            yield node, stack[-1] if stack else None
    if stack:
        raise FillError("unsupported", f"{name}에 끝 표시가 없는 필드가 있습니다({stack[-1].get('id')}).")


def _protect_comments(root, data, comments, used_ids=None):
    """검증한 섹션에서 숨은 설명을 통째로 보관한다. 편집·견본 복제·미리보기에는 부호만 남긴다."""
    if b"hiddenComment" not in data:
        return
    # ElementTree로 다시 쓰면 빈 태그·문자 참조 등도 바뀐다. 원본 바이트 경계는 XML 파서로 찾는다.
    nodes = iter([e for e in root.iter() if local(e.tag) == "hiddenComment"])
    parser = expat.ParserCreate("UTF-8")
    stack = []

    def start(tag, attrs):
        if tag.rsplit(":", 1)[-1] == "hiddenComment":
            stack.append((next(nodes), parser.CurrentByteIndex))
        if stack and used_ids is not None:
            for key in ("id", "instid"):
                if key in attrs:
                    used_ids.add(to_int(attrs[key]))

    def end(tag):
        if tag.rsplit(":", 1)[-1] != "hiddenComment":
            return
        node, first = stack.pop()
        if stack:  # 중첩된 설명은 바깥 설명에 포함된다.
            return
        last = parser.CurrentByteIndex
        # 빈 태그는 이미 /> 뒤이고, 일반 태그는 닫는 태그 앞이다.
        if data.startswith(b"</", last):
            close = data.index(b">", last)
            if data[last + 2:close].rstrip() == tag.encode():
                last = close + 1
        tail = node.tail
        node.clear()
        node.tail = tail
        node.set("raw", str(len(comments)))
        comments.append(data[first:last])

    parser.StartElementHandler, parser.EndElementHandler = start, end
    try:
        parser.Parse(data, True)
    except expat.ExpatError as exc:
        raise HwpxError("broken_xml", f"숨은 설명의 원본 범위를 확인할 수 없습니다 ({exc}).")
    finally:
        parser.StartElementHandler = parser.EndElementHandler = None


def _control_counts(tc):
    """칸 안 조판 부호를 종류별로 센다. 각주 등 안쪽 문서의 부호도 포함한다."""
    counts = Counter()
    for node in tc.iter():
        tag = local(node.tag)
        if tag in ("run", "ctrl"):
            for child in node:
                kind = local(child.tag)
                if kind not in ("secPr", "colPr") and not (tag == "run" and kind in ("t", "ctrl")):
                    counts[child.tag] += 1
    return counts


def _control_order(runs):
    """칸 본문의 글자와 조판 부호 순서. 숨은 설명의 임시 번호는 재독 시 달라진다."""
    order = []
    for run in runs:
        for node in run:
            if local(node.tag) == "t":
                order.append("t")
                continue
            for c in node if local(node.tag) == "ctrl" else (node,):
                attrs = () if local(c.tag) == "hiddenComment" else tuple(sorted(c.items()))
                if local(c.tag) == "autoNum":
                    attrs += tuple((f.tag, tuple(sorted(f.items()))) for f in c if local(f.tag) == "autoNumFormat")
                order.append((c.tag, attrs))
    return order


def _real_text(t):
    text = _text(t, _INLINE_TEXT)
    return bool(text.strip() or "\n" in text)


def _cell_controls(paras):
    """글자 앞과 뒤에 남길 조판 부호를 원래 글자 모양별로 모은다."""
    leading, trailing = [], []
    target = leading
    unsafe = "칸 안 조판 부호의 위치를 유지할 수 없습니다. find로 글자만 바꿔 주세요."
    for p in paras:
        if any(local(c.tag) not in ("run", "linesegarray") for c in p):
            raise FillError("has_objects", unsafe)
        for run in children(p, "run"):
            saved = None
            for node in run:
                tag = local(node.tag)
                if tag == "t":
                    if any(len(c) or local(c.tag) not in ("lineBreak", "tab", "fwSpace", "nbSpace", "hyphen")
                           for c in node):
                        raise FillError("has_objects", unsafe)
                    # 공백·탭은 건너뛰되 명시적인 줄바꿈과 하이픈은 기존 위치를 지킨다.
                    if target is leading and _real_text(node):
                        target, saved = trailing, None
                    continue
                if tag in ("secPr", "colPr") or (tag == "ctrl" and all(
                        local(c.tag) in ("secPr", "colPr") for c in node)):
                    continue
                if tag not in ("ctrl", "bookmark", "autoNum", "newNum", "pageNum", "footNote", "endNote",
                               "hiddenComment", "indexmark", "indexMark"):
                    raise FillError("has_objects", unsafe)
                if saved is None:
                    saved = ET.Element(run.tag, run.attrib)
                    target.append(saved)
                saved.append(node)
    return leading, trailing


class Editor:
    """섹션 XML을 트리로 고친 뒤, 원래 머리(XML 선언·루트 태그의 네임스페이스 선언)를 그대로 살려 저장한다."""

    def __init__(self, path: str, doc: Document):
        self.path = path
        self.doc = doc
        self.pkg = Package(path)
        validate_package(self.pkg, doc.unresolved_spine)
        self.warnings = list(doc.warnings)
        if doc.unresolved_spine or (doc.declared_sections is not None and doc.declared_sections != len(doc.sections)):
            self.warnings.insert(0, "원본 문서의 일부가 누락됐을 수 있습니다. 결과를 원본과 대조해 확인하세요.")
        self.search = {}
        self.text_order = {}
        self.locations = {}
        self.area_numbers = {}
        counts = Counter()
        self.names = self.pkg.section_names()
        self.sections = {name: i for i, name in enumerate(self.names)}
        self.expected = {}
        self.expected_controls = {}
        self.expected_tables = {}
        self.field_spans = defaultdict(list)
        self.field_order = {}
        self.field_names = defaultdict(list)
        self.nested_fields = set()
        self.field_ranges = {}
        self.used_ids = set()
        self.comments = []
        self.next_id = 1001
        self.raw: Dict[str, bytes] = {}
        self.namespaces, self.prefix_sizes = {}, {}
        self.roots: Dict[str, ET.Element] = {}
        self.parents: Dict[ET.Element, ET.Element] = {}
        self.dirty: set = set()
        self.owner: Dict[ET.Element, str] = {}
        for name in self.names:
            data = self.pkg.read_bytes(name)
            reserved = re.search(rb"""\sxmlns:(ns[0-9]+)\s*=\s*["']""", data)
            if reserved:
                raise HwpxError("unsupported", f"{name}에 예약된 접두어 {reserved.group(1).decode()}가 있어 저장할 수 없습니다.")
            if re.search(rb'\sxmlns="', data[:4096]):
                raise HwpxError("unsupported", f"{name}에 기본 네임스페이스가 있어 안전하게 고칠 수 없습니다.")
            root = _parse_xml(data, name)
            _protect_comments(root, data, self.comments, self.used_ids)
            self.raw[name], self.roots[name] = data, root
            # 저장 때 등록하는 접두어(콜론 포함)의 바이트 수. 선언이 없으면 하한만 센다.
            head = re.search(rb"<(?![?!])[^>]*>", data)
            self.namespaces[name] = re.findall(r"""xmlns:([A-Za-z_][\w.\-]*)\s*=\s*["']([^"']+)["']""",
                                               data[:head.end()].decode("utf-8"))
            prefixes = {uri: len(prefix.encode("utf-8")) + 1 for prefix, uri in self.namespaces[name]}
            if len(dict(self.namespaces[name])) != len(self.namespaces[name]):
                prefixes.clear()
            text_tags = set()
            for parent in root.iter():
                tag = local(parent.tag)
                if tag in ("p", "run", "t"):
                    text_tags.add(parent.tag)
                if tag == "t":
                    self.text_order[parent] = len(self.text_order)
                elif tag in ("tbl", "footNote", "endNote", "drawText"):
                    counts[tag] += 1
                    self.area_numbers[parent] = counts[tag]
                for key in ("id", "instid"):
                    if parent.get(key) is not None:
                        self.used_ids.add(to_int(parent.get(key)))
                for child in parent:
                    self.parents[child] = parent
                    self.owner[child] = name
            self.prefix_sizes[name] = min((prefixes.get(tag[1:].partition("}")[0], 0) if tag.startswith("{") else 0
                                           for tag in text_tags), default=0)
            # 열린 필드를 전부 복사하지 않고 글자마다 가장 안쪽의 범위만 기록한다.
            offsets = defaultdict(int)
            for node, outer in field_nodes(root, name):
                if local(node.tag) == "fieldBegin":
                    if outer is not None:
                        self.nested_fields.update((outer, node))
                    self.field_order[node] = len(self.field_order)
                    if node.get("type") == "CLICK_HERE":
                        ctrl = self.parents[node]
                        run = self.parents.get(ctrl)
                        p = self.parents.get(run)
                        if p is not None and (local(ctrl.tag), local(run.tag), local(p.tag)) == ("ctrl", "run", "p"):
                            self.field_names[node.get("name")].append((p, node))
                elif local(self.parents[node].tag) == "run":
                    p = self.parents[self.parents[node]]
                    start = offsets[p]
                    offsets[p] += len(_text(node))
                    if outer is not None and offsets[p] > start:
                        spans = self.field_spans[p]
                        if spans and spans[-1][2] is outer and spans[-1][0] == start:
                            start = spans.pop()[1]
                        spans.append((offsets[p], start, outer))
        # 표 번호: 읽기 스킬(hwpx_core)과 같은 문서 순서
        self.tables = [el for name in self.names for el in self.roots[name].iter() if local(el.tag) == "tbl"]
        self.tables_match = len(self.tables) == len(doc.tables)
        self.unsafe_tables = {i for i, (tbl, t) in enumerate(zip(self.tables, doc.tables), 1)
                              if not self._same_grid(tbl, t)}

    @staticmethod
    def _dimensions(tbl):
        return to_int(tbl.get("rowCnt")), to_int(tbl.get("colCnt"))

    @staticmethod
    def _same_grid(tbl, t):
        # 읽기용으로 잘린 주소·병합 범위로 원본 칸을 찾으면 다른 칸이 바뀔 수 있다.
        if Editor._dimensions(tbl) != (t.rows, t.cols):
            return False
        return Editor._same_cells(list(Editor._grid_cells(tbl)), t)

    @staticmethod
    def _grid_cells(tbl):
        for tr in children(tbl, "tr"):
            for tc in children(tr, "tc"):
                addr, span = first_child(tc, "cellAddr"), first_child(tc, "cellSpan")
                r = to_int(addr.get("rowAddr"), -1) if addr is not None else -1
                k = to_int(addr.get("colAddr"), -1) if addr is not None else -1
                rs = to_int(span.get("rowSpan"), 1) if span is not None else 1
                cs = to_int(span.get("colSpan"), 1) if span is not None else 1
                yield r, k, rs, cs

    @staticmethod
    def _same_cells(cells, t):
        if len(cells) != len(t.cells):
            return False
        seen = set()
        for (r, k, rs, cs), c in zip(cells, t.cells):
            if (r < 0 or k < 0 or (r, k, rs, cs) != (c["row"], c["col"], c["rowspan"], c["colspan"])
                    or (r, k) in seen or r + rs > MAX_TABLE_ROWS or k + cs > MAX_TABLE_COLS):
                return False
            seen.add((r, k))
        return True

    def fresh_id(self):
        while self.next_id in self.used_ids:
            self.next_id += 1
        self.used_ids.add(self.next_id)
        return str(self.next_id)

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
        if table in self.unsafe_tables:
            raise FillError("table_mismatch", f"표 {table}의 크기나 주소가 읽기 한도를 넘거나 원본과 달라 편집할 수 없습니다.")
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

    def cell_content(self, tc: ET.Element, overwrite: bool):
        """실제로 지울 수 있는 칸만 치환 비용 계산에 넣는다."""
        sub = first_child(tc, "subList")
        if sub is None:
            raise FillError("unsupported", "칸 안에 글 영역(subList)이 없습니다.")
        if any(local(el.tag) in ("fieldBegin", "fieldEnd") for el in sub.iter()):
            raise FillError("has_objects", "칸 안에 필드가 있습니다. 누름틀은 name과 kind=field로 지정하세요.")
        if any(local(el.tag) in _OBJECTS for el in sub.iter()):
            raise FillError("has_objects", "칸 안에 표·그림 같은 개체가 있어 글자만 바꿀 수 없습니다.")
        paras = children(sub, "p")
        controls = _cell_controls(paras)
        # 각주·미주 등의 별도 문서에 든 글자는 칸에서 바꿀 값에 포함하지 않는다.
        before = "\n".join(paragraph_text(p, _INLINE_TEXT) for p in paras).strip()
        if before and not overwrite:
            raise FillError("not_empty", f"이미 글자가 있는 칸입니다(현재: {before[:40]}). 덮어쓰려면 \"overwrite\": true.")
        if not paras:
            raise FillError("unsupported", "칸 안에 문단이 없습니다.")
        return sub, paras, before, controls

    def set_cell(self, sub, paras, before, controls, value):
        tc = self.parents[sub]
        leading, trailing = controls
        order = _control_order(leading) + ["t"] * (value.count("\n") + 1) + _control_order(trailing)
        self.expected_controls[tc] = _control_counts(tc), order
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
        self.expected[first] = lines[0]
        t = self._new(run, "t")
        t.text = lines[0]
        run.append(t)
        self._register(run, t)
        index = list(sub).index(first)
        last = first
        for i, line in enumerate(lines[1:], start=1):
            clone = copy.deepcopy(first)
            clone.set("id", self.fresh_id())
            self.expected[clone] = line
            for tt in clone.iter():
                if local(tt.tag) == "t":
                    tt.text = line
            sub.insert(index + i, clone)
            self._register(sub, clone)
            last = clone
        # 줄마다 복제되지 않도록 글자 문단을 다 만든 뒤 처음과 끝에 한 번씩 붙인다.
        for i, saved in enumerate(leading):
            first.insert(i, saved)
            self._register(first, saved)
        for saved in trailing:
            last.append(saved)
            self._register(last, saved)
        return before

    # 누름틀 ---------------------------------------------------------------
    def fields(self, name: str) -> List[Tuple[ET.Element, ET.Element]]:
        """(문단, fieldBegin) 목록."""
        return self.field_names.get(name, [])

    @staticmethod
    def _direction(begin):
        params = {e.get("name"): e.text or "" for e in begin.iter() if local(e.tag) == "stringParam"}
        if "Direction" in params:
            return params["Direction"].strip()
        # Command에만 안내문이 있으면 길이만큼 읽는다. HelpState는 메모다.
        command = params.get("Command", "")
        m = re.search(r"(?:^|[: ])Direction:wstring:([0-9]{1,10}):", command)
        if m:
            end = m.end() + int(m.group(1))
            if end <= len(command):
                return command[m.end():end].strip()
        return ""

    def field_range(self, p, begin, overwrite):
        """누름틀의 원문 위치와 짝이 맞는 끝 표시를 확인한다."""
        if begin in self.nested_fields:
            raise FillError("unsupported", "다른 필드와 중첩된 누름틀은 바꿀 수 없습니다.")
        if p not in self.field_ranges:
            self.field_ranges[p] = self._locate_fields(p)
        span = self.field_ranges[p].get(begin)
        if span is None:
            raise FillError("unsupported", "여러 문단에 걸치거나 다른 개체·조판 부호가 든 누름틀은 바꿀 수 없습니다.")
        # dirty는 한글이 기록한 상태일 뿐이다. 실제 표시 글자가 안내문과 다를 때만 보호한다.
        before = span[2].split()
        if before and not overwrite and before != self._direction(begin).split():
            raise FillError("not_empty", '누름틀에 이미 글자가 있습니다. 덮어쓰려면 "overwrite": true.')
        return span

    def _locate_fields(self, p):
        """문단을 한 번 훑어 글자만 들어 있는 누름틀의 원문 범위와 삽입 위치를 찾는다."""
        ranges = {}
        pos = 0
        begin = None
        for run in children(p, "run"):
            for c in run:
                tag = local(c.tag)
                if tag == "t":
                    pos += len(_text(c))
                    if begin is not None:
                        texts.append(c)
                    continue
                if _comment_only(c):
                    continue
                if tag == "ctrl" and begin is not None:
                    end = first_child(c, "fieldEnd")
                    if end is not None and end.get("beginIDRef") == begin.get("id"):
                        # 안내문 비교와 결과에는 읽기 스킬의 표시 글자를 쓰고, 끝 위치는 원문 좌표로 둔다.
                        before = "".join(_text(t, _INLINE_TEXT) for t in texts)
                        ranges[begin] = (start, pos, before, anchor, texts)
                begin = first_child(c, "fieldBegin") if tag == "ctrl" else None
                if begin is not None:
                    start, anchor, texts = pos, (run, c), []
        return ranges

    def check_field_hit(self, p, start, end, overwrite):
        """find로 필드 형식·덮어쓰기 검사를 우회하지 않게 한다."""
        spans = self.field_spans.get(p, [])
        k = bisect_right(spans, (start, float("inf")))
        if k == len(spans) or spans[k][1] >= end:
            return None
        hi, lo, begin = spans[k]
        if begin.get("type") != "CLICK_HERE":
            raise FillError("unsupported", "CLICK_HERE 이외의 필드 글자는 바꿀 수 없습니다.")
        if start < lo or end > hi:
            raise FillError("unsupported", "누름틀 경계를 넘는 글자는 바꿀 수 없습니다.")
        self.field_range(p, begin, overwrite)
        return begin

    def set_field(self, p, begin, anchor, texts, value):
        if not texts:
            run, ctrl = anchor
            t = self._new(run, "t")
            run.insert(list(run).index(ctrl) + 1, t)
            self._register(run, t)
            texts.append(t)
        # 빈 조각·앞 공백 뒤에 안내문이 있으면 그 첫 글자의 위치와 서식을 따른다.
        target = next((t for t in texts if _text(t, _INLINE_TEXT).strip()), texts[0])
        for t in texts:
            for c in list(t):
                t.remove(c)
            t.text = value if t is target else ""
            _line_breaks(t, "text", t)
        begin.set("dirty", "1")
        self.touch(p)

    # 글자 바꾸기 ----------------------------------------------------------
    def original(self, p):
        if p not in self.search:
            self.search[p] = ParagraphSearch(p)
        return self.search[p]

    def paragraphs(self):
        for sec in self.names:
            for p in self.roots[sec].iter():
                if local(p.tag) == "p":
                    yield p

    def location(self, el):
        """본문을 먼저 찾고, 표·글상자 등 중첩된 위치도 바깥 영역과 함께 표시한다."""
        if el in self.locations:
            return self.locations[el]
        areas = {"header": (1, "머리말"), "footer": (2, "꼬리말"),
                 "footNote": (3, "각주"), "endNote": (4, "미주")}
        rank, parts, cell = 0, [], ""
        node = el
        while node is not None:
            tag = local(node.tag)
            if tag in areas:
                rank, label = areas[tag]
                if node in self.area_numbers:
                    label += f" {self.area_numbers[node]}"
                parts.append(label)
            elif tag == "drawText":
                parts.append(f"글상자 {self.area_numbers[node]}")
            elif tag == "tc":
                addr = first_child(node, "cellAddr")
                if addr is not None:
                    cell = f" ({to_int(addr.get('rowAddr')) + 1},{to_int(addr.get('colAddr')) + 1})"
            elif tag == "tbl":
                parts.append(f"표 {self.area_numbers[node]}{cell}")
                cell = ""
            elif tag == "caption":
                parts.append("캡션")
            node = self.parents.get(node)
        where = hwpx_analyze.where_label(self.sections[self.owner[el]], " · ".join(reversed(parts)) or "body",
                                         len(self.names) > 1)
        self.locations[el] = rank, where
        return rank, where

    def matches(self, find, filter_marks=False, paras=None):
        if paras is None:
            paras = self.paragraphs()
        hits = [(p, i, i + len(find)) for p in paras for i in self.original(p).hits(find, filter_marks)]
        # 바깥 문단 중간에 삽입된 표·글상자도 실제 글자가 나온 순서로 정렬한다.
        hits.sort(key=lambda h: (self.location(h[0])[0], self.text_order[self.original(h[0]).span(h[1])[2]]))
        return hits

    # 저장 ------------------------------------------------------------------
    def xml_bytes(self, el):
        """견본 크기를 잴 때와 저장할 때 같은 원문을 복원한다."""
        body = ET.tostring(el, encoding="utf-8")
        if self.comments:
            body = re.sub(rb'<(?:[^\s<>:]+:)?hiddenComment raw="(\d+)" />',
                          lambda m: self.comments[int(m[1])], body)
        return body

    def serialize(self, name: str) -> bytes:
        text = self.raw[name].decode("utf-8")
        m = re.search(r"<(?![?!])[^>]*>", text)
        head = text[:m.end()]
        for prefix, uri in self.namespaces[name]:
            ET.register_namespace(prefix, uri)
        body = self.xml_bytes(self.roots[name])
        qname = re.match(r"<([^\s>/]+)", m.group(0)).group(1)
        if not body.startswith(("<" + qname).encode("utf-8")):
            raise HwpxError("save_failed", f"{name}의 루트 태그 이름이 바뀌어 저장을 중단했습니다.")
        return head.encode("utf-8") + body[body.index(b">") + 1:]

    def _verify_saved(self, tmp):
        # 생성 표는 재독 전 크기·칸 주소와 문단 값만 남긴다. fill의 편집 트리는 재사용한다.
        grids, saved_dims, offsets = {}, {}, {}
        if self.expected_tables:
            tables = []
            for sec in self.names:
                section_tables = [e for e in self.roots[sec].iter() if local(e.tag) == "tbl"]
                offsets[sec] = len(tables)
                tables.extend(section_tables)
                if sec not in self.dirty:
                    # 그대로 복사한 섹션은 숨은 설명 안의 표를 제외한 원래 순서를 쓴다.
                    saved_dims[sec] = [self._dimensions(t) for t in section_tables]
            if not self.expected_tables.keys() <= set(tables):
                raise HwpxError("save_failed", "생성한 표를 다시 읽은 결과와 맞출 수 없습니다.")
            for i, tbl in enumerate(tables):
                if tbl in self.expected_tables:
                    grids[i] = (self.expected_tables[tbl], self._dimensions(tbl), list(self._grid_cells(tbl)))

        texts, comments = {}, {}
        for name in self.dirty:
            root = self.roots[name]
            texts[name] = [self.expected[p] if p in self.expected else paragraph_text(p)
                           for p in root.iter() if local(p.tag) == "p"]
            if self.comments:
                comments[name] = [self.comments[int(e.get("raw"))] for e in root.iter()
                                  if local(e.tag) == "hiddenComment"]
        if not self.expected_controls:  # 칸별 부호 대조에는 원래 트리의 칸 순서가 필요하다.
            for tbl in self.expected_tables:
                del tbl[:]

        new_doc = load(tmp)
        checked = {s["name"] for s in new_doc.sections}

        # reader가 보정하기 전의 행 경계·주소·병합값을 두 재독 경로에서 똑같이 대조한다.
        rows, positions = Counter(), Counter()

        def verify_row(i, tr):
            if i not in grids:
                return
            (nr, nc), _, cells = grids[i]
            r = rows[i]
            rows[i] += 1
            for tc in children(tr, "tc"):
                j = positions[i]
                positions[i] += 1
                addr, span = first_child(tc, "cellAddr"), first_child(tc, "cellSpan")
                if j >= len(cells) or addr is None or span is None:
                    raise HwpxError("save_failed", f"표 {i + 1}의 칸이나 주소·병합 범위가 다릅니다.")
                row, col, rs, cs = cells[j]
                raw = (addr.get("rowAddr"), addr.get("colAddr"), span.get("rowSpan"), span.get("colSpan"))
                if (row != r or not (1 <= rs <= nr - r and 1 <= cs <= nc - col)
                        or raw != tuple(map(str, cells[j]))):
                    raise HwpxError("save_failed", f"표 {i + 1}의 행이나 칸 주소·병합 범위가 다릅니다.")

        def verify(name):
            if name not in self.dirty:
                return pkg.read_xml(name)
            expected = iter(texts.pop(name))
            mismatch = f"{name}에 저장한 문단의 위치나 값이 예상과 다릅니다."
            if grids and name in checked and name not in comments and not self.expected_controls:
                # load가 이미 XML 안전성과 깊이를 검사했다. 문단 시작 순서로 대조하고
                # 표의 직계 행만 칸 대조 후 비운다. t 아래의 동명 요소 뒤 글자도 문단 값이다.
                stack, path = [], []
                dims = saved_dims[name] = []
                active = []
                # load → _parse_xml이 UTF-8 선언과 BOM을 검사한 섹션만 이 경로로 온다.
                # expat에 인코딩을 명시해 utf8 별칭도 같은 UTF-8 바이트로 해석한다.
                try:
                    events = ET.iterparse(io.BytesIO(pkg._xml_bytes(name)), events=("start", "end"),
                                          parser=ET.XMLParser(encoding="utf-8"))
                    for event, node in events:
                        tag = local(node.tag)
                        if event == "start":
                            path.append(tag)
                        else:
                            path.pop()
                        if tag == "p":
                            if event == "start":
                                stack.append(next(expected, None))
                            elif stack.pop() != paragraph_text(node):
                                raise HwpxError("save_failed", mismatch)
                        elif tag == "tbl":
                            if event == "start":
                                active.append(offsets[name] + len(dims))
                                dims.append(self._dimensions(node))
                            else:
                                i = active.pop()
                                if i in grids and len(children(node, "tr")) != rows[i]:
                                    raise HwpxError("save_failed", f"표 {i + 1}의 행 경계가 다릅니다.")
                        elif tag == "tr" and event == "end" and path and path[-1] == "tbl":
                            verify_row(active[-1], node)
                            # 자손 문단은 이미 대조했다. 행 자체와 tail은 그대로 둔다.
                            del node[:]
                except (ET.ParseError, expat.ExpatError, LookupError, ValueError):
                    raise HwpxError("broken_xml", f"{name}의 XML이 손상되어 읽을 수 없습니다.")
                if next(expected, None) is not None:
                    raise HwpxError("save_failed", mismatch)
                return events.root
            root = pkg.read_xml(name)
            if name in comments:
                saved = []
                _protect_comments(root, pkg.read_bytes(name), saved)
                if saved != comments.pop(name):
                    raise HwpxError("save_failed", f"{name}에 저장한 숨은 설명이 원본과 다릅니다.")
            if grids and name in offsets:
                dims = saved_dims[name] = []
                for tbl in root.iter():
                    if local(tbl.tag) == "tbl":
                        for tr in children(tbl, "tr"):
                            verify_row(offsets[name] + len(dims), tr)
                        dims.append(self._dimensions(tbl))
            if (any(next(expected, None) != paragraph_text(p) for p in root.iter() if local(p.tag) == "p")
                    or next(expected, None) is not None):
                raise HwpxError("save_failed", mismatch)
            if self.expected_controls:
                cells = (e for e in root.iter() if local(e.tag) == "tc")
                for tc in self.roots[name].iter():
                    if local(tc.tag) == "tc":
                        other = next(cells, None)
                        if tc not in self.expected_controls:
                            continue
                        counts, order = self.expected_controls[tc]
                        sub = first_child(other, "subList") if other is not None else None
                        if (sub is None or _control_counts(other) != counts or
                                _control_order(r for p in children(sub, "p") for r in children(p, "run")) != order):
                            raise HwpxError("save_failed", f"{name}에 저장한 칸의 조판 부호나 순서가 원본과 다릅니다.")

            return root

        # 일반 load에서 건너뛰는 settings.xml 등도 입력과 같은 누적 한도로 검사한다.
        pkg = Package(tmp)
        with pkg.zf:
            validate_package(pkg, self.doc.unresolved_spine, verify)
        if grids:
            saved = [dims for sec in self.names for dims in saved_dims.get(sec, ())]
            if len(tables) != len(new_doc.tables) or len(saved) != len(tables):
                raise HwpxError("save_failed", "생성한 표를 다시 읽은 결과와 맞출 수 없습니다.")
            for i, (dims, generated, cells) in grids.items():
                read = new_doc.tables[i]
                # reader가 한도에서 잘라 낸 값만으로는 잘못된 257열을 구별할 수 없다.
                if not (dims == generated == saved[i] == (read.rows, read.cols) and rows[i] == read.rows
                        and positions[i] == len(cells) and self._same_cells(cells, read)):
                    raise HwpxError("save_failed", f"표 {read.number}의 크기나 칸 주소가 입력과 다릅니다.")
        return new_doc

    def save(self, out: str, extra: Optional[Dict[str, bytes]] = None, preview=None, json_path=None):
        """검증을 마친 임시 파일만 결과 경로로 옮긴다."""
        out = output_path(out)
        check_paths(self.path, out, preview, json_path)
        changed = {name: self.serialize(name) for name in self.dirty}
        # 접두어·빈 태그·줄 배치 캐시 등으로 달라진 실제 크기는 압축 전에 확인한다.
        for name in changed:
            if len(changed[name]) > MAX_XML_BYTES:
                raise HwpxError("too_large", f"{name}의 XML 크기가 안전 한도를 넘습니다.")
        changed.update(extra or {})
        drop = {"Preview/PrvImage.png"}
        plain = (paragraph_text(p, _INLINE_TEXT) for p in self.paragraphs())
        summary = ""
        for text in plain:
            if text:
                summary += ("\r\n" if summary else "") + text[:1000]
                if len(summary) >= 1000:
                    break
        changed["Preview/PrvText.txt"] = summary[:1000].encode("utf-8")
        infos = [i for i in self.pkg.zf.infolist() if i.filename not in drop]
        if not self.pkg.has("Preview/PrvText.txt"):
            infos.append(zipfile.ZipInfo("Preview/PrvText.txt"))
        infos.sort(key=lambda i: i.filename != "mimetype")  # mimetype은 맨 앞
        folder = os.path.dirname(out)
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
                if not changed.keys() <= set(z.namelist()):
                    raise HwpxError("save_failed", "저장한 문서에서 변경한 항목이 누락되었습니다.")
            del data
            changed.clear()
            del plain
            new_doc = self._verify_saved(tmp)
            umask = os.umask(0)
            os.umask(umask)
            os.chmod(tmp, 0o666 & ~umask)   # 임시 파일은 0600으로 만들어지므로 보통 파일 권한으로 바꾼다
            check_paths(self.path, out, preview, json_path)
            os.replace(tmp, out)
            new_doc.path = out
            return new_doc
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


def resolve(ed: Editor, doc: Document, item: dict, matches=None) -> dict:
    """아직 바꾸지 않은 양식에서 대상 요소 또는 문단별 글자 범위를 확정한다."""
    helpers = {"label": {"table"}, "cell": set(), "find": {"nth", "all", "literal"}, "name": {"kind"}}
    targets = [k for k in helpers if k in item]
    if len(targets) != 1:
        raise FillError("bad_target", "label·cell·name·find 중 정확히 하나만 지정하세요.")
    target = targets[0]
    unused = set(item) - {target, "overwrite", "value"} - helpers[target]
    if unused:
        raise FillError("bad_target", f"{target}에서 쓰지 않는 키입니다({', '.join(sorted(unused))}).")
    if "kind" in item and item["kind"] not in ("cell", "field"):
        raise FillError("bad_target", "kind는 name과 함께 cell 또는 field로 지정하세요.")
    for key in ("overwrite", "all", "literal"):
        if key in item and not isinstance(item[key], bool):
            raise FillError("bad_target", f"{key}는 true 또는 false여야 합니다(따옴표 없이).")
    for key in ("cell", "label", "name"):
        if key in item and (not isinstance(item[key], str) or not item[key].strip()):
            raise FillError("bad_target", f"{key}는 비어 있지 않은 문자열이어야 합니다.")
    for key in ("table", "nth"):
        if key in item and (type(item[key]) is not int or item[key] < 1):
            raise FillError("bad_target", f"{key}는 1 이상의 정수여야 합니다.")
    if "nth" in item and "all" in item:
        raise FillError("bad_target", "nth와 all은 함께 쓸 수 없습니다.")
    if not isinstance(item.get("value"), str):
        raise FillError("bad_value", "value는 문자열이어야 합니다.")
    if "label" in item and not norm(item["label"]):
        raise FillError("bad_target", "공백과 콜론을 뺀 label이 비어 있습니다.")
    if "find" in item:
        find = item["find"]
        if not isinstance(find, str) or not find:
            raise FillError("bad_target", "find는 비어 있지 않은 문자열이어야 합니다.")
        nth = item.get("nth")
        filter_marks = item.get("all") and not item.get("literal")
        hits = (matches or ed.matches)(find, bool(filter_marks))
        if not item.get("all"):
            hits = hits[(nth or 1) - 1:(nth or 1)]
        n = len(hits)
        if not n and nth is not None:
            raise FillError("not_found", f"'{find}'의 {nth}번째 자리가 없습니다. slots 목록의 nth를 확인하세요.")
        if not n:
            raise FillError("not_found", f"'{find}'을(를) 찾지 못했습니다(줄바꿈·탭을 사이에 둔 글자와 개체·필드·표 칸 경계를 넘는 글자는 찾지 않음).")
        places = ", ".join(dict.fromkeys(ed.location(p)[1] for p, _, _ in hits))
        where = f"{places} 글자 '{find}'" + (f" ({nth}번째)" if nth else "")
        return {"where": where, "before": find, "count": n, "hits": hits}
    if "name" in item:
        name = item["name"]
        cells = [(t.number, c["row"] + 1, c["col"] + 1) for t in doc.tables for c in t.cells if c["name"] == name]
        fields = ed.fields(name)
        if item.get("kind") == "cell":
            fields = []
        elif item.get("kind") == "field":
            cells = []
        if len(cells) + len(fields) > 1:
            raise FillError("ambiguous", "이름이 겹칩니다. kind를 cell 또는 field로 지정하거나 cell 주소를 쓰세요.")
        if cells:
            t, r, c = cells[0]
            tc = ed.cell(t, r, c)
            return {"where": f"{ed.location(tc)[1]} [{name}]", "tc": tc}
        if not fields:
            raise FillError("not_found", f"이름 '{name}'인 칸이나 CLICK_HERE 누름틀이 없습니다.")
        p, begin = fields[0]
        node = p
        while node is not None:
            if local(node.tag) == "tbl" and ed.tables.index(node) + 1 in ed.unsafe_tables:
                raise FillError("table_mismatch", "읽기 한도를 넘거나 원본과 주소가 다른 표 안의 누름틀입니다.")
            node = ed.parents.get(node)
        start, end, before, anchor, texts = ed.field_range(p, begin, item.get("overwrite", False))
        return {"where": f"{ed.location(p)[1]} 누름틀 [{name}]", "before": before, "field": (p, begin, anchor, texts),
                "hits": [(p, start, end)]}
    if "cell" in item:
        table, row, col = parse_cell_ref(item["cell"])
    else:
        found = find_label(doc, item["label"], item.get("table"))
        if not found:
            raise FillError("not_found", f"이름표 '{item['label']}' 칸을 찾지 못했습니다.")
        if len(found) > 1:
            where = ", ".join(f"표 {a} ({b},{c})" for a, b, c in found[:6])
            raise FillError("ambiguous", f"이름표 '{item['label']}'에 해당하는 칸이 여러 개입니다: {where}. table이나 cell로 지정해 주세요.")
        table, row, col = found[0]
    tc = ed.cell(table, row, col)
    return {"where": ed.location(tc)[1], "tc": tc}


def xml_text_size(text, prefix_size=3):
    """이스케이프와 한글 줄바꿈을 포함한 UTF-8 크기. 치환 문자열을 미리 만들지 않는다."""
    return (len(text.encode("utf-8")) + 4 * text.count("&") + 3 * (text.count("<") + text.count(">"))
            + (len(b"<lineBreak />") + prefix_size - 1) * text.count("\n"))


def check_fill_size(ed, plans, items, skipped):
    # v1.5.0의 원본 기준 검사와 별개로, 긴 접두어의 증폭은 삽입할 글자만 센다.
    sizes, tags, inserted = Counter(), Counter(), Counter()
    for i, plan in plans.items():
        if i in skipped:
            continue
        value = items[i - 1]["value"]
        added = xml_text_size(value)
        breaks = value.count("\n")
        if "tc" in plan:
            tc = plan["tc"]
            name = ed.owner[tc]
            _, paras, _, _ = plan["cell_content"]
            sizes[name] += added - sum(xml_text_size(paragraph_text(p)) for p in paras)
            if breaks:
                # 칸 안에서는 줄마다 첫 문단의 서식을 복제한다.
                sample = ed.xml_bytes(paras[0])
                sizes[name] += breaks * max(0, len(sample) - xml_text_size(paragraph_text(paras[0])))
                tags[name] += breaks * sample.count(b"<")
            continue
        counts = Counter(ed.owner[p] for p, _, _ in plan["hits"])
        delta = added - xml_text_size(plan["before"])
        for name, count in counts.items():
            prefix = ed.prefix_sizes[name]
            if prefix > 3 and breaks and "\r" not in value:
                # 앞 원문의 CR과 합쳐질 수 있는 첫 LF는 제외한다.
                inserted[name] += count * xml_text_size(value[1:] if value.startswith("\n") else value, prefix)
            # 원본 기준 검사에는 hp:보다 짧아진 만큼만 빼고 긴 접두어 차액은 더하지 않는다.
            sizes[name] += count * (delta - max(0, 3 - prefix) * breaks)
            tags[name] += count * breaks
    for name, delta in sizes.items():
        if len(ed.raw[name]) + delta > MAX_XML_BYTES:
            raise HwpxError("too_large", f"{name}의 예상 크기가 한도를 넘습니다. 치환 횟수나 값의 길이를 줄여 주세요.")
        if tags[name] and ed.raw[name].count(b"<") + tags[name] > MAX_XML_TAGS:
            raise HwpxError("too_complex", f"{name}의 예상 태그 수가 한도를 넘습니다. 치환 횟수나 줄바꿈을 줄여 주세요.")
    for name, size in inserted.items():
        if size > MAX_XML_BYTES:
            raise HwpxError("too_large", f"{name}의 예상 크기가 한도를 넘습니다. 치환 횟수나 값의 길이를 줄여 주세요.")


def apply_items(ed, items):
    # 원문 범위를 확정하는 동안만 같은 검색의 순번 목록을 공유한다.
    matches = lru_cache(maxsize=8)(ed.matches)
    plans, results = {}, {}
    ranges, owners = defaultdict(list), defaultdict(set)
    conflicts = set()

    def fail(i, exc):
        results[i] = {"index": i, "ok": False, "error": exc.code, "message": exc.message, "item": items[i - 1]}

    for i, item in enumerate(items, 1):
        try:
            plan = plans[i] = resolve(ed, ed.doc, item, matches)
        except FillError as exc:
            fail(i, exc)
            continue
        if "tc" in plan:
            for p in plan["tc"].iter():
                if local(p.tag) == "p":
                    owners[p].add(i)
        if "field" in plan:
            owners[plan["field"][1]].add(i)
        for p, start, end in plan.get("hits", []):
            ranges[p].append((start, end, i))
    matches.cache_clear()
    for ids in owners.values():
        if len(ids) > 1:
            conflicts.update(ids)

    def order(span):
        a, b, i = span
        field = plans[i].get("field")
        return a, b, ed.field_order[field[1]] if field else -1

    # 같은 자리와 일부라도 겹치는 범위는 양쪽 모두 제외한다.
    for p, spans in ranges.items():
        if p in owners:
            conflicts.update(owners[p] | {j for _, _, j in spans})
        last, prev = -1, None
        spans.sort(key=order)
        for start, end, i in spans:
            if start < last:
                conflicts.update((prev, i))
            if end > last:
                last, prev = end, i
    for i, plan in plans.items():
        if i not in conflicts and "field" not in plan:
            try:
                overwrite = items[i - 1].get("overwrite", False)
                if "tc" in plan:
                    plan["cell_content"] = ed.cell_content(plan["tc"], overwrite)
                for p, start, end in plan.get("hits", []):
                    begin = ed.check_field_hit(p, start, end, overwrite)
                    if begin is not None:
                        plan.setdefault("field_hits", set()).add(begin)
            except FillError as exc:
                fail(i, exc)
    check_fill_size(ed, plans, items, conflicts | set(results))
    for p, spans in ranges.items():
        # 누름틀은 아래에서 요소를 직접 고친다. 같은 문단의 다른 글자는 원래 위치에서 먼저 바꾼다.
        original = ed.original(p).text
        edits, expected, pos = [], [], 0
        for a, b, i in spans:
            if i in conflicts or i in results:
                continue
            value = items[i - 1]["value"]
            expected.extend((original[pos:a], value))
            pos = b
            if "field" not in plans[i]:
                edits.append((a, b, value))
        expected.append(original[pos:])
        ed.expected[p] = "".join(expected)
        if edits:
            replace_ranges(p, edits)
            ed.touch(p)
    for i, plan in plans.items():
        if i in results:
            continue
        if i in conflicts:
            fail(i, FillError("conflict", "다른 항목과 대상이 겹칩니다. 원본에서 겹치지 않는 자리를 지정하세요."))
            continue
        item = items[i - 1]
        value = item["value"]
        plan.pop("hits", None)
        for begin in plan.pop("field_hits", ()):
            begin.set("dirty", "1")
        try:
            if "tc" in plan:
                del plan["tc"]
                plan["before"] = ed.set_cell(*plan.pop("cell_content"), value)
            elif "field" in plan:
                ed.set_field(*plan.pop("field"), value)
            results[i] = {"index": i, "ok": True, "value": value, **plan}
        except FillError as exc:
            fail(i, exc)
    return [results[i] for i in sorted(results)]


# ---------------------------------------------------------------------------
# 명령
# ---------------------------------------------------------------------------

def collect_slots(doc: Document, max_items: int, editor: "Optional[Editor]" = None) -> dict:
    ed = editor or Editor(doc.path, doc)
    # 주소가 잘린 표는 후보 수에서도 제외한다.
    limit = sum(len(t.cells) for t in doc.tables) if ed.unsafe_tables else max_items
    st = hwpx_analyze.structure(doc, max_items=max(limit, max_items))
    totals = {}
    for key in ("empty_cells", "named_cells"):
        if not ed.tables_match or ed.unsafe_tables:
            rows = [c for c in st[key] if ed.tables_match and c["table"] not in ed.unsafe_tables]
            totals[key], st[key] = len(rows), rows[:max_items]
        else:
            totals[key] = st["summary"][key]

    targets = {(c["table"], c["row"], c["col"]) for kind in ("empty_cells", "named_cells") for c in st[kind]}
    by_addr = {}
    for number in {t for t, _, _ in targets}:
        for tr in children(ed.tables[number - 1], "tr"):
            for tc in children(tr, "tc"):
                addr = first_child(tc, "cellAddr")
                key = number, to_int(addr.get("rowAddr")) + 1, to_int(addr.get("colAddr")) + 1
                if key in targets:
                    by_addr[key] = tc

    def cell_flags(c):
        try:
            ed.cell_content(by_addr[c["table"], c["row"], c["col"]], True)
        except FillError as exc:
            if exc.code == "has_objects":
                return {"has_objects": True, "message": exc.message}
        return {}

    def cell_where(c):
        return ed.location(ed.tables[c["table"] - 1])[1] + f" ({c['row']},{c['col']})"

    cells = [{"label": c["label"], "where": cell_where(c), **cell_flags(c),
              "fill": {"cell": f"표 {c['table']} ({c['row']},{c['col']})", "value": ""}}
             for c in st["empty_cells"]]
    names = Counter(c["name"] for t in doc.tables for c in t.cells if c["name"])
    named = []
    for c in st["named_cells"]:
        name = c["name"]
        fill = ({"cell": f"표 {c['table']} ({c['row']},{c['col']})", "value": ""} if names[name] > 1
                else {"name": name, "kind": "cell", "value": ""})
        named.append({"name": name, "where": cell_where(c), "filled": c["filled"], "fill": fill, **cell_flags(c)})
    fields = []
    totals["click_fields"] = 0
    for begin in ed.field_order:
        name = begin.get("name")
        if begin.get("type") != "CLICK_HERE" or not name:
            continue
        totals["click_fields"] += 1
        if len(fields) >= max_items:
            continue
        entry = {"name": name, "where": ed.location(begin)[1]}
        if len(ed.fields(name)) != 1:
            entry["fill"] = None
            entry["message"] = ("같은 이름의 누름틀이 여러 개라 이름으로 지정할 수 없습니다. "
                                "한글에서 이름을 다르게 지정하거나 표시 글자와 순서를 확인해 find와 nth를 쓰세요.")
        else:
            entry["fill"] = {"name": name, "kind": "field", "value": ""}
        fields.append(entry)
    # 표시와 순번 모두 치환과 같은 원문에서 찾는다.
    paras = list(ed.paragraphs())
    found, previous = {}, Counter()
    totals["placeholders"] = 0
    for p in paras:
        search = ed.original(p)
        for (a, b), kind in search.marks().items():
            totals["placeholders"] += 1
            key = kind, search.text[a:b]
            found[key] = None
            if a not in search.extra_boxes:
                previous[key] += 1
    # 추가된 체크박스가 이전 표시 한도 안의 날짜를 밀어내지 않게 한다.
    rank, date_positions = 0, {}
    for key, count in previous.items():
        if key[0] == "날짜 빈칸":
            date_positions[key] = rank
        rank += count
    marks, dates = [], {}
    for kind, mark in found:
        pos = date_positions.get((kind, mark))
        if (pos if pos is not None else len(marks)) >= max_items:
            continue
        places = ed.matches(mark, paras=paras)
        for k, (p, i, end) in enumerate(places, start=1):
            if (pos if pos is not None else len(marks)) >= max_items:
                break
            # 순번(k)은 모든 일치로 매기되(바꿀 때와 같게), 자리표시가 아닌 것은 보여 주지 않는다:
            # 줄 맨 앞 □(글머리 기호), ○○○ 안쪽의 ○○처럼 같은 기호가 이어진 더 긴 표시의 일부
            if (i, end) not in ed.original(p).marks():
                continue
            fill = {"find": mark, "value": ""}
            if len(places) > 1:
                fill["nth"] = k
            row = {"kind": kind, "text": mark, "nth": k if len(places) > 1 else None, "total": len(places),
                   "where": ed.location(p)[1], "context": ed.original(p).context(i, end), "fill": fill}
            if pos is None:
                marks.append(row)
            else:
                dates[pos] = row
                pos += 1
    marks = _merge_dates(marks, dates, max_items)
    totals["label_values"] = st["summary"]["label_value_pairs"]
    slots = {"empty_cells": cells, "named_cells": named, "click_fields": fields, "placeholders": marks,
             "label_values": st["label_value_pairs"][:max_items]}
    omitted = {key: totals[key] - len(rows) for key, rows in slots.items()}
    return {"warnings": ed.warnings, **slots, "totals": totals, "omitted": omitted}


def cmd_slots(args) -> int:
    doc = load(args.file)
    slots = collect_slots(doc, args.max_items)
    if args.format == "json":
        emit_json({"ok": True, **slots})
        return 0
    out = [f"# 채울 자리: {os.path.basename(args.file)}", ""]
    out.extend(f"- **주의**: {w}" for w in slots["warnings"])

    def block(title, rows, fmt):
        out.append(f"## {title} ({len(rows)})")
        out.extend(fmt(r) for r in rows) if rows else out.append("- 없음")
        out.append("")

    def cell_hint(r):
        return r.get("message") or f"`{json.dumps(r['fill'], ensure_ascii=False)}`"

    block("빈 표 칸", slots["empty_cells"],
          lambda r: f"- {r['label']} ({r['where']}) → {cell_hint(r)}")
    block("이름 붙은 칸", slots["named_cells"],
          lambda r: f"- {r['name']} ({r['where']}){' (채워져 있음)' if r['filled'] else ''} → {cell_hint(r)}")
    block("누름틀", slots["click_fields"],
          lambda r: f"- {r['name']} ({r['where']}) → " + (r.get("message") or f"`{json.dumps(r['fill'], ensure_ascii=False)}`"))
    block("자리표시·체크박스", slots["placeholders"],
          lambda r: (f"- {r['kind']} `{r['text']}`" + (f" {r['nth']}/{r['total']}번째" if r["nth"] else "")
                     + f" ({r['where']}): {r['context']} → `{json.dumps(r['fill'], ensure_ascii=False)}`"))
    if slots["label_values"]:
        out.append("## 이미 채워진 항목(참고)")
        out.extend(f"- 표 {r['table']} {r['label']}: {r['value']}" for r in slots["label_values"][:30])
        out.append("")
    if any(r["nth"] for r in slots["placeholders"]):
        out.append("같은 글자가 여러 곳에 있으면 `nth`로 몇 번째인지 지정한다. 모두 같은 값이면 nth 대신 `\"all\": true`.")
    if slots["omitted"]["placeholders"]:
        out.append(f"자리표시가 많아 {args.max_items}개까지만 보였습니다. --max-items로 늘릴 수 있습니다.")
    out.append("값 JSON 예: `[{\"label\": \"성명\", \"value\": \"홍길동\"}, {\"find\": \"○○○\", \"value\": \"…\"}]`")
    emit("\n".join(out))
    return 0


def load_values(path: str) -> List[dict]:
    try:
        with open(path, encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except ValueError as exc:
        raise FillError("bad_values", f"값 파일을 읽지 못했습니다: {exc}")
    check_strings(data, "values")
    items = data.get("fills") if isinstance(data, dict) else data
    if not isinstance(items, list) or not all(isinstance(x, dict) for x in items):
        raise FillError("bad_values", "값 파일은 항목 목록(또는 {\"fills\": [...]})이어야 합니다.")
    if not items:
        raise FillError("bad_values", "채울 항목을 하나 이상 지정하세요.")
    for item in items:
        if isinstance(item.get("value"), str):
            item["value"] = item["value"].replace("\r\n", "\n").replace("\r", "\n")
    return items


def cmd_fill(args) -> int:
    args.out = output_path(args.out)
    if args.preview is not None:
        args.preview = output_path(args.preview)
    check_paths(args.file, args.out, args.preview, args.values)
    items = load_values(args.values)
    doc = load(args.file)
    try:
        ed = Editor(args.file, doc)
    except FillError as exc:
        # 필드 구조 오류는 부분 저장도 불가하다. 기존 항목별 오류 형식도 유지한다.
        exc.results = [{"index": i, "ok": False, "error": exc.code, "message": exc.message, "item": item}
                       for i, item in enumerate(items, 1)]
        raise
    results = apply_items(ed, items)
    failed = [r for r in results if not r["ok"]]
    saved = None
    check = {}
    warnings = list(ed.warnings)
    if not failed or args.partial:
        if ed.dirty:
            new_doc = ed.save(args.out, preview=args.preview, json_path=args.values)
            saved = args.out
            st = hwpx_analyze.structure(new_doc, max_items=0)
            # 읽기용 평문에서는 필드·개체의 경계가 사라질 수 있다. 검증한 문단을 새로 검색한다.
            remaining = sum(len(ParagraphSearch(p).marks()) for p in ed.paragraphs())
            check = {"reopened": True, "values_missing": [], "empty_cells_left": st["summary"]["empty_cells"],
                     "placeholders_left": remaining}
    report = {"ok": bool(saved) and (not failed or args.partial), "saved": saved, "results": results,
              "check": check, "warnings": warnings}
    if saved and args.preview:
        add_preview(report, check, args.file, saved, args.preview, args.values)
    if args.format == "json":
        emit_json(report)
    else:
        out = ["# 양식 채우기 결과", ""]
        if "error" in report:
            out.append(f"- 실패 [{report['error']}]: {report['message']}")
        out.append(f"- 저장: {saved}" if saved else "- 저장하지 않음" + (" (채우지 못한 항목이 있음, --partial로 나머지만 저장 가능)" if failed else " (바뀐 곳 없음)"))
        out.append(f"- 채움 {len(results) - len(failed)}건, 실패 {len(failed)}건")
        if check:
            out.append(f"- 다시 열어 확인: 남은 빈 표 칸 {check['empty_cells_left']}개, 남은 자리표시·체크박스 {check['placeholders_left']}개"
                       + (f", 값이 보이지 않는 항목 {check['values_missing']}" if check["values_missing"] else ""))
            if check.get("preview"):
                out.extend([f"- 미리보기: {check['preview']}", preview_summary(check["preview_stats"])])
        out.extend(f"- **주의**: {w}" for w in warnings)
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
    return 2 if "error" in report else (0 if report["ok"] else 1)


def build_parser() -> argparse.ArgumentParser:
    ap = _ArgumentParser(description="HWPX(한글) 양식 채우기")
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("slots", help="채울 자리 목록")
    p.add_argument("file")
    p.add_argument("--format", choices=["md", "json"], default="md")
    p.add_argument("--max-items", type=_number, default=200)
    p = sub.add_parser("fill", help="값을 채워 새 파일로 저장")
    p.add_argument("file")
    p.add_argument("--values", required=True, help="채울 값 JSON 파일")
    p.add_argument("--out", "-o", required=True, help="저장할 .hwpx 경로(원본과 달라야 함)")
    p.add_argument("--preview", help="결과 미리보기 HTML 경로")
    p.add_argument("--partial", action="store_true", help="일부 항목이 실패해도 나머지를 채워 저장")
    p.add_argument("--format", choices=["md", "json"], default="md")
    return ap


def parse_args(parser, argv):
    argv = sys.argv[1:] if argv is None else argv
    try:
        return parser.parse_args(argv)
    except UsageError as exc:
        as_json = "--format=json" in argv or any(a == "--format" and b == "json" for a, b in zip(argv, argv[1:]))
        args = argparse.Namespace(command=argv[0] if argv else None, format="json" if as_json else "md")
        report_error(args, FillError(exc.code, str(exc)), 1)
        return None


def main(argv: Optional[List[str]] = None) -> int:
    use_utf8_output()
    args = parse_args(build_parser(), argv)
    if args is None:
        return 1
    try:
        return cmd_slots(args) if args.command == "slots" else cmd_fill(args)
    except FillError as exc:
        return report_error(args, exc, 1)
    except (HwpxError,) + IO_ERRORS as exc:
        return report_error(args, exc)


if __name__ == "__main__":
    sys.exit(main())
