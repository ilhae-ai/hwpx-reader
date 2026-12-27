"""HWPX → HTML 미리보기 (표준 라이브러리만 사용).

문서를 다시 읽어 용지·여백, 문단(정렬·들여쓰기·줄 간격), 글자모양(크기·굵게·색),
표(병합·테두리·배경), 그림(문서 안 이미지), 글상자, 머리말·꼬리말, 각주를 HTML 한 파일로 그린다.
미리보기는 근사치다. 쪽 나눔은 문서에 명시된 쪽 나눔만 반영하고, 개체의 떠 있는 위치는 본문 흐름에 놓는다.

보안: 문서 안 글자는 모두 HTML 이스케이프하고, 색상·글꼴 이름·크기는 형식을 검사한 뒤에만 CSS에 넣는다.
결과 HTML에는 스크립트가 없다.
"""

from __future__ import annotations

import base64
import html
import os
import re
from typing import Dict, List, Optional

from hwpx_core import (
    Document, HwpxError, Package, children, first_child, first_desc, load, local, meaningful_title, to_int,
)

MAX_IMAGE_BYTES = 8 * 1024 * 1024          # 그림 하나
MAX_TOTAL_IMAGE_BYTES = 25 * 1024 * 1024   # 미리보기에 넣는 그림 합계
MAX_REPEAT_BYTES = 4 * 1024 * 1024         # 머리말·꼬리말 추가 복제분
MAX_HTML_BYTES = 40 * 1024 * 1024          # 완성 HTML(UTF-8)
_IMAGE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif",
                "bmp": "image/bmp", "webp": "image/webp"}
_SHAPES = {"rect", "ellipse", "polygon", "arc", "curve", "connectLine", "line", "container", "textart"}
_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
_ALIGN = {"LEFT": "left", "RIGHT": "right", "CENTER": "center", "JUSTIFY": "justify",
          "DISTRIBUTE": "justify", "DISTRIBUTE_SPACE": "justify"}
_BORDER = {"SOLID": "solid", "DASH": "dashed", "DOT": "dotted", "DASH_DOT": "dashed",
           "DASH_DOT_DOT": "dashed", "LONG_DASH": "dashed", "CIRCLE": "dotted",
           "DOUBLE_SLIM": "double", "SLIM_THICK": "double", "THICK_SLIM": "double",
           "SLIM_THICK_SLIM": "double", "WAVE": "solid", "DOUBLE_WAVE": "double"}


def pt(hwpunit) -> str:
    """HWPUNIT(1/7200 inch) → pt 문자열. 7200/72 = 100이므로 100으로 나눈다."""
    return f"{to_int(hwpunit) / 100:.2f}pt"


def _check_size(size):
    if size > MAX_HTML_BYTES:
        raise HwpxError("too_large", "미리보기 HTML 크기가 안전 한도를 넘습니다. --no-images로 다시 시도해 주세요.")


def esc(text: str) -> str:
    return html.escape(text, quote=True)


def safe_color(value: str) -> Optional[str]:
    return value if value and _COLOR.match(value) else None


def safe_font(face: str) -> str:
    face = re.sub(r"[^\w\s가-힣·\-]", "", face or "").strip()[:40]
    generic = "serif" if any(k in face for k in ("명조", "바탕", "Batang", "Myeongjo", "궁서")) else "sans-serif"
    # style="..." 속성 안에 들어가므로 작은따옴표만 쓴다.
    fallback = ("'Noto Serif KR','AppleMyungjo','Batang',serif" if generic == "serif"
                else "'Malgun Gothic','Apple SD Gothic Neo','Noto Sans KR',sans-serif")
    return f"'{face}',{fallback}" if face else fallback


def _border_css(el) -> str:
    if el is None:
        return "none"
    kind = el.get("type", "NONE")
    if kind == "NONE":
        return "none"
    style = _BORDER.get(kind, "solid")
    m = re.fullmatch(r"([0-9]{1,3}(?:\.[0-9]{1,8})?)\s*mm", el.get("width", "0.1 mm").strip())
    if not m:
        raise HwpxError("invalid_number", "표 테두리 너비가 올바른 mm 단위 숫자가 아닙니다.")
    px = float(m.group(1)) * 96 / 25.4
    px = max(3 if style == "double" else 1, round(px))
    color = safe_color(el.get("color", "")) or "#000000"
    return f"{px}px {style} {color}"


