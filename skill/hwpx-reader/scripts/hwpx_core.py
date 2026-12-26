"""HWPX(한글 OWPML) 문서 읽기 핵심 모듈.

파이썬 표준 라이브러리만 사용한다(zipfile, xml.etree). 외부 패키지가 없는
ChatGPT·Claude 코드 실행 샌드박스에서도 그대로 동작하도록 하기 위함이다.

공개 API:
    load(path)  -> Document   HWPX 파일을 열어 본문·표·서식 정보를 해석한다.
    HwpxError                 사용자에게 그대로 보여 줄 수 있는 한국어 오류.
"""

from __future__ import annotations

import posixpath
import re
import struct
import sys
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections import Counter
from typing import Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# 안전 한도: 외부에서 받은 파일이므로 압축 폭탄·과도한 크기를 막는다.
# ---------------------------------------------------------------------------
MAX_FILE_BYTES = 300 * 1024 * 1024        # .hwpx 파일 자체 크기
MAX_ENTRIES = 10_000                      # ZIP 항목 수
MAX_XML_BYTES = 80 * 1024 * 1024          # XML 항목 하나의 압축 해제 크기
MAX_TOTAL_XML_BYTES = 400 * 1024 * 1024   # 읽는 XML 전체 합계

MAX_XML_TAGS = 1_000_000                 # 파트 하나의 '<' 개수. 실제 문서는 쪽당 500개쯤(28쪽 계획서 1만 5천 개)이라 2천 쪽 분량까지 허용
MAX_TOTAL_XML_TAGS = 2_000_000           # 문서 전체 합계
MAX_GRID_CELLS = 1_000_000               # 문서 전체 행 배열·격자 및 병합 순회 한도
MAX_FILL_CHARS = 4_000_000               # 병합으로 추가 복제되는 글자
_ZIP_ERRORS = (zipfile.BadZipFile, RuntimeError, OSError, EOFError, ValueError, OverflowError,
               struct.error, zlib.error)
try:
    import lzma
except ImportError:  # 선택 확장이 없어도 일반 DEFLATE 문서는 읽는다.
    pass
else:
    _ZIP_ERRORS += (lzma.LZMAError,)

OLE_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
ZIP_SIGNATURES = (b"PK\x03\x04", b"PK\x05\x06")
HWPX_MIMETYPE = "application/hwp+zip"

HWPUNIT_PER_MM = 7200 / 25.4  # 1인치 = 7200 HWPUNIT


class HwpxError(Exception):
    """읽기 실패. code는 기계용, message는 사용자에게 보여 줄 한국어 안내."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------------------
# XML 도우미
# ---------------------------------------------------------------------------

def local(tag) -> str:
    """'{namespace}name' -> 'name'. 주석·처리명령(tag가 함수)이면 ''."""
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def children(el, name: str):
    return [c for c in el if local(c.tag) == name]


def first_child(el, name: str):
    for c in el:
        if local(c.tag) == name:
            return c
    return None


def first_desc(el, name: str):
    for c in el.iter():
        if c is not el and local(c.tag) == name:
            return c
    return None


def to_int(value, default: int = 0) -> int:
    # HWPUNIT·개체 ID보다 훨씬 긴 숫자는 정수·실수로 변환하지 않는다.
    if isinstance(value, str) and len(value.strip()) > 20:
        raise HwpxError("invalid_number", "문서의 숫자 속성이 허용 범위를 벗어났습니다.")
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def use_utf8_output():
    """한국어 Windows에서 출력을 파이프로 받으면 cp949라 —, ✕ 같은 글자에서 멈춘다. UTF-8로 맞춘다."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and (stream.encoding or "").lower().replace("-", "") != "utf8":
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


_SCRIPT_MARK = re.compile(r"[\^_]\(([^()]*)\)")


def unscript(text: str) -> str:
    """위·아래첨자 표시 ^(…)·_(…)를 벗긴 글자(비교·글자 수 셈용)."""
    return _SCRIPT_MARK.sub(r"\1", text or "")


def meaningful_title(title: str) -> str:
    """문서 속성의 제목이 숫자·기호뿐이거나 너무 짧으면(한글이 자동으로 넣은 값) 빈 문자열."""
    t = (title or "").strip()
    if len(t) < 2 or re.fullmatch(r"[\d\s.\-_/()]+", t):
        return ""
    return t


def hwpunit_to_mm(value) -> float:
    return round(to_int(value) / HWPUNIT_PER_MM, 1)


MAX_TABLE_ROWS = 10000   # 표 한 개의 행·열 상한(손상 파일 방어). 실제 문서 표는 이보다 훨씬 작다.
MAX_TABLE_COLS = 256
MAX_XML_DEPTH = 300      # 정상 문서의 XML 깊이는 수십 단계다


def _depth_ok(root) -> bool:
    stack = [(root, 1)]
    while stack:
        el, d = stack.pop()
        if d > MAX_XML_DEPTH:
            return False
        stack.extend((c, d + 1) for c in el)
    return True


def _parse_xml(data: bytes, name: str):
    # DTD·엔티티 선언은 정상 HWPX에 쓰이지 않는다. 엔티티 확장 공격을 원천 차단.
    # HWPX의 XML은 UTF-8이다. UTF-16·32처럼 0 바이트가 섞인 인코딩은 아래 글자 검사를 피해 갈 수 있어 받지 않는다.
    if data.count(b"<") > MAX_XML_TAGS:
        raise HwpxError("too_complex", f"{name}의 XML 태그 수가 안전 한도를 넘었습니다.")
    if re.search(br"<!DOCTYPE|<!ENTITY", data, re.I):
        raise HwpxError("unsafe_xml", f"{name}에 허용되지 않는 DTD/엔티티 선언이 있어 읽기를 중단했습니다.")
    try:
        xml = data.decode("utf-8-sig")
        decl = re.match(r"<\?xml\s[^?]*", xml)
        enc = re.search(r"""\bencoding\s*=\s*["']([^"']*)""", decl.group(), re.I) if decl else None
        if "\x00" in xml or (enc and enc.group(1).lower() not in ("utf-8", "utf8")):
            raise ValueError
    except ValueError:
        raise HwpxError("unsafe_xml", f"{name}이(가) UTF-8이 아닌 인코딩이라 읽지 않습니다.")
    try:
        root = ET.fromstring(xml)
    except (ET.ParseError, LookupError, ValueError) as exc:
        raise HwpxError("broken_xml", f"{name}의 XML이 손상되어 읽을 수 없습니다 ({exc}).")
    if not _depth_ok(root):
        raise HwpxError("too_deep", f"{name}의 XML이 비정상적으로 깊게 중첩되어 있어 읽기를 중단했습니다.")
    return root


# ---------------------------------------------------------------------------
# 패키지(ZIP) 열기
# ---------------------------------------------------------------------------