class _Styles:
    """header.xml에서 미리보기에 필요한 서식만 읽는다."""

    def __init__(self, root):
        self.fonts: Dict[str, str] = {}
        self.char: Dict[str, str] = {}
        self.char_size: Dict[str, float] = {}
        self.para: Dict[str, dict] = {}
        self.border: Dict[str, dict] = {}
        if root is None:
            return
        for el in root.iter():
            if local(el.tag) == "fontface" and el.get("lang") == "HANGUL":
                self.fonts = {f.get("id", ""): f.get("face", "") for f in el if local(f.tag) == "font"}
        for el in root.iter():
            name = local(el.tag)
            if name == "charPr":
                self._char(el)
            elif name == "paraPr":
                self._para(el)
            elif name == "borderFill":
                self._border(el)

    def _char(self, el):
        size = to_int(el.get("height"), 1000) / 100
        css = [f"font-size:{size:.1f}pt"]
        ref = first_child(el, "fontRef")
        if ref is not None:
            css.append(f"font-family:{safe_font(self.fonts.get(ref.get('hangul', ''), ''))}")
        color = safe_color(el.get("textColor", ""))
        if color and color.upper() != "#000000":
            css.append(f"color:{color}")
        shade = safe_color(el.get("shadeColor", ""))
        if shade and shade.upper() != "#FFFFFF":
            css.append(f"background:{shade}")
        if first_child(el, "bold") is not None:
            css.append("font-weight:bold")
        if first_child(el, "italic") is not None:
            css.append("font-style:italic")
        deco = []
        u = first_child(el, "underline")
        if u is not None and u.get("type", "NONE") != "NONE":
            deco.append("underline")
        s = first_child(el, "strikeout")
        # 한글은 취소선이 없어도 shape="3D"를 기본값으로 저장하므로 실제 선 모양일 때만 취소선으로 본다.
        if s is not None and s.get("shape", "NONE") in _BORDER:
            deco.append("line-through")
        if deco:
            css.append("text-decoration:" + " ".join(deco))
        if first_child(el, "supscript") is not None:
            css.append("vertical-align:super;font-size:" + f"{size * 0.7:.1f}pt")
        elif first_child(el, "subscript") is not None:
            css.append("vertical-align:sub;font-size:" + f"{size * 0.7:.1f}pt")
        sp = first_child(el, "spacing")
        gap = to_int(sp.get("hangul")) if sp is not None else 0
        if gap:
            # 자간(글자 크기 대비 %). 브라우저 대체 글꼴은 한컴 글꼴보다 넓어 좁힌 자간을 그대로 쓰면 겹치므로 절반만 반영한다.
            em = gap / 100 if gap > 0 else max(gap / 200, -0.06)
            css.append(f"letter-spacing:{em:.3f}em")
        self.char[el.get("id", "")] = ";".join(css)
        self.char_size[el.get("id", "")] = size

    def _para(self, el):
        align = first_child(el, "align")
        margin = first_desc(el, "margin")          # hp:switch의 첫 case(=한글 2016 이후 값)
        spacing = first_desc(el, "lineSpacing")
        m = {}
        if margin is not None:
            for c in margin:
                m[local(c.tag)] = to_int(c.get("value"))
        css = []
        a = _ALIGN.get(align.get("horizontal", "") if align is not None else "", "")
        if a:
            css.append(f"text-align:{a}")
        left, intent = m.get("left", 0), m.get("intent", 0)
        if intent < 0:   # 내어쓰기: 첫 줄은 left, 나머지는 left+|intent|
            css.append(f"padding-left:{pt(left - intent)};text-indent:{pt(intent)}")
        else:
            if left:
                css.append(f"padding-left:{pt(left)}")
            if intent:
                css.append(f"text-indent:{pt(intent)}")
        if m.get("right"):
            css.append(f"padding-right:{pt(m['right'])}")
        if m.get("prev"):
            css.append(f"margin-top:{pt(m['prev'])}")
        if m.get("next"):
            css.append(f"margin-bottom:{pt(m['next'])}")
        if spacing is not None:
            kind, value = spacing.get("type", "PERCENT"), to_int(spacing.get("value"), 160)
            if kind == "PERCENT" and 0 < value <= 500:
                # 한글은 글자 높이 기준이라 100% 미만도 겹치지 않는다. 브라우저는 글꼴 여백이 커서 겹치므로 하한을 둔다.
                css.append(f"line-height:{max(value, 105) / 100:.2f}")
            elif kind in ("FIXED", "AT_LEAST") and 0 < value <= 20000:
                css.append(f"line-height:{pt(value)}")
            elif kind == "BETWEEN_LINES" and 0 <= value <= 20000:
                css.append(f"line-height:calc(1.05em + {pt(value)})")
        self.para[el.get("id", "")] = {"css": ";".join(css), "align": a}

    def _border(self, el):
        sides = {}
        for side in ("left", "right", "top", "bottom"):
            sides[side] = _border_css(first_child(el, f"{side}Border"))
        brush = first_desc(el, "winBrush")
        fill = safe_color(brush.get("faceColor", "")) if brush is not None else None
        self.border[el.get("id", "")] = {"sides": sides, "fill": fill}

    def cell_css(self, border_id: str) -> str:
        b = self.border.get(border_id)
        if not b:
            return "border:1px solid #000"
        css = [f"border-{k}:{v}" for k, v in b["sides"].items()]
        if b["fill"] and b["fill"].upper() != "#FFFFFF":
            css.append(f"background:{b['fill']}")
        return ";".join(css)