class Package:
    """HWPX ZIP을 디스크에 풀지 않고 메모리에서 안전하게 읽는다."""

    def __init__(self, path: str):
        self.path = path
        try:
            with open(path, "rb") as fh:
                head = fh.read(8)
                fh.seek(0, 2)
                size = fh.tell()
        except FileNotFoundError:
            raise HwpxError("not_found", f"파일을 찾을 수 없습니다: {path}")
        except IsADirectoryError:
            raise HwpxError("not_found", f"파일이 아니라 폴더입니다: {path}")
        except OSError as exc:
            raise HwpxError("not_found", f"파일을 열 수 없습니다: {path} ({exc})")

        if head.startswith(OLE_SIGNATURE):
            raise HwpxError(
                "hwp_binary",
                "구형 한글 문서(.hwp)는 지원하지 않습니다. 한글에서 [파일 → 다른 이름으로 저장 → "
                "파일 형식: 한글 표준 문서(*.hwpx)]로 저장한 뒤 다시 올려 주세요.",
            )
        if size == 0:
            raise HwpxError("empty_file", "빈 파일(0바이트)입니다. 파일이 제대로 첨부되었는지 확인해 주세요.")
        if not head.startswith(ZIP_SIGNATURES):
            raise HwpxError(
                "not_hwpx",
                "HWPX 형식이 아닙니다. HWPX는 ZIP 기반 파일이어야 합니다. 한글에서 *.hwpx로 저장한 파일인지 확인해 주세요.",
            )
        if size > MAX_FILE_BYTES:
            raise HwpxError("too_large", f"파일이 너무 큽니다({size // (1024 * 1024)}MB). 300MB 이하만 읽습니다.")

        try:
            self.zf = zipfile.ZipFile(path)
        except _ZIP_ERRORS:
            raise HwpxError("broken_zip", "파일이 손상되었거나 ZIP 구조가 올바르지 않아 열 수 없습니다.")

        infos = self.zf.infolist()
        if len(infos) > MAX_ENTRIES:
            raise HwpxError("too_many_entries", "파일 안의 항목 수가 비정상적으로 많아 읽기를 중단했습니다.")
        self.infos = {i.filename: i for i in infos}
        self._xml_total = 0
        self._tag_total = 0
        self._counted_xml = set()

        names = set(self.infos)
        if "mimetype" in names:
            mt = self.read_bytes("mimetype", limit=1024).decode("ascii", "replace").strip()
            self.mimetype = mt
        else:
            self.mimetype = ""
        has_section = any(re.match(r"Contents/section\d+\.xml$", n) for n in names)
        if self.mimetype != HWPX_MIMETYPE and not has_section and "Contents/content.hpf" not in names:
            if "word/document.xml" in names:
                raise HwpxError("not_hwpx", "워드 문서(.docx)입니다. 이 스킬은 한글 HWPX 문서만 읽습니다.")
            if "xl/workbook.xml" in names:
                raise HwpxError("not_hwpx", "엑셀 문서(.xlsx)입니다. 이 스킬은 한글 HWPX 문서만 읽습니다.")
            raise HwpxError("not_hwpx", "ZIP 파일이지만 한글 HWPX 문서 구조(Contents/section*.xml)가 없습니다.")

        self._check_encryption()

    def _check_encryption(self):
        if "META-INF/manifest.xml" in self.infos:
            raw = self._xml_bytes("META-INF/manifest.xml", limit=1024 * 1024)
            _parse_xml(raw, "META-INF/manifest.xml")
            if b"encryption-data" in raw:
                raise HwpxError(
                    "encrypted",
                    "암호가 걸렸거나 배포용으로 보호된 문서라 내용을 읽을 수 없습니다. "
                    "한글에서 암호·배포용 설정을 해제하고 다시 저장해 올려 주세요.",
                )

    def has(self, name: str) -> bool:
        return name in self.infos

    def read_bytes(self, name: str, limit: int = MAX_XML_BYTES) -> bytes:
        info = self.infos.get(name)
        if info is None:
            raise HwpxError("missing_part", f"문서 안에 {name}이(가) 없습니다.")
        if info.flag_bits & 1:
            raise HwpxError("encrypted", f"{name}에 암호가 걸려 있어 읽을 수 없습니다.")
        if info.file_size > limit:
            raise HwpxError("too_large", f"{name}의 압축 해제 크기가 안전 한도를 넘습니다.")
        try:
            with self.zf.open(info) as fh:
                data = fh.read(limit + 1)
        except NotImplementedError:
            raise HwpxError("unsupported_compression", f"{name}의 압축 방식을 지원하지 않습니다.")
        except _ZIP_ERRORS:
            raise HwpxError("broken_zip", f"ZIP 안의 {name}이(가) 손상되어 읽을 수 없습니다.")
        if len(data) > limit:
            raise HwpxError("too_large", f"{name}의 압축 해제 크기가 한도를 넘어 읽기를 중단했습니다(압축 폭탄 의심).")
        return data

    def _xml_bytes(self, name: str, limit: int = MAX_XML_BYTES) -> bytes:
        data = self.read_bytes(name, limit)
        # content.hpf 등 여러 번 읽는 파트도 크기와 태그 수는 한 번만 더한다.
        if name in self._counted_xml:
            return data
        self._xml_total += len(data)
        if self._xml_total > MAX_TOTAL_XML_BYTES:
            raise HwpxError("too_large", "문서 XML 전체 크기가 한도를 넘어 읽기를 중단했습니다.")
        self._tag_total += data.count(b"<")
        if self._tag_total > MAX_TOTAL_XML_TAGS:
            raise HwpxError("too_complex", "문서 전체 XML 태그 수가 안전 한도를 넘었습니다.")
        self._counted_xml.add(name)
        return data

    def read_xml(self, name: str):
        return _parse_xml(self._xml_bytes(name), name)

    def section_names(self) -> List[str]:
        """본문 섹션 파일을 문서 순서대로 돌려준다(content.hpf의 spine 기준)."""
        ordered = {}
        listed = set()
        self.unresolved_spine = {}
        if self.has("Contents/content.hpf"):
            try:
                root = self.read_xml("Contents/content.hpf")
            except HwpxError as exc:
                if exc.code != "broken_xml":
                    raise
            else:
                hrefs = {}
                for manifest in children(root, "manifest"):
                    for item in children(manifest, "item"):
                        href = posixpath.normpath(item.get("href", ""))
                        relative = posixpath.normpath(posixpath.join("Contents", href))
                        if re.fullmatch(r"(?:section\d+|header)\.xml", href) or (
                                not self.has(href) and self.has(relative)):
                            href = relative
                        if item.get("id"):
                            hrefs[item.get("id")] = href
                        if re.fullmatch(r"Contents/section\d+\.xml", href):
                            listed.add(href)
                for ref in (r for spine in children(root, "spine") for r in children(spine, "itemref")):
                    key = ref.get("idref", "")
                    href = hrefs.get(key)
                    if not href or not self.has(href):
                        self.unresolved_spine[key] = href
                    if not href and re.fullmatch(r"section\d+", key):
                        href = f"Contents/{key}.xml"
                        listed.add(href)
                    if href in listed and self.has(href):
                        ordered[href] = None
        self.missing_sections = sorted(listed.difference(self.infos))
        found = sorted((n for n in self.infos if re.fullmatch(r"Contents/section\d+\.xml", n)),
                       key=lambda n: to_int(re.search(r"\d+", n).group()))
        # 목록(spine)에 빠진 섹션 파일도 버리지 않고 뒤에 붙인다
        self.unlisted_sections = [n for n in found if n not in ordered] if ordered else []
        return list(ordered) + self.unlisted_sections if ordered else found


# ---------------------------------------------------------------------------
# 문서 모델
# ---------------------------------------------------------------------------

class Table:
    def __init__(self, number: int, section: int, location: str):
        self.number = number
        self.section = section
        self.location = location        # 'body' 또는 '표 3 (2,1)' 같은 상위 위치
        self.parent: Optional[int] = None
        self.rows = 0
        self.cols = 0
        self.caption = ""
        self.cells: List[dict] = []     # {row,col,rowspan,colspan,text,name,header}

    def fill_chars(self) -> int:
        return sum(len(c["text"]) * (c["rowspan"] * c["colspan"] - 1) for c in self.cells)

    def dimensions(self) -> Tuple[int, int]:
        # 행·열 속성이 없어도 실제 칸과 병합 범위로 크기를 복원한다.
        rows = max([self.rows] + [c["row"] + c["rowspan"] for c in self.cells])
        cols = max([self.cols] + [c["col"] + c["colspan"] for c in self.cells])
        return rows, cols

    def grid(self, fill_merged: bool = False) -> List[List[str]]:
        """행×열 격자. 병합으로 가려진 칸은 ''(fill_merged면 원래 값 반복)."""
        rows, cols = self.dimensions()
        if not rows or not cols:
            return []
        if fill_merged and self.fill_chars() > MAX_FILL_CHARS:
            raise HwpxError("too_large", "병합 칸의 반복 글자 수가 한도를 넘습니다. --fill-merged를 빼 주세요.")
        grid = [["" for _ in range(cols)] for _ in range(rows)]
        for c in self.cells:
            for r in range(c["row"], c["row"] + c["rowspan"]):
                for k in range(c["col"], c["col"] + c["colspan"]):
                    if (r, k) == (c["row"], c["col"]) or fill_merged:
                        grid[r][k] = c["text"]
        return grid

    def merge_map(self) -> List[List[str]]:
        """각 칸의 상태: 'cell'(실제 칸), 'left'(왼쪽 칸과 병합), 'up'(위 칸과 병합), 'none'(빈 자리)."""
        rows, cols = self.dimensions()
        if not rows or not cols:
            return []
        m = [["none" for _ in range(cols)] for _ in range(rows)]
        for c in self.cells:
            for r in range(c["row"], c["row"] + c["rowspan"]):
                for k in range(c["col"], c["col"] + c["colspan"]):
                    if (r, k) == (c["row"], c["col"]):
                        m[r][k] = "cell"
                    elif r == c["row"]:
                        m[r][k] = "left"
                    else:
                        m[r][k] = "up"
        return m

    @property
    def merged_cells(self) -> List[dict]:
        return [c for c in self.cells if c["rowspan"] > 1 or c["colspan"] > 1]

    def to_dict(self, fill_merged: bool = False) -> dict:
        grid = self.grid(fill_merged=fill_merged)
        rows, cols = self.dimensions()
        return {
            "number": self.number,
            "section": self.section + 1,
            "location": self.location,
            "parent_table": self.parent,
            "rows": rows,
            "cols": cols,
            "caption": self.caption,
            "merged_cells": [
                {"row": c["row"], "col": c["col"], "rowspan": c["rowspan"], "colspan": c["colspan"], "text": c["text"]}
                for c in self.merged_cells
            ],
            "grid": grid,
            "cells": self.cells,
        }


class Paragraph:
    __slots__ = ("section", "where", "text", "para_pr", "style", "runs", "objects")

    def __init__(self, section: int, where: str, para_pr: str, style: str):
        self.section = section
        self.where = where            # 'body', '표 2 (1,3)', '글상자 1', '머리말', '각주 3' …
        self.text = ""
        self.para_pr = para_pr
        self.style = style
        self.runs: List[Tuple[str, int]] = []   # (charPrIDRef, 글자 수)
        self.objects: List[Tuple[str, int]] = []  # 본문 문단에 딸린 ('table'|'textbox'|'note', 번호)