def _column_anchored(tbl) -> bool:
    """글자처럼 취급하지 않고 단·쪽·종이 기준으로 놓이는 표인지(문단 기준(PARA)이 아닌 것)."""
    pos = first_child(tbl, "pos")
    return pos is not None and pos.get("treatAsChar") != "1" and pos.get("horzRelTo", "COLUMN") != "PARA"


class _Renderer:
    def __init__(self, doc: Document, pkg: Package, styles: _Styles, images: bool):
        self.doc = doc
        self.pkg = pkg
        self.st = styles
        self.images = images
        self.image_bytes = 0
        self.bin = {b["id"]: b for b in doc.bin_items}
        self.stats = {"pages": 0, "tables": 0, "images": 0, "images_skipped": 0, "textboxes": 0}
        self.stats["warnings"] = list(doc.warnings)
        self.html_bytes = 0
        self.text_bytes = 0
        self.repeat_bytes = 0
        self.note_counts = {"각주": 0, "미주": 0}
        self.notes: List[str] = []
        self.hf = {"header": {}, "footer": {}}

    def escape(self, text):
        # 긴 문단 하나가 여러 글자 조각으로 나뉘어 있어도 합치기 전에 검사한다.
        _check_size(self.text_bytes + len(text))
        self.text_bytes += (len(text.encode("utf-8")) + 4 * text.count("&") + 3 * (text.count("<") + text.count(">"))
                            + 5 * (text.count('"') + text.count("'")))
        _check_size(self.text_bytes)
        return esc(text)

    def account(self, fragment):
        self.html_bytes += len(fragment.encode("utf-8"))
        _check_size(self.html_bytes)
        return fragment

    # 문단 --------------------------------------------------------------
    def paragraphs(self, parent) -> str:
        return "".join(self.paragraph(p) for p in parent if local(p.tag) == "p")

    def paragraph(self, p) -> str:
        para = self.st.para.get(p.get("paraPrIDRef", ""), {"css": ""})
        out: List[str] = []
        floats: List[str] = []   # 문단이 아닌 단(본문 폭) 기준으로 놓이는 표: 문단 들여쓰기를 받지 않게 문단 밖에 그린다
        size = None
        for child in p:
            name = local(child.tag)
            if name == "run":
                cp = child.get("charPrIDRef", "")
                size = size or self.st.char_size.get(cp)
                parts = []
                for el in child:
                    if local(el.tag) == "tbl" and _column_anchored(el):
                        floats.append(self.table(el))
                    else:
                        parts.append(self.inline(el))
                inner = "".join(parts)
                if inner:
                    out.append(f'<span style="{self.st.char.get(cp, "")}">{inner}</span>')
            elif name not in ("linesegarray",):
                out.append(self.inline(child))
        body = "".join(out)
        if floats and not re.sub(r"<[^>]+>|&nbsp;", "", body).strip() and "<img" not in body and 'class="pic' not in body:
            return "".join(floats)
        if not body.strip():
            body = "&nbsp;"
        style = para["css"]
        if size:
            style = f"font-size:{size:.1f}pt;{style}"
        return "".join(floats) + f'<div class="p" style="{style}">{body}</div>'

    def inline(self, el) -> str:
        name = local(el.tag)
        if name == "t":
            return self.text(el)
        if name == "tbl":
            return self.table(el)
        if name == "pic":
            return self.picture(el) + self.caption(el)
        if name == "equation":
            script = first_desc(el, "script")
            text = "".join(script.itertext()).strip() if script is not None else ""
            return f'<span class="eq" title="수식">{self.escape(text)}</span>'
        if name == "ctrl":
            return "".join(self.control(c) for c in el)
        if name in _SHAPES:
            return self.shape(el)
        if name in ("linesegarray", "secPr"):
            return ""
        return "".join(self.inline(c) for c in el)

    def text(self, t) -> str:
        parts = [self.escape(t.text or "")]
        for c in t:
            tag = local(c.tag)
            if tag == "tab":
                parts.append('<span class="tab"></span>')
            elif tag == "lineBreak":
                parts.append("<br>")
            elif tag in ("fwSpace", "nbSpace"):
                parts.append("&nbsp;")
            elif tag == "hyphen":
                parts.append("-")
            parts.append(self.escape(c.tail or ""))
        return "".join(parts)

    def control(self, c) -> str:
        name = local(c.tag)
        if name in ("header", "footer"):
            variants = self.hf[name]
            page = c.get("applyPageType")
            if page not in ("ODD", "EVEN"):
                page = "BOTH"
            sub = first_child(c, "subList")
            if page not in variants and sub is not None:
                before = self.image_bytes
                content = self.paragraphs(sub)
                if content:
                    variants[page] = (content, self.image_bytes - before)
            return ""
        if name in ("footNote", "endNote"):
            kind = "각주" if name == "footNote" else "미주"
            self.note_counts[kind] += 1
            number = self.note_counts[kind]
            sub = first_child(c, "subList")
            content = self.paragraphs(sub) if sub is not None else ""
            self.notes.append(f'<div class="note"><b>{kind} {number})</b> {content}</div>')
            return f'<sup class="noteref">{number})</sup>'
        return ""

    def caption(self, el) -> str:
        cap = first_child(el, "caption")
        sub = first_child(cap, "subList") if cap is not None else None
        if sub is None:
            return ""
        tag = "caption" if local(el.tag) == "tbl" else "div"
        return f'<{tag} class="caption">{self.paragraphs(sub)}</{tag}>'

    def shape(self, el) -> str:
        out = []
        for c in el:
            cname = local(c.tag)
            if cname == "drawText":
                self.stats["textboxes"] += 1
                sub = first_child(c, "subList")
                inner = self.paragraphs(sub) if sub is not None else ""
                sz = first_child(el, "sz")
                width = f"width:{pt(sz.get('width'))};" if sz is not None and to_int(sz.get("width")) else ""
                out.append(f'<div class="textbox" style="{width}">{inner}</div>')
            elif cname in _SHAPES or cname in ("pic", "tbl", "equation"):
                out.append(self.inline(c))
        return "".join(out) + self.caption(el)

    # 그림 ----------------------------------------------------------------
    def picture(self, el) -> str:
        img = first_desc(el, "img")
        ref = img.get("binaryItemIDRef", "") if img is not None else ""
        sz = first_child(el, "curSz")
        if sz is None or not to_int(sz.get("width")):
            sz = first_child(el, "sz")
        w = to_int(sz.get("width")) if sz is not None else 0
        h = to_int(sz.get("height")) if sz is not None else 0
        size = (f"width:{pt(w)};height:{pt(h)};" if w and h else "")
        item = self.bin.get(ref)
        uri = self._image_uri(item) if (item and self.images) else None
        if uri:
            self.stats["images"] += 1
            return f'<img class="pic" style="{size}" src="{uri}" alt="그림 {self.escape(ref)}">'
        self.stats["images_skipped"] += 1
        label = self.escape(f"그림 {ref}" if ref else "그림")
        return f'<span class="pic missing" style="{size}">{label}</span>'

    def _image_uri(self, item: dict) -> Optional[str]:
        href = item.get("href", "")
        ext = href.rsplit(".", 1)[-1].lower() if "." in href else ""
        mime = _IMAGE_TYPES.get(ext)
        if not mime or not self.pkg.has(href):
            return None
        size = self.pkg.infos[href].file_size
        if size > MAX_IMAGE_BYTES or self.image_bytes + size > MAX_TOTAL_IMAGE_BYTES:
            return None
        data = self.pkg.read_bytes(href, limit=MAX_IMAGE_BYTES)
        self.image_bytes += len(data)
        return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"

    # 표 ------------------------------------------------------------------
    def table(self, tbl) -> str:  # noqa: C901
        self.stats["tables"] += 1
        number = self.stats["tables"]
        sz = first_child(tbl, "sz")
        pos = first_child(tbl, "pos")
        css = []
        if sz is not None and to_int(sz.get("width")):
            css.append(f"width:{pt(sz.get('width'))}")
        inline = pos is not None and pos.get("treatAsChar") == "1"
        if not inline:
            css.append("display:table")
            if pos is not None and pos.get("horzAlign") == "CENTER":
                css.append("margin-left:auto;margin-right:auto")
            elif pos is not None and pos.get("horzAlign") == "RIGHT":
                css.append("margin-left:auto")
            elif pos is not None and to_int(pos.get("horzOffset")) > 0:
                css.append(f"margin-left:{pt(pos.get('horzOffset'))}")
        caption = self.caption(tbl)
        rows = []
        for tr in children(tbl, "tr"):
            cells = []
            for tc in children(tr, "tc"):
                span = first_child(tc, "cellSpan")
                rs = max(1, to_int(span.get("rowSpan"), 1)) if span is not None else 1
                cs = max(1, to_int(span.get("colSpan"), 1)) if span is not None else 1
                attrs = (f' rowspan="{rs}"' if rs > 1 else "") + (f' colspan="{cs}"' if cs > 1 else "")
                cell_css = [self.st.cell_css(tc.get("borderFillIDRef", ""))]
                csz = first_child(tc, "cellSz")
                if csz is not None and to_int(csz.get("width")):
                    cell_css.append(f"width:{pt(csz.get('width'))}")
                if csz is not None and to_int(csz.get("height")):
                    cell_css.append(f"height:{pt(csz.get('height'))}")
                margin = first_child(tc, "cellMargin")
                if margin is not None:
                    cell_css.append("padding:" + " ".join(pt(margin.get(k)) for k in ("top", "right", "bottom", "left")))
                sub = first_child(tc, "subList")
                if sub is not None:
                    va = {"TOP": "top", "BOTTOM": "bottom"}.get(sub.get("vertAlign", ""), "middle")
                    cell_css.append(f"vertical-align:{va}")
                inner = self.paragraphs(sub) if sub is not None else ""
                cells.append(f'<td{attrs} style="{";".join(cell_css)}">{inner}</td>')
            rows.append(f"<tr>{''.join(cells)}</tr>")
        return (f'<table class="tbl" data-table="{number}" style="{";".join(css)}">'
                f'{caption}{"".join(rows)}</table>')

    # 섹션 ----------------------------------------------------------------
    def _page_margin(self, name, css):
        # 자동 쪽 나눔을 알 수 없어 홀짝이 다르면 첫 쪽에 종류별로 한 번씩 모아 보인다.
        variants = self.hf[name]
        if not variants:
            return "", 0, 0
        before = self.html_bytes
        if len(variants) == 1:
            content, images = next(iter(variants.values()))
            fragment = self.account(f'<div class="hf {css}">{content}</div>')
            return fragment, self.html_bytes - before, images
        labels = {"ODD": "홀수 쪽", "EVEN": "짝수 쪽", "BOTH": "양쪽"}
        content = "".join(f"<small>{labels[page]}</small>{value}" for page, (value, _) in variants.items())
        return self.account(f'<div class="hf {css}">{content}</div>'), 0, 0

    def section(self, root, sec_pr) -> List[str]:
        """섹션 하나를 쪽별로 나눈 HTML 조각 목록으로."""
        self.hf = {"header": {}, "footer": {}}
        page_css = self._page_css(sec_pr)
        pages: List[List[str]] = [[]]
        for p in root:
            if local(p.tag) != "p":
                continue
            if p.get("pageBreak") == "1" and pages[-1]:
                pages.append([])
            pages[-1].append(self.account(self.paragraph(p)))
        if self.notes:
            pages[-1].append(self.account('<div class="notes">' + "".join(self.notes) + "</div>"))
            self.notes = []

        # 본문과 같은 조각을 참조한 채 합계만 먼저 계산한다. 쪽마다 긴 문자열을 다시 만들지 않는다.
        head, head_size, head_images = self._page_margin("header", "head")
        foot, foot_size, foot_images = self._page_margin("footer", "foot")
        extra = (head_size + foot_size) * (len(pages) - 1)
        images = (head_images + foot_images) * (len(pages) - 1)
        repeat = (self.repeat_bytes + extra <= MAX_REPEAT_BYTES and
                  self.image_bytes + images <= MAX_TOTAL_IMAGE_BYTES and
                  self.html_bytes + extra <= MAX_HTML_BYTES)
        if repeat:
            self.html_bytes += extra
            self.repeat_bytes += extra
            self.image_bytes += images
        else:
            self.stats["warnings"].append(
                f'{self.stats["pages"] + 1}쪽부터 시작하는 섹션은 용량 제한으로 머리말·꼬리말을 첫 쪽에만 표시했습니다.')
        out = []
        for i, body in enumerate(pages):
            self.stats["pages"] += 1
            out.append(self.account(f'<section class="page" style="{page_css}">'))
            if not i or (repeat and head_size):
                out.append(head)
            out.extend(body)
            if not i or (repeat and foot_size):
                out.append(foot)
            out.append(self.account(f'<div class="pno">{self.stats["pages"]}</div></section>\n'))
        return out

    @staticmethod
    def _page_css(sec_pr) -> str:
        page = first_child(sec_pr, "pagePr") if sec_pr is not None else None
        if page is None:
            return "--w:595pt;width:595pt;min-height:842pt;padding:56pt"
        w, h = to_int(page.get("width"), 59528), to_int(page.get("height"), 84188)
        if page.get("landscape") == "NARROWLY" and w < h:
            w, h = h, w
        css = [f"--w:{pt(w)}", f"width:{pt(w)}", f"min-height:{pt(h)}"]   # --w: 화면 폭에 맞춘 자동 축소 계산용
        m = first_child(page, "margin")
        if m is not None:
            top = to_int(m.get("top")) + to_int(m.get("header"))
            bottom = to_int(m.get("bottom")) + to_int(m.get("footer"))
            left = to_int(m.get("left")) + to_int(m.get("gutter"))
            css.append(f"padding:{pt(top)} {pt(m.get('right'))} {pt(bottom)} {pt(left)}")
        return ";".join(css)