class Document:
    def __init__(self, path: str):
        self.path = path
        self.mimetype = ""
        self.version = {}
        self.meta: Dict[str, str] = {}
        self.preview_text = ""
        self.sections: List[dict] = []          # {index, name, page, body: [Paragraph]}
        self.declared_sections: Optional[int] = None
        self.unresolved_spine: Dict[str, Optional[str]] = {}  # idref → 누락 경로(목록에 없으면 None)
        self.paragraphs: List[Paragraph] = []   # 모든 위치의 문단(본문·표·글상자·머리말…)
        self.tables: List[Table] = []
        self.textboxes: List[dict] = []         # {number, section, text}
        self.images: List[dict] = []            # 본문에 배치된 그림 {ref, section, where}
        self.bin_items: List[dict] = []         # 패키지 안 그림 파일 {id, href, media_type, bytes}
        self.notes: List[dict] = []             # 각주·미주 {kind, number, section, text}
        self.headers: List[dict] = []           # 머리말·꼬리말 {kind, section, apply, text}
        self.fields: List[dict] = []            # 누름틀·하이퍼링크 등 {type, name, section, where}
        self.equations: List[dict] = []
        self.fonts: Dict[str, Dict[str, str]] = {}   # lang -> {id: face}
        self.char_props: Dict[str, dict] = {}
        self.para_props: Dict[str, dict] = {}
        self.styles: Dict[str, dict] = {}
        self.warnings: List[str] = []

    # 편의 함수 ---------------------------------------------------------
    def body_paragraphs(self) -> List[Paragraph]:
        return [p for s in self.sections for p in s["body"]]

    def text_paragraphs(self):
        # 그림·도형 캡션은 상위 문단 글에도 포함된다. 표 캡션은 별도 문단으로만 존재한다.
        return (p for p in self.paragraphs if p.where not in ("그림 캡션", "도형 캡션"))

    def char_style(self, char_pr_id: str) -> dict:
        cp = self.char_props.get(char_pr_id, {})
        face = self.fonts.get("HANGUL", {}).get(cp.get("font_hangul", ""), "")
        return {
            "font": face or "(알 수 없음)",
            "size_pt": cp.get("size_pt"),
            "bold": cp.get("bold", False),
            "italic": cp.get("italic", False),
            "underline": cp.get("underline", False),
            "color": cp.get("color", ""),
        }


# ---------------------------------------------------------------------------
# 본문 해석
# ---------------------------------------------------------------------------

_INLINE_TEXT = {"tab": "\t", "lineBreak": "\n", "fwSpace": " ", "nbSpace": " ", "hyphen": "-"}
_SHAPES_WITH_TEXT = {"rect", "ellipse", "polygon", "arc", "curve", "connectLine", "line", "container", "textart"}


class _Parser:
    def __init__(self, doc: Document):
        self.doc = doc
        self.section = 0
        self.note_counts = Counter()
        self.grid_cells = 0

    # 문단 --------------------------------------------------------------
    def paragraphs(self, parent, where: str, out: Optional[List[Paragraph]] = None) -> List[Paragraph]:
        """parent(sec·subList) 바로 아래 문단들을 해석해 돌려준다."""
        result = []
        for p in parent:
            if local(p.tag) != "p":
                continue
            para = self.paragraph(p, where)
            result.append(para)
            if out is not None:
                out.append(para)
        return result

    def paragraph(self, p, where: str) -> Paragraph:
        para = Paragraph(self.section, where, p.get("paraPrIDRef", ""), p.get("styleIDRef", ""))
        self.doc.paragraphs.append(para)  # 문서 순서 유지: 안쪽(표·글상자) 문단보다 먼저 등록
        parts: List[str] = []
        for child in p:
            name = local(child.tag)
            if name == "run":
                cp = child.get("charPrIDRef", "")
                first = len(parts)
                for el in child:
                    self.inline(el, parts, para)
                added = "".join(parts[first:])
                if added:
                    para.runs.append((cp, len(added)))
                    script = self.doc.char_props.get(cp, {}).get("script")
                    if script and added.strip():
                        # 위·아래첨자를 뒷글자와 구분한다. 예: 위첨자 ’24 + 18개소 → ^(’24)18개소 ("2418개소"로 읽히지 않게)
                        del parts[first:]
                        parts.append(("^(" if script == "super" else "_(") + added + ")")
            elif name in ("linesegarray",):
                continue
            else:
                self.inline(child, parts, para)
        para.text = "".join(parts).strip("\n")
        return para

    def inline(self, el, parts: List[str], para: Paragraph):
        name = local(el.tag)
        if name == "t":
            self.text_node(el, parts)
        elif name == "tbl":
            t = self.table(el, para.where)
            parts.append(f"[표 {t.number}]")
            para.objects.append(("table", t.number))
        elif name == "pic":
            img = first_desc(el, "img")
            ref = img.get("binaryItemIDRef", "") if img is not None else ""
            self.doc.images.append({"ref": ref, "section": self.section, "where": para.where})
            parts.append(f"[그림 {ref}]" if ref else "[그림]")
            caption = self.caption(el, "그림 캡션")
            if caption:
                parts.append(" " + caption)
        elif name == "equation":
            script = first_desc(el, "script")
            text = "".join(script.itertext()).strip() if script is not None else ""
            self.doc.equations.append({"section": self.section, "where": para.where, "script": text})
            parts.append(f"[수식: {text}]")
        elif name == "ctrl":
            for c in el:
                self.control(c, parts, para)
        elif name in _SHAPES_WITH_TEXT:
            self.shape(el, parts, para)
        elif name in ("linesegarray", "secPr"):
            return
        else:
            for c in el:
                self.inline(c, parts, para)

    def text_node(self, t, parts: List[str]):
        if t.text:
            parts.append(t.text)
        for c in t:
            parts.append(_INLINE_TEXT.get(local(c.tag), ""))
            if c.tail:
                parts.append(c.tail)

    def control(self, c, parts: List[str], para: Paragraph):
        name = local(c.tag)
        if name in ("header", "footer"):
            sub = first_child(c, "subList")
            texts = [p.text for p in self.paragraphs(sub, "머리말" if name == "header" else "꼬리말")] if sub is not None else []
            self.doc.headers.append({
                "kind": "머리말" if name == "header" else "꼬리말",
                "section": self.section,
                "apply": c.get("applyPageType", ""),
                "text": "\n".join(t for t in texts if t.strip()),
            })
        elif name in ("footNote", "endNote"):
            kind = "각주" if name == "footNote" else "미주"
            self.note_counts[kind] += 1
            number = self.note_counts[kind]
            sub = first_child(c, "subList")
            texts = [p.text for p in self.paragraphs(sub, f"{kind} {number}")] if sub is not None else []
            self.doc.notes.append({"kind": kind, "number": number, "section": self.section,
                                   "text": "\n".join(t for t in texts if t.strip())})
            parts.append(f"[{kind} {number}]")
            para.objects.append(("note", len(self.doc.notes)))
        elif name == "fieldBegin":
            self.doc.fields.append({
                "type": c.get("type", ""),
                "name": c.get("name", ""),
                "section": self.section,
                "where": para.where,
            })

    def shape(self, el, parts: List[str], para: Paragraph):
        """도형(글상자 포함). drawText가 있으면 글상자로 기록하고, 묶음 도형은 안쪽을 계속 찾는다."""
        for c in el:
            cname = local(c.tag)
            if cname == "drawText":
                number = len(self.doc.textboxes) + 1
                entry = {"number": number, "section": self.section, "where": para.where, "text": ""}
                self.doc.textboxes.append(entry)
                sub = first_child(c, "subList")
                paras = self.paragraphs(sub, f"글상자 {number}") if sub is not None else []
                entry["text"] = "\n".join(p.text for p in paras if p.text.strip())
                parts.append(f"[글상자 {number}]")
                para.objects.append(("textbox", number))
            elif cname in _SHAPES_WITH_TEXT or cname in ("pic", "tbl", "equation"):
                self.inline(c, parts, para)
        caption = self.caption(el, "도형 캡션")
        if caption:
            parts.append(" " + caption)

    def caption(self, el, where: str) -> str:
        cap = first_child(el, "caption")
        sub = first_child(cap, "subList") if cap is not None else None
        if sub is None:
            return ""
        return " ".join(p.text for p in self.paragraphs(sub, where) if p.text.strip())

    # 표 ----------------------------------------------------------------
    def table(self, tbl, where: str) -> Table:
        number = len(self.doc.tables) + 1
        t = Table(number, self.section, where)
        m = re.match(r"표 (\d+)", where)
        if m:
            t.parent = int(m.group(1))
        self.doc.tables.append(t)  # 중첩 표보다 먼저 번호를 받도록 바로 등록
        t.rows = min(max(0, to_int(tbl.get("rowCnt"))), MAX_TABLE_ROWS)
        t.cols = min(max(0, to_int(tbl.get("colCnt"))), MAX_TABLE_COLS)

        t.caption = self.caption(tbl, f"표 {number} 캡션")

        row_index = -1
        for tr in children(tbl, "tr"):
            row_index += 1
            col_guess = 0
            for tc in children(tr, "tc"):
                if (not t.rows and "rowCnt" in tbl.attrib) or (not t.cols and "colCnt" in tbl.attrib):
                    raise HwpxError("broken_xml", f"표 {number}에 칸이 있지만 행 또는 열 수가 잘못되었습니다.")
                addr = first_child(tc, "cellAddr")
                span = first_child(tc, "cellSpan")
                row = to_int(addr.get("rowAddr"), row_index) if addr is not None else row_index
                col = to_int(addr.get("colAddr"), col_guess) if addr is not None else col_guess
                rowspan = max(1, to_int(span.get("rowSpan"), 1)) if span is not None else 1
                colspan = max(1, to_int(span.get("colSpan"), 1)) if span is not None else 1
                # 손상·악성 파일의 터무니없는 주소·병합 값으로 격자가 폭증하지 않게 범위를 제한한다
                row = min(max(0, row), MAX_TABLE_ROWS - 1)
                col = min(max(0, col), MAX_TABLE_COLS - 1)
                rowspan = min(rowspan, max(t.rows - row, 1) if t.rows else rowspan, MAX_TABLE_ROWS - row)
                colspan = min(colspan, max(t.cols - col, 1) if t.cols else colspan, MAX_TABLE_COLS - col)
                col_guess = col + colspan
                sub = first_child(tc, "subList")
                cell_where = f"표 {number} ({row + 1},{col + 1})"
                paras = self.paragraphs(sub, cell_where) if sub is not None else []
                text = "\n".join(p.text for p in paras).strip("\n")
                t.cells.append({
                    "row": row, "col": col, "rowspan": rowspan, "colspan": colspan,
                    "text": text, "name": tc.get("name", ""), "header": tc.get("header") == "1",
                })
        # 희소 격자와 서로 겹치는 병합도 실제 할당·순회 전에 합산한다.
        rows, cols = t.dimensions()
        spans = sum(c["rowspan"] * c["colspan"] for c in t.cells)
        self.grid_cells += max(1, rows) + max(rows * cols, spans)
        if self.grid_cells > MAX_GRID_CELLS:
            raise HwpxError("too_complex", "표 격자 또는 병합 칸 수가 안전 한도를 넘었습니다.")
        return t

    # 섹션 ----------------------------------------------------------------
    def section_root(self, root, index: int, name: str) -> dict:
        self.section = index
        sec = {"index": index, "name": name, "page": None, "body": []}
        sec_pr = first_desc(root, "secPr")
        if sec_pr is not None:
            sec["page"] = _page_setup(sec_pr)
        self.paragraphs(root, "body", out=sec["body"])
        return sec