_CSS = """
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:flex;flex-direction:column;background:#e8eaed;font-family:"Malgun Gothic","Apple SD Gothic Neo","Noto Sans KR",sans-serif;color:#000}
.top,.status{position:sticky;z-index:2;flex:none;display:flex;align-items:center;gap:8px;background:#f8f9fa;color:#5f6368;font-size:12px;line-height:1.4;padding:0 14px;white-space:nowrap}
.top{top:0;height:36px;border-bottom:1px solid #dadce0}
.top .doc{min-width:0;color:#202124;font-size:13px;font-weight:600;overflow:hidden;text-overflow:ellipsis}
.top .tag{flex:none;border:1px solid #dadce0;border-radius:10px;padding:0 8px;font-size:11px;background:#fff}
.status{bottom:0;margin-top:auto;height:26px;border-top:1px solid #dadce0;font-size:11px;justify-content:space-between}
.status span{min-width:0;overflow:hidden;text-overflow:ellipsis}
.page{position:relative;flex:none;margin:16px auto;background:#fff;box-shadow:0 0 0 1px rgba(60,64,67,.12),0 2px 8px rgba(60,64,67,.18);font-size:10pt;line-height:1.6}
@supports (zoom:tan(atan2(1px,1px))){.page{zoom:min(1,tan(atan2(100vw - 32px,var(--w))))}}
.p{margin:0;white-space:pre-wrap;word-break:keep-all;overflow-wrap:break-word}
.tab{display:inline-block;width:2em}
.tbl{border-collapse:collapse;display:inline-table;vertical-align:top;table-layout:auto;text-indent:0}
.tbl td{padding:1.4pt 1.4pt;text-indent:0}
.tbl .p{white-space:pre-wrap}
.pic{display:inline-block;max-width:100%;vertical-align:bottom;object-fit:contain}
.pic.missing{border:1px dashed #999;color:#777;font-size:9pt;text-align:center;padding:4px;min-width:60px;min-height:24px}
.textbox{display:inline-block;max-width:100%;border:1px dashed #9aa;padding:4pt;vertical-align:top;text-indent:0}
.eq{font-family:"Cambria Math","Times New Roman",serif;font-style:italic;background:#f4f4f8;padding:0 3px}
.hf{color:#555;font-size:8.5pt;position:absolute;left:0;right:0;padding:0 10%}
.hf.head{top:14pt}.hf.foot{bottom:14pt}
.notes{margin-top:18pt;border-top:1px solid #888;padding-top:6pt;font-size:9pt}
.note .p{display:inline}
.noteref{font-size:70%}
.pno{position:absolute;right:12pt;bottom:6pt;color:#aaa;font-size:8pt}
@media print{.top,.status{display:none}body{background:#fff;display:block}.page{box-shadow:none;margin:0;zoom:1}}
"""