def _page_setup(sec_pr) -> Optional[dict]:
    page = first_child(sec_pr, "pagePr")
    if page is None:
        return None
    w, h = to_int(page.get("width")), to_int(page.get("height"))
    margin = first_child(page, "margin")
    landscape = page.get("landscape", "")
    w_mm, h_mm = hwpunit_to_mm(w), hwpunit_to_mm(h)
    paper = "사용자 지정"
    for label, (pw, ph) in {"A4": (210, 297), "B5": (182, 257), "A3": (297, 420), "레터": (215.9, 279.4)}.items():
        if abs(min(w_mm, h_mm) - pw) < 2 and abs(max(w_mm, h_mm) - ph) < 2:
            paper = label
    result = {
        "paper": paper,
        "orientation": "가로" if landscape == "NARROWLY" else "세로",
        "width_mm": w_mm,
        "height_mm": h_mm,
    }
    if margin is not None:
        result["margin_mm"] = {k: hwpunit_to_mm(margin.get(k)) for k in
                               ("top", "bottom", "left", "right", "header", "footer", "gutter")}
    return result


# ---------------------------------------------------------------------------
# header.xml (글꼴·글자모양·문단모양·스타일)
# ---------------------------------------------------------------------------

def _parse_header(doc: Document, root):
    if root.get("secCnt") is not None:
        doc.declared_sections = to_int(root.get("secCnt"), -1)
    for face in root.iter():
        if local(face.tag) == "fontface":
            lang = face.get("lang", "")
            doc.fonts[lang] = {f.get("id", ""): f.get("face", "") for f in face if local(f.tag) == "font"}
    for el in root.iter():
        name = local(el.tag)
        if name == "charPr":
            font_ref = first_child(el, "fontRef")
            underline = first_child(el, "underline")
            doc.char_props[el.get("id", "")] = {
                "size_pt": round(to_int(el.get("height"), 0) / 100, 1),
                "color": el.get("textColor", ""),
                "font_hangul": font_ref.get("hangul", "") if font_ref is not None else "",
                "bold": first_child(el, "bold") is not None,
                "italic": first_child(el, "italic") is not None,
                "underline": underline is not None and underline.get("type", "NONE") != "NONE",
                "script": ("super" if first_child(el, "supscript") is not None
                           else "sub" if first_child(el, "subscript") is not None else ""),
            }
        elif name == "paraPr":
            align = first_child(el, "align")
            spacing = first_desc(el, "lineSpacing")
            doc.para_props[el.get("id", "")] = {
                "align": align.get("horizontal", "") if align is not None else "",
                "line_spacing": (f"{spacing.get('value')}%" if spacing is not None and spacing.get("type") == "PERCENT"
                                 else (spacing.get("value", "") if spacing is not None else "")),
            }
        elif name == "style":
            doc.styles[el.get("id", "")] = {"name": el.get("name", ""), "type": el.get("type", "")}


def _parse_content_hpf(doc: Document, root):
    for el in root.iter():
        name = local(el.tag)
        if name == "title" and (el.text or "").strip():
            doc.meta["title"] = el.text.strip()
        elif name == "meta" and el.get("name") and (el.text or "").strip():
            doc.meta[el.get("name")] = el.text.strip()
        elif name == "item":
            href = el.get("href", "")
            if href.startswith("BinData/"):
                doc.bin_items.append({"id": el.get("id", ""), "href": href, "media_type": el.get("media-type", "")})


# ---------------------------------------------------------------------------
# 진입점
# ---------------------------------------------------------------------------

def load(path: str) -> Document:
    pkg = Package(path)
    doc = Document(path)
    doc.mimetype = pkg.mimetype

    if pkg.has("version.xml"):
        try:
            v = pkg.read_xml("version.xml")
            doc.version = {k: v.get(k) for k in ("major", "minor", "micro", "buildNumber", "application", "appVersion")
                           if v.get(k)}
        except HwpxError as exc:
            if exc.code != "broken_xml":
                raise
            doc.warnings.append(exc.message)

    if pkg.has("Contents/content.hpf"):
        try:
            _parse_content_hpf(doc, pkg.read_xml("Contents/content.hpf"))
        except HwpxError as exc:
            if exc.code != "broken_xml":
                raise
            doc.warnings.append(exc.message)
    for item in doc.bin_items:
        info = pkg.infos.get(item["href"])
        item["bytes"] = info.file_size if info is not None else None

    if pkg.has("Contents/header.xml"):
        try:
            _parse_header(doc, pkg.read_xml("Contents/header.xml"))
        except HwpxError as exc:
            if exc.code != "broken_xml":
                raise
            doc.warnings.append(f"서식 정보(header.xml)를 읽지 못했습니다: {exc.message}")

    if pkg.has("Preview/PrvText.txt"):
        raw = pkg.read_bytes("Preview/PrvText.txt", limit=1024 * 1024)
        doc.preview_text = raw.decode("utf-8", "replace").replace("\r\n", "\n").strip()

    parser = _Parser(doc)
    names = pkg.section_names()
    for name in pkg.missing_sections:
        doc.warnings.append(f"목록에 있는 {name}이(가) 없어 본문 일부를 읽지 못했습니다.")
    if not names and pkg.missing_sections:
        raise HwpxError("missing_part", doc.warnings[-1])
    if not names:
        raise HwpxError("no_sections", "문서 본문(Contents/section*.xml)을 찾을 수 없습니다.")
    doc.unresolved_spine = pkg.unresolved_spine
    for key, href in doc.unresolved_spine.items():
        reason = f"{href} 파일이 없습니다" if href else "manifest에 대응하는 항목이 없습니다"
        doc.warnings.append(f'content.hpf의 spine 참조(idref="{key}")를 확인할 수 없습니다. {reason}.')
    for name in getattr(pkg, "unlisted_sections", []):
        doc.warnings.append(f"{name}이(가) 문서 목록(content.hpf)에 없어 맨 뒤에 붙여 읽었습니다.")
    for name in names:
        root = pkg.read_xml(name)
        if local(root.tag) != "sec":
            doc.warnings.append(f"{name}의 최상위 요소가 섹션(sec)이 아니어서 건너뛰었습니다.")
            continue
        doc.sections.append(parser.section_root(root, len(doc.sections), name))
    if not doc.sections:
        raise HwpxError("broken_xml", doc.warnings[-1])
    if doc.declared_sections is not None and doc.declared_sections != len(doc.sections):
        doc.warnings.append(f"header.xml의 섹션 수(secCnt={doc.declared_sections})와 실제로 읽은 "
                            f"섹션 수({len(doc.sections)})가 다릅니다. 본문 누락 여부를 확인해 주세요.")
    return doc


# ---------------------------------------------------------------------------
# 집계 도우미(여러 명령이 공유)
# ---------------------------------------------------------------------------

def char_usage(doc: Document) -> Counter:
    """글자모양(charPr) ID별 글자 수."""
    c: Counter = Counter()
    for p in doc.paragraphs:
        for cp, n in p.runs:
            c[cp] += n
    return c


def text_char_count(doc: Document) -> int:
    marker = re.compile(r"\[(표|그림|글상자|각주|미주) [^\[\]]*\]|\[그림\]|\[수식: [^\[\]]*\]")
    return sum(len(re.sub(r"\s", "", unscript(marker.sub("", p.text)))) for p in doc.text_paragraphs())