def render(path: str, images: bool = True) -> tuple:
    """(html 문자열, 통계 dict)를 돌려준다. 읽기 실패는 HwpxError."""
    return render_document(load(path), images)


def render_document(doc: Document, images: bool) -> tuple:
    """CLI에서는 이미 해석한 문서를 재사용한다."""
    path = doc.path
    pkg = Package(path)
    try:
        header = pkg.read_xml("Contents/header.xml") if pkg.has("Contents/header.xml") else None
    except HwpxError as exc:
        if exc.code != "broken_xml":
            raise
        header = None   # 서식 정보가 깨져도 기본 서식으로 그린다(load()는 경고만 남김)
    renderer = _Renderer(doc, pkg, _Styles(header), images)
    pages: List[str] = []
    for section in doc.sections:
        root = pkg.read_xml(section["name"])
        sec_pr = first_desc(root, "secPr")
        pages.extend(renderer.section(root, sec_pr))
    title = meaningful_title(doc.meta.get("title", "")) or os.path.splitext(os.path.basename(path))[0]
    st = renderer.stats
    # 제목이 없으면 파일명을 쓰되 경로·확장자는 표시하지 않는다.
    title = renderer.escape(title)
    counts = (f"쪽 나눔 기준 {st['pages']}쪽 · 표 {st['tables']} · 그림 {st['images']}"
              + (f" (표시 못 한 그림 {st['images_skipped']})" if st["images_skipped"] else ""))
    top = f'<header class="top"><span class="doc">{title}</span><span class="tag">미리보기</span></header>'
    status = (f'<footer class="status"><span>{counts}</span>'
              "<span>근사치 · 최종 모양은 한컴오피스에서 확인</span></footer>")
    prefix = (
        "<!DOCTYPE html>\n<html lang=\"ko\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; img-src data:; style-src 'unsafe-inline'\">"
        f"<title>{title} - 미리보기</title><style>{_CSS}</style></head>"
        f"<body>{top}\n"
    )
    pages.insert(0, renderer.account(prefix))
    pages.append(renderer.account(f"{status}</body></html>\n"))
    st["html_bytes"] = renderer.html_bytes
    st["image_bytes"] = renderer.image_bytes
    return "".join(pages), st
