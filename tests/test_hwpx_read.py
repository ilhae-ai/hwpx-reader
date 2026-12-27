"""hwpx-reader 테스트 (표준 라이브러리 unittest).

실행: python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import contextlib
import csv
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skill", "hwpx-reader", "scripts")
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
sys.path.insert(0, SCRIPTS)

import hwpx_analyze  # noqa: E402
import hwpx_core  # noqa: E402
import hwpx_preview  # noqa: E402
import hwpx_read  # noqa: E402

NS = ('xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph" '
      'xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" '
      'xmlns:hc="http://www.hancom.co.kr/hwpml/2011/core"')


def fixture(name: str) -> str:
    return os.path.join(FIXTURES, name)


def run_cli(*argv) -> tuple:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = hwpx_read.main(list(argv))
    return code, buf.getvalue()


# ---------------------------------------------------------------------------
# 합성 HWPX 만들기
# ---------------------------------------------------------------------------

def p(text: str = "", inner: str = "") -> str:
    t = f"<hp:t>{text}</hp:t>" if text else ""
    return f'<hp:p paraPrIDRef="0" styleIDRef="0"><hp:run charPrIDRef="0">{inner}{t}</hp:run></hp:p>'


def cell(row, col, text="", rowspan=1, colspan=1, name="", inner=""):
    nm = f' name="{name}"' if name else ""
    return (f'<hp:tc{nm}><hp:subList>{p(text, inner)}</hp:subList>'
            f'<hp:cellAddr colAddr="{col}" rowAddr="{row}"/>'
            f'<hp:cellSpan colSpan="{colspan}" rowSpan="{rowspan}"/></hp:tc>')


def table(rows, cols, trs: str) -> str:
    return f'<hp:tbl rowCnt="{rows}" colCnt="{cols}">{trs}</hp:tbl>'


HEADER_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<hh:head xmlns:hh="http://www.hancom.co.kr/hwpml/2011/head">'
    '<hh:fontfaces><hh:fontface lang="HANGUL"><hh:font id="0" face="맑은 고딕"/></hh:fontface></hh:fontfaces>'
    '<hh:charProperties><hh:charPr id="0" height="1150" textColor="#000000">'
    '<hh:fontRef hangul="0"/><hh:bold/></hh:charPr></hh:charProperties>'
    '<hh:paraProperties><hh:paraPr id="0"><hh:align horizontal="JUSTIFY"/>'
    '<hh:lineSpacing type="PERCENT" value="160"/></hh:paraPr></hh:paraProperties>'
    '<hh:styles><hh:style id="0" type="PARA" name="바탕글"/></hh:styles></hh:head>'
)


def make_hwpx(path: str, sections, header: str = HEADER_XML, manifest: str = "", spine_order=None,
              mimetype: str = "application/hwp+zip", raw_sections=None):
    """sections: 섹션별 본문 XML 조각 목록."""
    names = [f"Contents/section{i}.xml" for i in range(len(sections))]
    order = spine_order if spine_order is not None else list(range(len(sections)))
    items = "".join(f'<opf:item id="section{i}" href="{n}" media-type="application/xml"/>' for i, n in enumerate(names))
    spine = "".join(f'<opf:itemref idref="section{i}"/>' for i in order)
    hpf = ('<?xml version="1.0" encoding="UTF-8"?><opf:package xmlns:opf="http://www.idpf.org/2007/opf/">'
           '<opf:metadata><opf:title>시험 문서</opf:title></opf:metadata>'
           f'<opf:manifest>{items}</opf:manifest><opf:spine>{spine}</opf:spine></opf:package>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(zipfile.ZipInfo("mimetype"), mimetype)
        z.writestr("Contents/content.hpf", hpf)
        z.writestr("Contents/header.xml", header)
        z.writestr("META-INF/manifest.xml", manifest or
                   '<odf:manifest xmlns:odf="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"/>')
        for i, (n, body) in enumerate(zip(names, sections)):
            if raw_sections and i in raw_sections:
                z.writestr(n, raw_sections[i])
            else:
                z.writestr(n, f'<?xml version="1.0" encoding="UTF-8"?><hs:sec {NS}>{body}</hs:sec>')


SEC_PR = ('<hp:secPr><hp:pagePr landscape="NARROWLY" width="84188" height="59528">'
          '<hp:margin header="4252" footer="4252" gutter="0" left="5669" right="5669" top="2834" bottom="2834"/>'
          '</hp:pagePr></hp:secPr>')

RICH_BODY = (
    p("", SEC_PR)
    + p("제목  2025년 업무 계획")
    + p("일시: 2025.1.6 오후 3시, 회의비 345천원")
    + p("", table(3, 3,
                  "<hp:tr>" + cell(0, 0, "성명") + cell(0, 1, "", name="성명값") + cell(0, 2, "비고", rowspan=3) + "</hp:tr>"
                  + "<hp:tr>" + cell(1, 0, "소속") + cell(1, 1, "행정과") + "</hp:tr>"
                  + "<hp:tr>" + cell(2, 0, "합계", colspan=2) + "</hp:tr>"))
    + p("", table(1, 1, "<hp:tr>" + cell(0, 0, "바깥", inner=table(1, 2, "<hp:tr>" + cell(0, 0, "안1") + cell(0, 1, "안2") + "</hp:tr>")) + "</hp:tr>"))
    + p("각주가 있는 문장", '<hp:ctrl><hp:footNote><hp:subList>' + p("각주 내용입니다") + '</hp:subList></hp:footNote></hp:ctrl>')
    + p("", '<hp:ctrl><hp:header applyPageType="BOTH"><hp:subList>' + p("머리말 글") + '</hp:subList></hp:header></hp:ctrl>')
    + p("", '<hp:rect><hp:drawText><hp:subList>' + p("글상자 안 글") + '</hp:subList></hp:drawText></hp:rect>')
    + p("□ 1단계 항목 기호로 쓴 네모")
    + p("동의 여부 □ 예 □ 아니오, 성명 (        ) (인)")
    + p("", '<hp:ctrl><hp:fieldBegin type="CLICK_HERE" name="연락처"/></hp:ctrl>')
    + p("담당자 ○○○, 2026년  월  일")
    + p("줄<hp:lineBreak/>바꿈과<hp:tab/>탭")
    + p("붙임 1. 계획서 1부.")
)


class Synthetic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.path = os.path.join(cls.tmp.name, "rich.hwpx")
        make_hwpx(cls.path, [RICH_BODY])
        cls.doc = hwpx_core.load(cls.path)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_page_setup_landscape(self):
        page = self.doc.sections[0]["page"]
        self.assertEqual(page["paper"], "A4")
        self.assertEqual(page["orientation"], "가로")
        self.assertEqual(page["margin_mm"]["left"], 20.0)

    def test_merged_cells_grid(self):
        t = self.doc.tables[0]
        self.assertEqual(t.grid(), [["성명", "", "비고"], ["소속", "행정과", ""], ["합계", "", ""]])
        self.assertEqual(t.merge_map(), [["cell", "cell", "cell"], ["cell", "cell", "up"], ["cell", "left", "up"]])
        self.assertEqual(t.grid(fill_merged=True)[2], ["합계", "합계", "비고"])
        self.assertEqual(len(t.merged_cells), 2)

    def test_nested_table_numbering(self):
        outer, inner = self.doc.tables[1], self.doc.tables[2]
        self.assertIn("[표 3]", outer.cells[0]["text"])
        self.assertEqual(inner.parent, 2)
        self.assertEqual(inner.grid(), [["안1", "안2"]])

    def test_notes_headers_textboxes_fields(self):
        self.assertEqual(self.doc.notes[0]["text"], "각주 내용입니다")
        self.assertEqual(self.doc.headers[0]["text"], "머리말 글")
        self.assertEqual(self.doc.textboxes[0]["text"], "글상자 안 글")
        self.assertEqual(self.doc.fields[0], {"type": "CLICK_HERE", "name": "연락처", "section": 0, "where": "body"})

    def test_inline_line_break_and_tab(self):
        texts = [p.text for p in self.doc.paragraphs]
        self.assertIn("줄\n바꿈과\t탭", texts)

    def test_char_style(self):
        s = self.doc.char_style("0")
        self.assertEqual((s["font"], s["size_pt"], s["bold"]), ("맑은 고딕", 11.5, True))

    def test_structure_finds_blanks(self):
        data = hwpx_analyze.structure(self.doc)
        labels = {(e["table"], e["label"]) for e in data["empty_cells"]}
        self.assertIn((1, "성명"), labels)
        kinds = data["summary"]["placeholders"]
        self.assertEqual(kinds.get("체크박스"), 2)
        self.assertEqual(kinds.get("괄호 빈칸"), 1)
        self.assertEqual(kinds.get("서명·날인"), 1)
        self.assertEqual(kinds.get("자리표시(○○)"), 1)
        self.assertEqual(kinds.get("날짜 빈칸"), 1)
        self.assertEqual(data["named_cells"][0]["name"], "성명값")
        self.assertFalse(data["named_cells"][0]["filled"])
        self.assertEqual(data["click_here_fields"][0]["name"], "연락처")
        self.assertIn({"table": 1, "row": 2, "label": "소속", "value": "행정과"}, data["label_value_pairs"])

    def test_check_rules(self):
        data = hwpx_analyze.check(self.doc, strict=True)
        rules = set(data["summary"]["by_rule"])
        for expected in ("DATE_NO_SPACE", "TIME_AMPM", "MONEY_CHEONWON", "PLACEHOLDER_LEFT"):
            self.assertIn(expected, rules)
        self.assertTrue(data["looks_like_gonmun"])  # 제목 + 붙임
        self.assertIn("END_MARK_MISSING", rules)
        self.assertIn("BUNIM_SINGLE_NUMBER", rules)

    def test_check_soft_mode_downgrades(self):
        path = os.path.join(self.tmp.name, "report.hwpx")
        make_hwpx(path, [p("추진 실적(’24.12.) 정리")])
        data = hwpx_analyze.check(hwpx_core.load(path))
        self.assertFalse(data["looks_like_gonmun"])
        self.assertEqual(data["findings"][0]["severity"], "warning")
        strict = hwpx_analyze.check(hwpx_core.load(path), strict=True)
        self.assertEqual(strict["findings"][0]["severity"], "error")

    def test_section_order_follows_spine(self):
        path = os.path.join(self.tmp.name, "order.hwpx")
        make_hwpx(path, [p("첫째"), p("둘째"), p("셋째")], spine_order=[2, 0, 1])
        doc = hwpx_core.load(path)
        self.assertEqual([s["body"][0].text for s in doc.sections], ["셋째", "첫째", "둘째"])

    def test_section_missing_from_spine_is_kept(self):
        path = os.path.join(self.tmp.name, "spine.hwpx")
        make_hwpx(path, [p("첫째"), p("둘째")], spine_order=[0, 0])
        doc = hwpx_core.load(path)
        self.assertEqual([s["body"][0].text for s in doc.sections], ["첫째", "둘째"])
        self.assertTrue(any("section1" in w for w in doc.warnings))

    def test_check_ignores_ratios(self):
        def rules(text):
            path = os.path.join(self.tmp.name, "ratio.hwpx")
            make_hwpx(path, [p(text)])
            return set(hwpx_analyze.check(hwpx_core.load(path), strict=True)["summary"]["by_rule"])
        self.assertNotIn("TIME_NO_ZERO", rules("축척 1:25,000 지도, 교사 비율 1:15"))
        self.assertIn("TIME_NO_ZERO", rules("회의는 9:30에 시작"))

    def test_superscript_is_marked(self):
        header = HEADER_XML.replace("</hh:charProperties>",
                                    '<hh:charPr id="9" height="1000"><hh:supscript/></hh:charPr></hh:charProperties>')
        if header == HEADER_XML:
            self.skipTest("시험용 header에 charProperties가 없음")
        path = os.path.join(self.tmp.name, "sup.hwpx")
        body = ('<hp:p paraPrIDRef="0"><hp:run charPrIDRef="9"><hp:t>’24</hp:t></hp:run>'
                '<hp:run charPrIDRef="0"><hp:t>18개소</hp:t></hp:run></hp:p>')
        make_hwpx(path, [body], header=header)
        self.assertEqual(hwpx_core.load(path).paragraphs[0].text, "^(’24)18개소")
        html_text, _ = hwpx_preview.render(path)
        self.assertIn("vertical-align:super", html_text)

    def test_spans_kept_without_row_count(self):
        path = os.path.join(self.tmp.name, "nocount.hwpx")
        tbl = ('<hp:tbl><hp:tr>' + cell(0, 0, "a", rowspan=2) + cell(0, 1, "b") + '</hp:tr><hp:tr>'
               + cell(1, 1, "c") + '</hp:tr></hp:tbl>')
        make_hwpx(path, [p("", tbl)])
        self.assertEqual(hwpx_core.load(path).tables[0].merge_map()[1][0], "up")

    def test_meaningless_title_is_hidden(self):
        self.assertEqual(hwpx_core.meaningful_title("2025"), "")
        self.assertEqual(hwpx_core.meaningful_title("3"), "")
        self.assertEqual(hwpx_core.meaningful_title("업무계획"), "업무계획")

    def test_section_numeric_fallback(self):
        path = os.path.join(self.tmp.name, "nospine.hwpx")
        bodies = [p(f"S{i}") for i in range(12)]
        make_hwpx(path, bodies, spine_order=[])
        doc = hwpx_core.load(path)
        self.assertEqual([s["body"][0].text for s in doc.sections], [f"S{i}" for i in range(12)])


class Errors(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def path(self, name):
        return os.path.join(self.tmp.name, name)

    def assertCode(self, path, code):
        with self.assertRaises(hwpx_core.HwpxError) as ctx:
            hwpx_core.load(path)
        self.assertEqual(ctx.exception.code, code)
        return ctx.exception

    def test_hwp_binary(self):
        path = self.path("old.hwp")
        with open(path, "wb") as fh:
            fh.write(hwpx_core.OLE_SIGNATURE + b"\0" * 600)
        err = self.assertCode(path, "hwp_binary")
        self.assertIn("hwpx", err.message)

    def test_missing_empty_text_zip(self):
        self.assertCode(self.path("nope.hwpx"), "not_found")
        open(self.path("empty.hwpx"), "wb").close()
        self.assertCode(self.path("empty.hwpx"), "empty_file")
        with open(self.path("plain.hwpx"), "w") as fh:
            fh.write("hello")
        self.assertCode(self.path("plain.hwpx"), "not_hwpx")
        with open(self.path("broken.hwpx"), "wb") as fh:
            fh.write(b"PK\x03\x04garbage")
        self.assertCode(self.path("broken.hwpx"), "broken_zip")

    def test_docx_and_generic_zip(self):
        with zipfile.ZipFile(self.path("a.hwpx"), "w") as z:
            z.writestr("word/document.xml", "<w/>")
        self.assertIn("워드", self.assertCode(self.path("a.hwpx"), "not_hwpx").message)
        with zipfile.ZipFile(self.path("b.hwpx"), "w") as z:
            z.writestr("readme.txt", "x")
        self.assertCode(self.path("b.hwpx"), "not_hwpx")

    def test_entity_declaration_rejected(self):
        path = self.path("xxe.hwpx")
        evil = ('<?xml version="1.0"?><!DOCTYPE sec [<!ENTITY a "aaaa">]>'
                f'<hs:sec {NS}>{p("&a;")}</hs:sec>')
        make_hwpx(path, [p("x")], raw_sections={0: evil})
        self.assertCode(path, "unsafe_xml")

    def test_hostile_files_are_contained(self):
        # 터무니없는 병합 값·음수 주소: 격자가 폭증하거나 오류 없이 표 범위 안으로 제한
        path = self.path("span.hwpx")
        make_hwpx(path, [p("", table(1, 2, "<hp:tr>" + cell(0, -5, "a", rowspan=20000, colspan=20000)
                                     + cell(0, 1, "b") + "</hp:tr>"))])
        t = hwpx_core.load(path).tables[0]
        self.assertEqual(len(t.grid()), 1)
        self.assertEqual(len(t.grid()[0]), 2)
        # UTF-16으로 감싼 엔티티 선언
        path = self.path("u16.hwpx")
        evil = ('<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE sec [<!ENTITY a "aaaa">]>'
                f'<hs:sec {NS}>{p("&a;")}</hs:sec>').encode("utf-16")
        make_hwpx(path, [p("x")], raw_sections={0: evil})
        self.assertCode(path, "unsafe_xml")
        # 깊게 중첩된 XML
        path = self.path("deep.hwpx")
        deep = f'<hs:sec {NS}>' + "<hp:x>" * 5000 + "</hp:x>" * 5000 + "</hs:sec>"
        make_hwpx(path, [p("x")], raw_sections={0: deep})
        self.assertCode(path, "too_deep")

    def test_encrypted(self):
        path = self.path("enc.hwpx")
        make_hwpx(path, [p("x")], manifest='<manifest><file-entry><encryption-data/></file-entry></manifest>')
        self.assertCode(path, "encrypted")

    def test_cli_reports_error_with_exit_2(self):
        path = self.path("old.hwp")
        with open(path, "wb") as fh:
            fh.write(hwpx_core.OLE_SIGNATURE)
        code, out = run_cli("info", path, "--format", "json")
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out)["error"], "hwp_binary")


class Review(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.path = str(self.folder / "시험.hwpx")
        self.out = str(self.folder / "결과.html")

    def result(self, cmd, *args, status=0):
        code, out = run_cli(cmd, self.path, *args, "--format", "json")
        self.assertEqual(code, status, out[:500])
        data = json.loads(out)
        if status:
            self.assertFalse(data["ok"])
            self.assertRegex(data["message"], "[가-힣]")
        return data

    def parts(self, change):
        with zipfile.ZipFile(self.path) as z:
            parts = {name: z.read(name) for name in z.namelist()}
        change(parts)
        with zipfile.ZipFile(self.path, "w", zipfile.ZIP_DEFLATED) as z:
            for name, data in parts.items():
                z.writestr(name, data)

    @staticmethod
    def ctrl(tag, body):
        return f"<hp:ctrl><hp:{tag}><hp:subList>{body}</hp:subList></hp:{tag}></hp:ctrl>"

    @staticmethod
    def box(text):
        return "<hp:rect><hp:drawText><hp:subList>" + p(text) + "</hp:subList></hp:drawText></hp:rect>"

    @staticmethod
    def one_cell(text="", inner=""):
        return table(1, 1, "<hp:tr>" + cell(0, 0, text, inner=inner) + "</hp:tr>")

    def test_source_aliases(self):
        make_hwpx(self.path, [p("", self.one_cell("원본") * 2)])
        original = Path(self.path).read_bytes()
        os.link(self.path, self.out)
        for target in (self.path, self.out):
            self.assertEqual(self.result("preview", "-o", target, status=1)["error"], "same_file")
        target = self.folder / "시험_표2.csv"
        os.symlink(self.path, str(target))
        self.assertEqual(self.result("tables", "--csv-dir", str(self.folder), status=1)["error"], "same_file")
        self.assertFalse((self.folder / "시험_표1.csv").exists())
        self.assertEqual(Path(self.path).read_bytes(), original)

    def test_real_output_parent(self):
        make_hwpx(self.path, [p("", self.one_cell("내용"))])
        original = Path(self.path).read_bytes()
        actual = self.folder / "실제 폴더"
        (actual / "하위").mkdir(parents=True)
        link = self.folder / "링크"
        link.symlink_to(actual / "하위", target_is_directory=True)
        for suffix in ("", "새 폴더"):
            folder = link / ".." / suffix
            expected = actual.resolve() / suffix
            saved = self.result("preview", "-o", str(folder / "결과.html"))["file"]
            self.assertEqual(Path(saved), expected / "결과.html")
            self.assertTrue(os.path.samefile(saved, folder / "결과.html"))
            csv_files = self.result("tables", "--csv-dir", str(folder))["csv_files"]
            self.assertEqual(csv_files, [str(expected / "시험_표1.csv")])
            self.assertTrue(os.path.samefile(csv_files[0], folder / "시험_표1.csv"))
        self.assertFalse((self.folder / "새 폴더").exists())
        os.link(self.path, actual / "원본")
        target = str(link / ".." / "원본")
        self.assertEqual(self.result("preview", "-o", target, status=1)["error"], "same_file")
        self.assertEqual(self.result("tables", "--csv-dir", "", status=1)["error"], "bad_output")
        self.assertEqual(Path(self.path).read_bytes(), original)

    def test_preview_page_variants(self):
        def margin(tag, page, text):
            return self.ctrl(tag, p(text)).replace(f"<hp:{tag}>", f'<hp:{tag} applyPageType="{page}">')

        new_page = p("다음").replace("<hp:p ", '<hp:p pageBreak="1" ')
        for tag, other in (("header", "footer"), ("footer", "header")):
            for pages in (0, 2):
                with self.subTest(tag=tag, pages=pages):
                    controls = (margin(tag, "EVEN", "짝수 둘째") + margin(tag, "ODD", "홀수 ○○")
                                + margin(other, "BOTH", "공통"))
                    make_hwpx(self.path, [p("본문", controls) + new_page * pages])
                    html, stats = hwpx_preview.render(self.path)
                    for value in ("짝수 둘째", "홀수 ○○", "홀수 쪽", "짝수 쪽"):
                        self.assertEqual(html.count(value), 1)
                        self.assertIn(value, html.split("</section>")[0])
                    self.assertEqual(html.count("공통"), pages + 1)
                    self.assertEqual(stats["html_bytes"], len(html.encode()))
                    self.assertIn("default-src 'none'", html)
                    self.assertNotIn("<script", html)

    def test_preview_variant_budgets(self):
        pic = '<hp:pic><hc:img binaryItemIDRef="a"/></hp:pic>'
        controls = "".join(self.ctrl("header", p(page, pic)).replace(
            "<hp:header>", f'<hp:header applyPageType="{page}">') for page in ("BOTH", "ODD", "EVEN"))
        make_hwpx(self.path, [p("본문", controls) + p("다음").replace("<hp:p ", '<hp:p pageBreak="1" ')])

        def picture(parts):
            key = "Contents/content.hpf"
            parts[key] = parts[key].replace(b"</opf:manifest>", b'<opf:item id="a" href="BinData/a.bmp"/></opf:manifest>')
            parts["BinData/a.bmp"] = b"BM" * 50
        self.parts(picture)
        with mock.patch.object(hwpx_preview, "MAX_REPEAT_BYTES", 0):
            html, stats = hwpx_preview.render(self.path)
            self.assertEqual((html.count("data:image/"), stats["image_bytes"]), (3, 300))
            self.assertEqual(stats["html_bytes"], len(html.encode()))
            self.assertFalse(stats["warnings"])
        with mock.patch.object(hwpx_preview, "MAX_TOTAL_IMAGE_BYTES", 200):
            html, stats = hwpx_preview.render(self.path)
            self.assertEqual((html.count("data:image/"), stats["image_bytes"]), (2, 200))
            self.assertEqual(stats["images_skipped"], 1)
        with mock.patch.object(hwpx_preview, "MAX_HTML_BYTES", len(html.encode()) - 1):
            self.assertEqual(self.result("preview", "-o", self.out, status=2)["error"], "too_large")

    def test_preview_budgets(self):
        pic = '<hp:pic><hc:img binaryItemIDRef="a"/></hp:pic>'
        first = p("본문", self.ctrl("header", p("", pic)) + self.ctrl("footer", p("꼬리말")))
        make_hwpx(self.path, [first + p("다음").replace("<hp:p ", '<hp:p pageBreak="1" ') * 2])

        def picture(parts):
            key = "Contents/content.hpf"
            parts[key] = parts[key].replace(b"</opf:manifest>", b'<opf:item id="a" href="BinData/a.bmp"/></opf:manifest>')
            parts["BinData/a.bmp"] = b"BM" * 50
        self.parts(picture)
        html, stats = hwpx_preview.render(self.path)
        self.assertEqual((html.count("data:image/"), stats["image_bytes"]), (3, 300))
        self.assertEqual(stats["html_bytes"], len(html.encode()))
        for limit, size in (("MAX_TOTAL_IMAGE_BYTES", 250), ("MAX_REPEAT_BYTES", 10)):
            with mock.patch.object(hwpx_preview, limit, size):
                html, stats = hwpx_preview.render(self.path)
                self.assertEqual((html.count("꼬리말"), html.count("data:image/"), stats["image_bytes"]), (1, 1, 100))
                self.assertIn("첫 쪽", stats["warnings"][0])
                self.assertEqual(stats["html_bytes"], len(html.encode()))
        with mock.patch.object(hwpx_preview, "MAX_HTML_BYTES", 500):
            self.assertEqual(self.result("preview", "-o", self.out, "--no-images", status=2)["error"], "too_large")
            self.assertFalse(Path(self.out).exists())

    def test_long_scans(self):
        for cmd, value in (("info", "[그림 " * 50000), ("check", "1" * 200000),
                           ("check", "1" + ",000" * 50000), ("structure", "앞" + " " * 200000 + "뒤"),
                           ("structure", "  년" + " " * 200000 + "뒤")):
            make_hwpx(self.path, [p(value)])
            self.result(cmd)

    def test_xml_tag_budget(self):
        make_hwpx(self.path, ["<hp:p/>" * hwpx_core.MAX_XML_TAGS])
        with mock.patch.object(hwpx_core.ET, "fromstring", wraps=hwpx_core.ET.fromstring) as parse:
            self.assertEqual(self.result("info", status=2)["error"], "too_complex")
            self.assertTrue(all(len(call[0][0]) < 10000 for call in parse.call_args_list))

    def test_xml_part_totals(self):
        hpf, manifest = "Contents/content.hpf", "META-INF/manifest.xml"
        header, section = "Contents/header.xml", "Contents/section0.xml"
        for parts, status in (({hpf: 700000, section: 650000}, 0),
                              ({manifest: 700000, header: 700000, section: 700000}, 2)):
            with self.subTest(parts=parts):
                make_hwpx(self.path, [p("본문")])

                def pad(data):
                    for name, count in parts.items():
                        data[name] += b"<!--" + b"<" * count + b"-->"

                self.parts(pad)
                result = self.result("info", status=status)
                if status:
                    self.assertEqual(result["error"], "too_complex")
                else:
                    self.assertEqual(result["sections"], 1)

    def test_xml_exact_totals_and_reread(self):
        make_hwpx(self.path, [p("첫째"), p("둘째")], manifest="<manifest><!--<<<<--></manifest>")
        with zipfile.ZipFile(self.path) as z:
            parts = {n: z.read(n) for n in z.namelist() if n != "mimetype"}
        for limit, total, error in (("MAX_TOTAL_XML_BYTES", sum(map(len, parts.values())), "too_large"),
                                    ("MAX_TOTAL_XML_TAGS", sum(v.count(b"<") for v in parts.values()), "too_complex")):
            with self.subTest(limit=limit):
                with mock.patch.object(hwpx_core, limit, total):
                    self.assertEqual(self.result("info")["sections"], 2)
                    pkg = hwpx_core.Package(self.path)
                    with pkg.zf:
                        for name in list(parts) * 2:
                            pkg.read_xml(name)
                with mock.patch.object(hwpx_core, limit, total - 1):
                    self.assertEqual(self.result("info", status=2)["error"], error)

    def test_manifest_byte_limit(self):
        for extra in (0, 1):
            manifest = "<manifest/>"
            make_hwpx(self.path, [p("본문")], manifest=manifest.ljust(1024 * 1024 + extra))
            if extra:
                self.assertEqual(self.result("info", status=2)["error"], "too_large")
            else:
                self.assertEqual(self.result("info")["sections"], 1)

    def test_merged_budget(self):
        merged = table(100, 100, "<hp:tr>" + cell(0, 0, "가" * 250, 100, 100) + "</hp:tr>")
        make_hwpx(self.path, [p("", merged * 2)])
        dest = self.folder / "csv"
        with mock.patch.object(hwpx_core.Table, "grid", side_effect=AssertionError):
            err = self.result("tables", "--fill-merged", "--csv-dir", str(dest), status=2)
            self.assertEqual(err["error"], "too_large")
        self.assertFalse(dest.exists())
        self.assertEqual(len(self.result("tables")["tables"]), 2)

    def test_empty_table_row_budget(self):
        empty = table(10000, 0, "")
        make_hwpx(self.path, [p("", empty * 100)])
        with mock.patch.object(hwpx_core, "range", side_effect=AssertionError, create=True):
            tables = self.result("tables")["tables"]
            self.assertEqual(len(tables), 100)
            self.assertTrue(all(t["grid"] == [] for t in tables))
            self.assertEqual(hwpx_core.load(self.path).tables[0].merge_map(), [])
        make_hwpx(self.path, [p("", empty * 101)])
        self.assertEqual(self.result("tables", status=2)["error"], "too_complex")
        make_hwpx(self.path, [p("", table(0, 100, "") + '<hp:tbl rowCnt="10000"/>' + "<hp:tbl/>")])
        self.assertEqual([t["grid"] for t in self.result("tables")["tables"]], [[], [], []])
        make_hwpx(self.path, [p("", table(10000, 0, "<hp:tr>" + cell(0, 0, "값") + "</hp:tr>"))])
        self.assertEqual(self.result("tables", status=2)["error"], "broken_xml")
        make_hwpx(self.path, [p("", table(2, 1, "") * 2)])
        with mock.patch.object(hwpx_core, "MAX_GRID_CELLS", 7):
            self.assertEqual(self.result("info", status=2)["error"], "too_complex")

    def test_clip_sections(self):
        make_hwpx(self.path, [p("본문")])
        expected = self.result("text", "--sections", "1")
        with mock.patch.object(hwpx_read, "range", wraps=range, create=True) as ranges:
            self.assertEqual(self.result("text", "--sections", "1-1000000"), expected)
            ranges.assert_called_once_with(0, 1)

    def test_incomplete_sections(self):
        for missing in (False, True):
            for count in (1, 2):
                make_hwpx(self.path, [p("정상")] * count, raw_sections={0: "<html/>"})
                if missing:
                    self.parts(lambda parts: parts.pop("Contents/section0.xml"))
                if count == 1:
                    self.assertEqual(self.result("info", status=2)["error"], "missing_part" if missing else "broken_xml")
                else:
                    info = self.result("info")
                    self.assertEqual(info["sections"], 1)
                    self.assertIn("section0.xml", info["warnings"][0])
                    self.assertIn("section0.xml", run_cli("info", self.path)[1])
                    self.assertIn("정상", hwpx_preview.render(self.path)[0])

    def test_section_count_and_spine_warnings(self):
        header = HEADER_XML.replace("<hh:head ", '<hh:head secCnt="28" ')
        make_hwpx(self.path, [p("본문")] * 27, header=header)
        doc = hwpx_core.load(self.path)
        self.assertEqual((doc.declared_sections, len(doc.sections)), (28, 27))
        for cmd in ("info", "text"):
            warnings = self.result(cmd)["warnings"]
            self.assertRegex(warnings[0], r"secCnt=28.*27")
            self.assertIn(warnings[0], run_cli(cmd, self.path)[1])

        def references(parts):
            key = "Contents/content.hpf"
            parts[key] = parts[key].replace(
                b"</opf:manifest>", b'<opf:item id="head" href="header.xml"/>'
                b'<opf:item id="extra" href="Contents/appendix.xml"/></opf:manifest>').replace(
                b"</opf:spine>", b'<opf:itemref idref="head"/><opf:itemref idref="bodyB"/>'
                b'<opf:itemref idref="extra"/></opf:spine>')
        make_hwpx(self.path, [p("본문")])
        self.parts(references)
        self.assertEqual(hwpx_core.load(self.path).unresolved_spine,
                         {"bodyB": None, "extra": "Contents/appendix.xml"})
        info = self.result("info")
        self.assertEqual(info["sections"], 1)
        self.assertEqual(len(info["warnings"]), 2)
        for value in ("bodyB", "extra", "appendix.xml"):
            self.assertIn(value, " ".join(info["warnings"]))
            self.assertIn(value, run_cli("info", self.path)[1])

    def test_deflate_without_optional_modules(self):
        make_hwpx(self.path, [p("본문")])
        code = ('import runpy, sys; sys.modules["_lzma"] = sys.modules["_bz2"] = None; '
                'sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name="__main__")')
        proc = subprocess.run([sys.executable, "-S", "-c", code, os.path.join(SCRIPTS, "hwpx_read.py"),
                               "info", self.path, "--format", "json"], capture_output=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["first_lines"], ["본문"])

    def test_xml_encodings(self):
        for enc in ("ISO-8859-1", "X-NO-SUCH", "EUC-KR"):
            xml = f'<?xml version="1.0" encoding="{enc}"?><sec/>'
            make_hwpx(self.path, [""], raw_sections={0: xml})
            self.assertEqual(self.result("info", status=2)["error"], "unsafe_xml")
        make_hwpx(self.path, [""], raw_sections={0: b"<sec>\xff</sec>"})
        self.assertEqual(self.result("info", status=2)["error"], "unsafe_xml")

    def test_late_declarations(self):
        for decl in ('<!DOCTYPE sec [<!ATTLIST sec a CDATA "1">]>', '<!ENTITY a "a">'):
            make_hwpx(self.path, [""], raw_sections={0: " " * 5000 + decl + "<sec/>"})
            self.assertEqual(self.result("tables", status=2)["error"], "unsafe_xml")

    def test_zip_member_errors(self):
        with zipfile.ZipFile(self.path, "w") as z:
            z.writestr("Contents/section0.xml", "<sec>old</sec>")
        raw = Path(self.path).read_bytes()
        for error, offset, value in (("broken_zip", 0, 0), ("encrypted", 6, 1), ("unsupported_compression", 8, 99)):
            data = bytearray(raw)
            if offset:
                data[offset] = data[data.index(b"PK\x01\x02") + offset + 2] = value
            else:
                data = data.replace(b"old", b"new")
            Path(self.path).write_bytes(data)
            self.assertEqual(self.result("info", status=2)["error"], error)

    def test_invalid_sizes(self):
        make_hwpx(self.path, [p("", SEC_PR.replace("84188", "9" * 400))])
        self.assertEqual(self.result("info", status=2)["error"], "invalid_number")
        border = '<hh:borderFill><hh:leftBorder type="SOLID" width="1.2.3 mm"/></hh:borderFill>'
        make_hwpx(self.path, [p("가")], header=HEADER_XML.replace("</hh:head>", border + "</hh:head>"))
        self.assertEqual(self.result("preview", "-o", self.out, status=2)["error"], "invalid_number")

    def test_literal_markers(self):
        eq = "<hp:equation><hp:script>E=mc^2</hp:script></hp:equation>"
        pic = '<hp:pic><hc:img binaryItemIDRef="image1"/></hp:pic>'
        make_hwpx(self.path, [p("", eq) + p("", pic) + p("[그림 1]") + p("[표 7]") + p("[수식: 원문]")])
        for out in (run_cli("text", self.path)[1], run_cli("text", self.path, "--format", "json")[1],
                    hwpx_preview.render(self.path)[0]):
            for token in ("E=mc^2", "그림 image1", "[그림 1]", "[표 7]", "[수식: 원문]"):
                self.assertIn(token, out)

    def test_cell_textbox(self):
        make_hwpx(self.path, [p("", self.one_cell(inner=self.box("지급 한도 300만원")))])
        for fmt in ("md", "json"):
            out = run_cli("text", self.path, "--format", fmt)[1]
            self.assertIn("지급 한도 300만원", out)
            self.assertIn("표 1 (1,1)", out)
        self.assertIn("지급 한도 300만원", hwpx_preview.render(self.path)[0])

    def test_selected_objects(self):
        def body(label):
            ctrl = self.ctrl("header", p(label)) + self.ctrl("footNote", p(label, self.one_cell(label)))
            inner = self.one_cell(label) + self.box(label)
            return p(label, ctrl + self.box(label) + self.one_cell(label, inner))
        make_hwpx(self.path, [body("첫째"), body("둘째")])
        for i, other in ((1, "둘째"), (2, "첫째")):
            data = self.result("text", "--sections", str(i))
            self.assertNotIn(other, str(data))
            self.assertEqual(data["sections"][0]["index"], i)
            for key in ("notes", "headers_footers", "nested_tables", "other_tables", "other_textboxes"):
                self.assertEqual([obj["section"] for obj in data[key]], [i])
            for block in data["sections"][0]["blocks"]:
                if block["type"] != "paragraph":
                    self.assertEqual(block["section"], i)

    def test_section_headers_notes(self):
        body = p("첫째", self.ctrl("header", p("일반 공지")) + self.ctrl("footNote", p("가")))
        body += p("출처", self.ctrl("endNote", p("나")))
        make_hwpx(self.path, [body, p("둘째", self.ctrl("header", p("별첨 전용"))), p("셋째")])
        html, _ = hwpx_preview.render(self.path)
        self.assertEqual((html.count("일반 공지"), html.count("별첨 전용")), (1, 1))
        self.assertIn("각주 1)", html)
        self.assertIn("미주 1)", html)
        self.assertEqual(html.count('class="noteref">1)'), 2)

    def test_object_captions(self):
        def cap(value):
            return "<hp:caption><hp:subList>" + p(value) + "</hp:subList></hp:caption>"
        tbl = self.one_cell("500").replace("<hp:tr>", cap("단위는 백만 원") + "<hp:tr>")
        pic = "<hp:pic>" + cap("자료 출처 통계청") + "</hp:pic>"
        shape = "<hp:rect>" + cap("도형 설명") + "</hp:rect>"
        make_hwpx(self.path, [p("", tbl) + p("", pic) + p("", shape)])
        for out in (run_cli("text", self.path)[1], run_cli("text", self.path, "--format", "json")[1],
                    hwpx_preview.render(self.path, images=False)[0]):
            for text in ("단위는 백만 원", "자료 출처 통계청", "도형 설명"):
                self.assertIn(text, out)

    def test_table_in_caption(self):
        cap = "<hp:caption><hp:subList>" + p("", self.one_cell("단위 백만원")) + "</hp:subList></hp:caption>"
        outer = self.one_cell("100").replace("<hp:tr>", cap + "<hp:tr>")
        make_hwpx(self.path, [p("", outer), p("다른 섹션")])
        nested = self.result("text")["nested_tables"][0]
        self.assertEqual((nested["parent_table"], nested["location"]), (1, "표 1 캡션"))
        self.assertEqual(nested["grid"], [["단위 백만원"]])
        md = run_cli("text", self.path)[1]
        self.assertEqual(md.count("단위 백만원"), 1)
        self.assertLess(md.index("단위 백만원"), md.index("다른 섹션"))
        for args in (["--sections", "2"], ["--no-tables"]):
            self.assertNotIn("단위 백만원", run_cli("text", self.path, *args)[1])

    def test_merged_labels_boxes(self):
        rows = "<hp:tr>" + cell(0, 0, "성명", 2) + cell(0, 1) + "</hp:tr><hp:tr>" + cell(1, 1) + "</hp:tr>"
        body = p("", table(2, 2, rows)) + p("☐ 동의\n☑ 거절\n ✔ 기타\n □ 안내\n■ 설명")
        make_hwpx(self.path, [body])
        data = self.result("structure")
        self.assertEqual([item["label"] for item in data["empty_cells"]], ["성명", "성명"])
        self.assertEqual(data["summary"]["placeholders"], {"체크박스": 3})

    def test_date_v150_structure_spans(self):
        # c95685a의 structure가 문맥을 만들 때 쓴 실제 범위.
        cases = [
            ("납부기한      년    3월    일", ["      년    3월"]),
            ("2026년    월    일", ["년    월    일"]),
            ("정산월    년    월", ["    년    월"]),
            ("    년    월    일", ["    년    월"]),
            ("20  년  월  일", ["년  월  일"]),
            ("    년 월  일", ["    년 월"]),
            ("검토    년    12 월    일", ["    년    12 월"]),
            ("기한　　년　　월　　일", ["　　년　　월"]),
            ("납기    년  3월  일 / 2026년    월    일", ["    년  3월", "년    월    일"]),
            ("2026.  .  .2027.  .  . / 20　　.　　.　　.", []),
            ("2026년 12월 6일 / 2026. 12. 6.", []),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                make_hwpx(self.path, [p(text)])
                with mock.patch.object(hwpx_analyze, "snippet", side_effect=lambda t, a, b: t[a:b]):
                    data = self.result("structure")
                self.assertEqual([m["context"] for m in data["placeholders"] if m["kind"] == "날짜 빈칸"], expected)
                self.assertEqual(data["summary"]["placeholders"].get("날짜 빈칸", 0), len(expected))

    def test_date_v150_across_boundaries(self):
        field = ('<hp:ctrl><hp:fieldBegin id="1" type="CLICK_HERE" name="월"/></hp:ctrl>'
                 '<hp:t> </hp:t><hp:ctrl><hp:fieldEnd beginIDRef="1"/></hp:ctrl>')
        for middle in ("<hp:t><hp:tab/></hp:t>", "<hp:t><hp:lineBreak/></hp:t>", field,
                       "<hp:pic/><hp:t> </hp:t>", self.one_cell("본문") + "<hp:t> </hp:t>"):
            with self.subTest(middle=middle):
                make_hwpx(self.path, [p("", "<hp:t>신청    년</hp:t>" + middle + "<hp:t>월    일</hp:t>")])
                data = self.result("structure")
                self.assertEqual(data["placeholders"], [{"kind": "날짜 빈칸", "where": "본문", "context": "신청    년 월    일"}])

    def test_date_v150_caption_once(self):
        cap = "<hp:caption><hp:subList>" + p("작성일    년    월    일") + "</hp:subList></hp:caption>"
        make_hwpx(self.path, [p("", "<hp:pic>" + cap + "</hp:pic>") + p("", "<hp:rect>" + cap + "</hp:rect>")])
        marks = self.result("structure")["placeholders"]
        self.assertEqual([(m["kind"], m["where"]) for m in marks], [("날짜 빈칸", "본문")] * 2)

    def test_placeholder_displayed_hyphen(self):
        for sign in ("□", "■"):
            for space in (" ", "<hp:fwSpace/>", "<hp:nbSpace/>", "<hp:tab/>"):
                with self.subTest(sign=sign, space=space):
                    line = space + sign + " 예 □ 아니오"
                    make_hwpx(self.path, [p("<hp:hyphen/>" + line + "<hp:lineBreak/>" + line)])
                    marks = self.result("structure")["placeholders"]
                    self.assertEqual([m["kind"] for m in marks], ["체크박스"] * 3)
                    self.assertIn("-", marks[0]["context"])

        make_hwpx(self.path, [p("(  )<hp:hyphen/>○○")])
        self.assertEqual([m["kind"] for m in self.result("structure")["placeholders"]], ["자리표시(○○)", "괄호 빈칸"])

    def test_placeholder_v150_at_control(self):
        for tag in ("bookmark", "autoNum", "newNum", "footNote"):
            ctrl = f"<hp:ctrl><hp:{tag}/></hp:ctrl>"
            make_hwpx(self.path, [p("○", "<hp:t>○</hp:t>" + ctrl) + p("○○", "<hp:t>○○</hp:t>" + ctrl)])
            self.assertEqual([m["context"] for m in self.result("structure")["placeholders"]], ["○○", "○○○○"])

    def test_placeholder_v150_bookmark_signatures(self):
        book = '<hp:ctrl><hp:bookmark name="서명위치"/></hp:ctrl>'
        for left, right, kind in (("신청인 (", "서명)", "서명·날인"), ("보호자 (", "인)", "서명·날인"),
                                  ("담당자 (서", "명)", "서명·날인"), ("담당 (  ", "  )", "괄호 빈칸"),
                                  ("대표자 （  ", "  ）", "괄호 빈칸")):
            with self.subTest(left=left):
                make_hwpx(self.path, [p(right, "<hp:t>" + left + "</hp:t>" + book)])
                self.assertEqual(self.result("structure")["placeholders"],
                                 [{"kind": kind, "where": "본문", "context": left + right}])

    def test_structure_date_limit_v150(self):
        field = ('<hp:ctrl><hp:fieldBegin id="7" type="CLICK_HERE" name="대상"/></hp:ctrl>'
                 '<hp:t>○○</hp:t><hp:ctrl><hp:fieldEnd beginIDRef="7"/></hp:ctrl>')
        make_hwpx(self.path, [p("○○") * 198 + p("○○", field) + p("접수    년    월    일")])
        self.assertEqual(self.result("structure")["placeholders"][-1]["kind"], "날짜 빈칸")
        make_hwpx(self.path, [p("신청    년    월    일<hp:tab/>(  )<hp:tab/>○○")])
        for n in range(4):
            marks = self.result("structure", "--max-items", str(n))["placeholders"]
            self.assertEqual([m["kind"] for m in marks], ["자리표시(○○)", "괄호 빈칸", "날짜 빈칸"][:n])

    def test_placeholder_inline_spaces(self):
        for space in ("<hp:fwSpace/>", "<hp:nbSpace/>"):
            with self.subTest(space=space):
                body = ("기한    년{0}월 / 납부    년  3{0}월    일 / ( {0}) / ({0}인) / ○○{0}○○").format(space)
                make_hwpx(self.path, [p(body) + p("", self.one_cell(body))])
                data = self.result("structure")
                self.assertEqual(data["summary"]["placeholders"],
                                 {"날짜 빈칸": 4, "괄호 빈칸": 2, "서명·날인": 2, "자리표시(○○)": 4})
                self.assertEqual([m["where"] for m in data["placeholders"] if m["kind"] == "날짜 빈칸"],
                                 ["본문", "본문", "표 1 (1,1)", "표 1 (1,1)"])

    def test_placeholder_v150_boundaries(self):
        begin = '<hp:ctrl><hp:fieldBegin type="CLICK_HERE" id="1" name="성명"/></hp:ctrl>'
        end = '<hp:ctrl><hp:fieldEnd beginIDRef="1"/></hp:ctrl>'
        adjacent = end + begin.replace('"1"', '"2"').replace("성명", "소속")
        for sep in (adjacent, self.one_cell("가"), self.box("내용"), "<hp:pic/>", "<hp:ctrl><hp:bookmark/></hp:ctrl>"):
            with self.subTest(sep=sep):
                inner = "<hp:t>신청인 ○○</hp:t>" + sep + "<hp:t>○○</hp:t>"
                if sep == adjacent:
                    inner = begin + inner + end.replace('"1"', '"2"')
                make_hwpx(self.path, [p("", inner)])
                data = self.result("structure")
                self.assertEqual(data["summary"]["placeholders"], {"자리표시(○○)": 1})
                self.assertEqual(data["placeholders"][0]["context"], "신청인 ○○○○")
        mark = "<hp:t>○○</hp:t>"
        make_hwpx(self.path, [p("", mark + begin + mark + end + mark)])
        self.assertEqual(self.result("structure")["summary"]["placeholders"], {"자리표시(○○)": 1})
        for sep in ("<hp:tab/>", "<hp:lineBreak/>", "\n", "\t"):
            with self.subTest(sep=sep):
                make_hwpx(self.path, [p("○○" + sep + "○○" + sep + "○○") + p("(  " + sep + "  )")])
                self.assertEqual(self.result("structure")["summary"]["placeholders"], {"자리표시(○○)": 3, "괄호 빈칸": 1})
                make_hwpx(self.path, [p("(  )" + sep + "○○")])
                marks = self.result("structure")["placeholders"]
                self.assertEqual([m["kind"] for m in marks], ["자리표시(○○)", "괄호 빈칸"])

    def test_placeholder_v150_runs_and_objects(self):
        hidden = self.ctrl("hiddenComment", p("○○"))
        mixed = "<hp:t>○</hp:t>" + self.one_cell("○○") + "<hp:t>○</hp:t>"
        styled = '<hp:t>○</hp:t></hp:run><hp:run charPrIDRef="1"><hp:t>○</hp:t>'
        make_hwpx(self.path, [p("", mixed) + p("", styled) + p("○", "<hp:t>○</hp:t>" + hidden)])
        data = self.result("structure")
        self.assertEqual(data["summary"]["placeholders"], {"자리표시(○○)": 4})
        self.assertEqual([v["where"] for v in data["placeholders"]], ["본문", "표 1 (1,1)", "본문", "본문"])

    def notation(self, *lines):
        make_hwpx(self.path, [p("수신  각 학교장") + p("제목  안내") + "".join(p(t) for t in lines)])
        return self.result("check", "--strict")["summary"]["by_rule"]

    def test_notation_context(self):
        pairs = [
            ("DATE_NO_SPACE", "2026. 3.4.(수)", "2026. 3. 4.(수)"),
            ("DATE_NO_SPACE", "2026.3. 4.", "2026. 3. 4."),
            ("TIME_AMPM", "오후 3:30", "오후 회의는 15:30"),
            ("MONEY_CHEONWON", "학교 단위 지원액은 345천원입니다.", "(단위: 천원) 345"),
            ("MONEY_WON_SPACE", "참가비는 15,000 원입니다.", "참가비는 15,000원입니다. 1 원칙, 2 원인"),
            ("MONEY_WON_SPACE", "15,000 원을 납부", "15,000원을 납부"),
            ("BUNIM_SPACE", "붙임 신청서 1부.", "붙임  신청서 1부."),
        ]
        for code, bad, good in pairs:
            with self.subTest(code=code, bad=bad):
                self.assertIn(code, self.notation(bad + "  끝."))
                self.assertNotIn(code, self.notation(good + "  끝."))
        self.assertFalse(self.notation("붙임 파일을 확인해 주세요.", "오후 3시간 동안 진행합니다.  끝."))
        make_hwpx(self.path, [p("", self.one_cell("(단위: 천원)"))])
        self.assertFalse(self.result("check")["findings"])

    def test_times_vs_ratios(self):
        rules = self.notation("일시: 9:30, 10:30 중 선택", "참석 비율은 1:15로 조정합니다.  끝.")
        self.assertEqual(rules, {"TIME_NO_ZERO": 1})
        self.assertEqual(self.result("check")["findings"][0]["match"], "9:30")
        self.assertIn("TIME_COLON_SPACE", self.notation("일시: 9 : 30  끝."))
        self.assertFalse(self.notation("축척 1:25,000, 비율은 1:15, 비율 1 : 15, 09:30, 10:30  끝."))

    def test_won_endings_and_words(self):
        rule = "MONEY_WON_SPACE"
        rules = self.notation("비용 15,000 원입니다. 예산 10,000 원보다 큽니다.",
                              "신청 금액 3,000 원으로부터 6,000 원까지",
                              "급식비 5,000 원이나 6,000 원으로 결정합니다.  끝.")
        self.assertEqual(rules, {rule: 6})
        for suffix in ("씩", "정도", "이며", "까지는", "보다도", "으로부터의", "정도만"):
            with self.subTest(suffix=suffix):
                self.assertEqual(self.notation(f"5,000 원{suffix}  끝."), {rule: 1})
        for word in ("원칙", "원인", "원래", "원장", "원본", "원활", "원하는", "원칙으로"):
            with self.subTest(word=word):
                self.assertNotIn(rule, self.notation(f"5,000 {word}  끝."))

    def test_won_nominal_and_unit_endings(self):
        rule = "MONEY_WON_SPACE"
        self.notation("지원 금액은 50,000 원임.", "포인트는 1,000 원당 1점 부여",
                      "급식비 5,000 원에다 간식비 3,000 원 추가", "기준액은 20,000 원으로서 전년도와 동일함.",
                      "특별지원금 3,000 원뿐입니다.", "중학교 수학 단원 4 원의 성질", "제1 원칙과 2 원인  끝.")
        hits = self.result("check", "--rule", rule)["findings"]
        self.assertEqual([f["match"] for f in hits],
                         ["50,000 원", "1,000 원", "5,000 원", "3,000 원", "20,000 원", "3,000 원"])
        for suffix in ("임을", "당", "에다가", "으로써", "뿐", "뿐만 아니라", "가량", "씩입니다"):
            with self.subTest(suffix=suffix):
                self.assertEqual(self.notation(f"지원금 500 원{suffix}  끝."), {rule: 1})
                self.assertNotIn(rule, self.notation(f"지원금 500원{suffix}  끝."))

    def test_won_possessive_context(self):
        rule = "MONEY_WON_SPACE"
        for noun in ("성질", "넓이", "중심", "둘레", "방정식", "반지름", "작도", "정의"):
            with self.subTest(noun=noun):
                self.assertNotIn(rule, self.notation(f"수학 단원 4 원의 {noun}  끝."))
        self.assertEqual(self.notation("10,000 원의 예산과 500 원의 할인 혜택  끝."), {rule: 2})
        self.assertNotIn(rule, self.notation("제2 원당초등학교, 3 원인, 4 원칙  끝."))

    def test_won_v150_geometry_and_money(self):
        rule = "MONEY_WON_SPACE"
        for line in ("수학 4 원과 부채꼴", "수학 4 원과 직선의 위치 관계", "활동 2 원에 내접하는 삼각형",
                     "활동 3 원을 그리는 방법", "문제 13 원에 외접한 사각형", "실습 105 원을 작도하시오."):
            with self.subTest(line=line):
                self.assertEqual(self.notation(line + "  끝."), {rule: 1})
        self.assertNotIn(rule, self.notation("단원 4 원의 성질  끝."))
        self.assertEqual(self.notation("할인액 5 원과 10 원을 합산", "참가비 500 원에 간식 포함  끝."), {rule: 3})
        self.assertEqual(self.notation("교재비 2,000 원에 도형 교구 포함  끝."), {rule: 1})

    def test_won_v150_payment_context(self):
        rule = "MONEY_WON_SPACE"
        self.notation("이용료 500 원을 그린카드로 결제하면 100원이 할인됩니다.",
                      "건당 300 원을 그린카드 포인트로 지급합니다.",
                      "보호자 부담금 500 원을 원의 계좌로 납부하여 주시기 바랍니다.  끝.")
        for opts in ((), ("--strict",)):
            hits = self.result("check", "--rule", rule, *opts)["findings"]
            self.assertEqual([f["match"] for f in hits], ["500 원", "300 원", "500 원"])

    def test_won_v150_compound_endings(self):
        rule = "MONEY_WON_SPACE"
        for suffix in ("입니다", "이었습니다", "임", "당", "뿐입니다"):
            self.assertEqual(self.notation(f"보조금은 50,000 원{suffix}.  끝."), {rule: 1})
        for suffix in ("이어야 합니다", "입니다만 일부 면제됩니다", "이에요", "이었습니다만", "이어야만",
                       "이더라도", "이라서", "이었다", "이어서"):
            with self.subTest(suffix=suffix):
                self.assertNotIn(rule, self.notation(f"보조금은 50,000 원{suffix}.  끝."))
                self.assertNotIn(rule, self.notation(f"보조금은 50,000원{suffix}.  끝."))
        self.assertNotIn(rule, self.notation("4 원과목, 1 원예, 2 원인입니다.  끝."))

    def test_won_v150_conditions_and_quotation(self):
        rule = "MONEY_WON_SPACE"
        for text in ("참가비가 10,000 원일 경우 면제",
                     "수수료가 1,000 원인 경우에는 면제",
                     "지원 한도는 50,000 원이라고 안내함",
                     "지원액이 700 원일 경우에만 신청",
                     "교재비는 300 원이라고 합니다.",
                     "수수료가 1,000 원일 때 면제",
                     "수당이 5,000 원인 때에 한함",
                     "참가비는 2,000 원이었으나 변경",
                     "참가비가 10,000 원이라면 면제",
                     "지원 한도는 50,000 원이라는 점",
                     "납부액이 1,000 원이어도 신청 가능",
                     "참가비 500 원인 경우"):
            with self.subTest(text=text):
                self.assertNotIn(rule, self.notation(text + "  끝."))
                self.assertNotIn(rule, self.notation(text.replace(" 원", "원") + "  끝."))
        for text in ("수학 3 원일 때", "문제 2 원이었으나", "5,000 원인 때문에", "단위: 500 원인 때",
                     "5,000 원인 조사", "제1 원인", "1,000 원일초등학교", "사고 2 원인별 집계",
                     "문제 2 원이라면", "수학 3 원이라는 도형", "예제 4 원이어도", "단위: 100 원이라면",
                     "1,000 원이라는말", "1,000 원이어도서", "단원 3 원일 경우", "문제 4 원인 경우",
                     "수학 2 원이라고 부른다", "단위: 1,000 원인 경우"):
            with self.subTest(text=text):
                self.assertNotIn(rule, self.notation(text + "  끝."))

    @staticmethod
    def row_table(*rows):
        trs = "".join("<hp:tr>" + "".join(cell(r, c, v) for c, v in enumerate(row)) + "</hp:tr>"
                      for r, row in enumerate(rows))
        return p("", table(len(rows), len(rows[0]), trs))

    def test_end_mark_six_documents(self):
        intro = p("수신  전체") + p("제목  안내")
        sender, issue = p("한빛초등학교장"), p("시행  한빛초-123")
        signed = p("신청하시기 바랍니다.  끝.") + sender
        cases = [
            ("end2", p("신청하세요.  끝.") + sender + issue, 0),
            ("endtable", p("다음과 같이 안내합니다.") + self.row_table(["별첨 1부.  끝."]), 0),
            ("footer", signed + p("수신자  관내 초등학교장, 중학교장") + issue, 0),
            ("footer2", signed + p("주무관  김하늘    교장  이한빛") + issue, 0),
            ("footertbl", signed + self.row_table(["시행", "한빛초-123", "접수", "2026. 12. 6."]), 0),
            ("body", p("장소  본관 2층 복도 끝.") + p("접수 기간  2026. 12. 1. ~ 12. 6."), 1),
        ]
        for name, body, expected in cases:
            with self.subTest(name=name):
                make_hwpx(self.path, [intro + body])
                data = self.result("check", "--rule", "END_MARK_MISSING")
                self.assertTrue(data["looks_like_gonmun"])
                self.assertEqual(data["summary"]["total"], expected)

    def test_end_mark_v150_approval_table(self):
        intro = p("수신  각급 학교장") + p("제목  운영 계획 안내") + p("붙임  운영 계획 1부.  끝.") + p("한국고등학교장")
        for row in (["담당자", "김민지", "(서명)", "과장", "이윤호", "(서명)"],
                    ["교사", "홍길동", "(인)", "교감", "박진희", "(인)"], ["주무관", "김민지", "2026. 12. 4."]):
            with self.subTest(row=row):
                make_hwpx(self.path, [intro + self.row_table(row)])
                for args in ((), ("--strict",)):
                    data = self.result("check", "--rule", "END_MARK_MISSING", *args)
                    self.assertEqual(data["summary"]["total"], 0)

    def test_end_mark_v150_trailers(self):
        rule = "END_MARK_MISSING"
        for line in ("사서 홍길동", "관장 (인)", "연구사 ○○○", "접수"):
            with self.subTest(line=line):
                self.assertIn(rule, self.notation("안내합니다.  끝.", line))
        for line in ("주무관 이수", "교사 김하늘  전결 12/3", "교감 선우민지", "교장 홍길동  2026. 3. 4.",
                     "전화 신청 기간  2026. 12. 1. ~ 12. 7.", "담당 업무  참가 신청서 취합 및 실적 보고",
                     "수신자 선정 기준  관내 초등학교 중 신청 학교", "전화 상담 시간  09:00 ~ 17:00",
                     "담당자 역할  서류 검토", "수신처 지정 절차  담당 부서 협의"):
            with self.subTest(line=line):
                self.assertNotIn(rule, self.notation("집결 장소  본관 복도 끝.", line, "시행 운영과-12"))
                self.assertIn(rule, self.notation("안내합니다.", line, "시행 운영과-12"))

    def test_end_mark_v150_job_tables(self):
        intro = p("수신  각 학교장") + p("제목  안내") + p("집결 장소  본관 2층 복도 끝.")
        for cells, expected in ((["사서", "공무직"], 1), (["사서", "임시직"], 1), (["연구사", "전일제"], 1),
                                (["사서", "채용 일정"], 1), (["사서", "자격 기준"], 1),
                                (["사서", "정규직", "2명", "자료 정리"], 1), (["연구사", "정규직", "1명"], 1),
                                (["사서", "계약직"], 1), (["관장", "무기계약직"], 1), (["연구사", "기간제"], 1),
                                (["교사", "정규직", "2명"], 0), (["주무관", "김하늘", "자료 정리"], 0),
                                (["사서", "김하늘", "2명"], 1), (["사서", "김하늘", "자료 정리"], 1),
                                (["사서", "김하늘", "관장", "홍길동"], 1),
                                (["사서", "김하늘"], 1), (["관장", "(인)"], 1), (["주무관", "김하늘"], 0)):
            with self.subTest(cells=cells):
                make_hwpx(self.path, [intro + self.row_table(cells)])
                for args in ((), ("--strict",)):
                    data = self.result("check", "--rule", "END_MARK_MISSING", *args)
                    self.assertEqual(data["summary"]["total"], expected)

    def test_end_mark_recipient_and_approval_lines(self):
        rule = "END_MARK_MISSING"
        trailer = ("발신 명의  한빛교육지원청교육장", "수신처", "관내 초등학교, 중학교", "각 교육지원청",
                   "주무관 홍길동  교감 김철수  교장 이영희", "기안 김하늘  검토 김바다  협조 홍해빛",
                   "결재 이한빛  전결 박도담  대결 김민수", "시행 (2026. 12. 6.)", "접수: 교육과-12",
                   "주소 서울시", "전화 02-123-4567", "팩스 02-123-4568", "E-mail: a@example.org",
                   "홈페이지 https://example.org", "공개 구분  부분공개")
        self.assertNotIn(rule, self.notation("신청하세요.  끝.", *trailer))
        self.assertIn(rule, self.notation("신청하세요.", *trailer))
        for line in trailer[4:] + ("접수 (2026. 12. 6.(일))", "대결 김한빛", "협조 이한빛", "전결 박도담"):
            with self.subTest(line=line):
                self.assertNotIn(rule, self.notation("신청하세요.  끝.", line))
        for line in ("시행 일정  2026. 12. 1.", "접수 기간 (2026. 12. 6.)", "시행 계획", "접수 방법: 방문",
                     "접수 2026-12-01 ~ 2026-12-31", "시행", "접수"):
            with self.subTest(line=line):
                self.assertIn(rule, self.notation("장소  복도 끝.", line, *trailer))

    def test_end_mark_mixed_table_rows(self):
        intro = p("수신  전체") + p("제목  안내") + p("장소  복도 끝.")
        footer = (["기안", "홍길동", "전결", "김철수"], ["시 행", "행정과-5", "접 수", "2026. 3. 2."],
                  ["전화", "02-123-4567", "공개구분", "공개"])
        for label, expected in (("수신처", 0), ("시행 일정", 1), ("접수 기간", 1)):
            with self.subTest(label=label):
                make_hwpx(self.path, [intro + self.row_table([label, "가", "나", "다"], *footer)])
                self.assertEqual(self.result("check", "--rule", "END_MARK_MISSING")["summary"]["total"], expected)

    def test_end_mark_table_headers_and_values(self):
        intro = p("수신  전체") + p("제목  안내")
        end = p("신청하세요.  끝.")
        for body in (self.row_table(["전화", "02-123-4567  끝."]),
                     end + self.row_table(["주무관", "교감", "교장"], ["홍길동", "김철수", "이영희"]),
                     end + self.row_table(["시행", "접수"], ["한빛초-123", "2026. 12. 6."]),
                     end + self.row_table(["수신처", "총무과, 교육과"], ["", "기획과, 운영과"])):
            with self.subTest(body=body):
                make_hwpx(self.path, [intro + body])
                self.assertEqual(self.result("check", "--rule", "END_MARK_MISSING")["summary"]["total"], 0)

    def test_end_mark_before_trailer(self):
        rule = "END_MARK_MISSING"
        self.assertNotIn(rule, self.notation("신청하세요.  끝.", "한빛초등학교장", "시행  한빛초-123"))
        trailer = ("", "○○시장", "기안자 김담당", "검토자 이과장", "결재 박시장", "시행 총무과-1",
                   "접수  행정과-2", "우 12345 서울시", "주소: 서울시", "전화 02-123-4567",
                   "전자우편 test@example.com", "")
        self.assertNotIn(rule, self.notation("신청하세요.  끝.", *trailer))
        self.assertIn(rule, self.notation("신청하세요.", *trailer))
        for line in ("신청서를 제출하시기 바랍니다.", "접수 방법을 확인하세요.", "시행 계획을 제출합니다."):
            self.assertIn(rule, self.notation("장소: 복도 끝.", line, *trailer))

    def test_end_mark_in_last_body_table(self):
        intro = p("수신  전체") + p("제목  안내") + p("다음과 같이 안내합니다.")
        tbl = self.one_cell("별첨 1부.  끝.")
        for body, expected in ((p("", tbl), 0), (p("", tbl) + p("한빛초등학교장"), 0),
                               (p("신청서를 제출하세요.", tbl), 1), (p("", tbl) + p("계속됩니다."), 1),
                               (p("", self.ctrl("footNote", p("", tbl))), 1),
                               (p("", self.ctrl("footer", p("끝."))), 1)):
            with self.subTest(body=body):
                make_hwpx(self.path, [intro + body])
                self.assertEqual(self.result("check", "--rule", "END_MARK_MISSING")["summary"]["total"], expected)

    def test_end_and_attachment(self):
        self.assertIn("END_MARK_MISSING", self.notation("장소: 복도 끝.", "신청서를 제출하세요."))
        self.assertFalse(self.notation("장소: 복도 끝.", "제출하세요.  끝.", ""))
        self.assertFalse(self.notation("이하 빈칸"))
        self.assertIn("BUNIM_SINGLE_NUMBER", self.notation("붙임  1. 2026. 2. 3. 회의록 1부.  끝."))
        self.assertFalse(self.notation("붙임  1. 2026. 2. 3. 회의록 1부.", "  2. 서식 1부.  끝."))

    def test_csv_leading_controls(self):
        make_hwpx(self.path, [p("", self.one_cell(" =1+1"))])
        name = self.result("tables", "--csv-dir", str(self.folder))["csv_files"][0]
        for skip in (False, True):
            with open(name, encoding="utf-8-sig") as fh:
                self.assertEqual(next(csv.reader(fh, skipinitialspace=skip)), ["' =1+1"])
        for value in (" \t@x", "\ufeff+1+1", "\x01 -1+1", "\u00a0=1"):
            self.assertEqual(hwpx_read.csv_safe(value), "'" + value)

    def test_rule_filter(self):
        self.notation("오후 3시", "붙임  1. 신청서 1부.")
        for code in ("TIME_AMPM", "BUNIM_SINGLE_NUMBER", "END_MARK_MISSING"):
            self.assertEqual(self.result("check", "--rule", code)["summary"]["by_rule"], {code: 1})
        self.assertEqual(self.result("check", "--rule", "TYPO", status=1)["error"], "bad_rule")

    def test_output_usage(self):
        make_hwpx(self.path, [p("", self.one_cell("값"))])
        for cmd, option, arg in (("preview", "-o", str(self.folder)), ("tables", "--csv-dir", self.path),
                                 ("tables", "--table", "2")):
            self.result(cmd, option, arg, status=1)
            self.assertEqual(run_cli(cmd, self.path, option, arg)[0], 1)

    def test_text_offset(self):
        make_hwpx(self.path, [p("가" * 20500 + "마지막 문장")])
        self.assertIn("--start-char", run_cli("info", self.path)[1])
        whole = run_cli("text", self.path)[1]
        first = run_cli("text", self.path, "--max-chars", "100")[1]
        self.assertIn("--start-char 100", first)
        rest = run_cli("text", self.path, "--start-char", "100")[1]
        self.assertEqual(first.split("\n\n…")[0] + rest, whole)
        data = self.result("text", "--max-chars", "100")
        self.assertIn("--max-chars", data["warnings"][0])
        self.assertIn("마지막 문장", data["sections"][0]["blocks"][0]["text"])
        self.result("text", "--start-char", "1", status=1)

    def test_bad_cli_arguments(self):
        make_hwpx(self.path, [p("본문")])
        for spec in ("9", "0", "3-1", "²", "", "-2", "1,,2", "1-0", "1,2", "9" * 5000):
            self.assertEqual(self.result("text", "--sections", spec, status=1)["error"], "bad_sections")
        for cmd, option in (("text", "--max-chars"), ("text", "--start-char"), ("check", "--max-items"),
                            ("structure", "--max-items"), ("tables", "--table")):
            self.result(cmd, option, "-1", status=1)
        self.result("info", "--bad", status=1)
        self.assertEqual(run_cli("info", self.path, "--bad")[0], 1)

    def test_repeat_counts(self):
        self.assertEqual(self.notation("오후 3시 시작, 다음 날 오후 3시 종료.  끝."), {"TIME_AMPM": 2})
        data = self.result("check", "--max-items", "1")
        self.assertEqual(data["summary"]["total"], 2)
        self.assertEqual(len(data["findings"]), 1)
        self.assertTrue(data["truncated"])
        self.assertFalse(self.notation("15:00 시작, 다음 날 15:00 종료.  끝."))
        cap = "<hp:caption><hp:subList>" + p("오후 3시 통계") + "</hp:subList></hp:caption>"
        make_hwpx(self.path, [p("", "<hp:pic>" + cap + "</hp:pic>")])
        self.assertEqual(self.result("check")["summary"]["by_rule"], {"TIME_AMPM": 1})

    def test_severity_guidance(self):
        make_hwpx(self.path, [p("오후 3시") + p("담당자 ○○○")])
        for options, level in (([], "warning"), (["--strict"], "error")):
            items = self.result("check", *options)["findings"]
            self.assertEqual({x["rule"]: x["severity"] for x in items},
                             {"TIME_AMPM": level, "PLACEHOLDER_LEFT": "warning"})
        for name in ("SKILL.md", "references/analysis-playbook.md", "references/gonmun-rules.md"):
            guide = (Path(SCRIPTS).parent / name).read_text(encoding="utf-8")
            self.assertIn("PLACEHOLDER_LEFT", guide)
            self.assertIn("--strict", guide)

    def test_discovery_guidance(self):
        guide = (Path(SCRIPTS).parent / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("-mmin", guide)
        self.assertNotIn("find / ", guide)
        self.assertIn("/mnt/user-data/uploads", guide)
        self.assertIn("find .", guide)

    def test_reader_json_and_limit_guidance(self):
        root = Path(SCRIPTS).parent
        guide = (root / "SKILL.md").read_text(encoding="utf-8")
        playbook = (root / "references/analysis-playbook.md").read_text(encoding="utf-8")
        self.assertRegex(guide, r"META-INF/manifest\.xml.*1 MiB")
        for path in Path(SCRIPTS).glob("*.py"):
            codes = re.findall(r'(?:HwpxError|UsageError|fail)\(\s*"([a-z_]+)"', path.read_text(encoding="utf-8"))
            for code in set(codes):
                self.assertIn(f"`{code}`", guide)
        for key in ("other_textboxes", "nested_tables", "other_tables", "merged_cells", "--start-char"):
            self.assertIn(key, guide)
            self.assertIn(key, playbook)
        for limit in (hwpx_core.MAX_XML_TAGS, hwpx_core.MAX_TOTAL_XML_TAGS, hwpx_core.MAX_GRID_CELLS,
                      hwpx_core.MAX_FILL_CHARS):
            self.assertIn(f"{limit:,}", guide)
        for limit in (hwpx_preview.MAX_IMAGE_BYTES, hwpx_preview.MAX_TOTAL_IMAGE_BYTES,
                      hwpx_preview.MAX_REPEAT_BYTES, hwpx_preview.MAX_HTML_BYTES):
            self.assertIn(f"{limit // (1024 * 1024)} MiB", guide)


class Fixtures(unittest.TestCase):
    """jkf87/hwpx-skill(MIT)의 실제 한컴 문서 샘플."""

    @classmethod
    def setUpClass(cls):
        cls.docs = {n: hwpx_core.load(fixture(f"{n}-reference.hwpx"))
                    for n in ("bodojaryo", "gyehoek", "problem-answer", "research-school-plan")}

    def test_counts(self):
        expect = {  # (섹션, 표, 글상자, 그림)
            "bodojaryo": (1, 5, 0, 6),
            "gyehoek": (1, 24, 2, 3),
            "problem-answer": (1, 12, 0, 0),
            "research-school-plan": (28, 8, 24, 18),
        }
        for name, (secs, tbls, tbs, imgs) in expect.items():
            d = self.docs[name]
            self.assertEqual(d.declared_sections, secs, name)
            self.assertEqual(d.warnings, [], name)
            self.assertEqual((len(d.sections), len(d.tables), len(d.textboxes), len(d.images)),
                             (secs, tbls, tbs, imgs), name)

    def test_bodojaryo_text_and_merged_table(self):
        d = self.docs["bodojaryo"]
        body = "\n".join(p.text for p in d.body_paragraphs())
        self.assertIn("국토교통부(장관 김윤덕)는 6월 24일 오후 서울(중구)에서", body)
        t = d.tables[3]
        self.assertEqual(t.grid()[0][:3], ["담당 부서", "철도국", "책임자"])
        self.assertEqual(t.merge_map()[2][:3], ["up", "up", "up"])
        self.assertEqual(t.grid()[2][4], "박동준")

    def test_research_plan_section_order(self):
        d = self.docs["research-school-plan"]
        self.assertEqual([s["name"] for s in d.sections][:3],
                         ["Contents/section0.xml", "Contents/section1.xml", "Contents/section2.xml"])
        self.assertEqual(d.sections[10]["name"], "Contents/section10.xml")
        self.assertEqual(sum(1 for f in d.fields if f["type"] == "HYPERLINK"), 3)

    def test_preview_text_is_covered(self):
        """한컴이 저장한 미리보기 텍스트의 글자가 추출 본문에 빠짐없이 들어 있는지(교차 검증)."""
        import re
        for name, d in self.docs.items():
            extracted = re.sub(r"\s", "", "".join(p.text for p in d.paragraphs))
            preview_tokens = [re.sub(r"\s", "", tok) for tok in re.split(r"[<>\n]", d.preview_text)]
            preview_tokens = [tok for tok in preview_tokens if len(tok) >= 4]
            missing = [tok for tok in preview_tokens if tok not in extracted]
            self.assertLessEqual(len(missing), max(1, len(preview_tokens) // 20), f"{name}: {missing[:5]}")

    def test_worksheet_placeholders(self):
        data = hwpx_analyze.structure(self.docs["problem-answer"])
        self.assertEqual(data["summary"]["placeholders"].get("괄호 빈칸"), 6)

    def test_gyehoek_is_report_not_gonmun(self):
        data = hwpx_analyze.check(self.docs["gyehoek"])
        self.assertFalse(data["looks_like_gonmun"])
        self.assertEqual(data["summary"]["error"], 0)
        self.assertGreater(data["summary"]["by_rule"].get("DATE_2DIGIT_YEAR", 0), 10)


class Cli(unittest.TestCase):
    def test_every_command_md_and_json(self):
        path = fixture("bodojaryo-reference.hwpx")
        for cmd in ("info", "text", "tables", "structure", "check"):
            code, out = run_cli(cmd, path)
            self.assertEqual(code, 0, cmd)
            self.assertTrue(out.startswith("# "), cmd)
            code, out = run_cli(cmd, path, "--format", "json")
            self.assertEqual(code, 0, cmd)
            json.loads(out)

    def test_text_sections_and_max_chars(self):
        path = fixture("research-school-plan-reference.hwpx")
        _, out = run_cli("text", path, "--sections", "3")
        self.assertIn("## 섹션 3", out)
        self.assertNotIn("## 섹션 4", out)
        _, out = run_cli("text", path, "--max-chars", "500")
        self.assertIn("이하 생략", out)

    def test_text_no_tables(self):
        _, out = run_cli("text", fixture("bodojaryo-reference.hwpx"), "--no-tables")
        self.assertIn("[표 4]", out)
        self.assertNotIn("| --- |", out)

    def test_tables_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out = run_cli("tables", fixture("bodojaryo-reference.hwpx"), "--table", "4",
                                "--csv-dir", tmp, "--fill-merged")
            self.assertEqual(code, 0)
            files = os.listdir(tmp)
            self.assertEqual(files, ["bodojaryo-reference_표4.csv"])
            with open(os.path.join(tmp, files[0]), encoding="utf-8-sig") as fh:
                rows = list(csv.reader(fh))
            self.assertEqual(rows[2][0], "")  # 병합 원본 칸이 비어 있으므로 채워도 빈 값
            self.assertEqual(rows[2][1], "철도정책과")

    def test_csv_formula_cells_are_neutralised(self):
        self.assertEqual(hwpx_read.csv_safe("=HYPERLINK(1)"), "'=HYPERLINK(1)")
        self.assertEqual(hwpx_read.csv_safe("+1+1"), "'+1+1")
        self.assertEqual(hwpx_read.csv_safe("- 하위 항목"), "'- 하위 항목")
        self.assertEqual(hwpx_read.csv_safe("-1,200"), "-1,200")
        for keep in ("-", "-3.5%", "+5"):
            self.assertEqual(hwpx_read.csv_safe(keep), keep)
        self.assertEqual(hwpx_read.csv_safe("홍길동"), "홍길동")

    def test_bad_sections_is_usage_error(self):
        code, out = run_cli("text", fixture("gyehoek-reference.hwpx"), "--sections", "abc")
        self.assertEqual(code, 1)
        self.assertIn("bad_sections", out)

    def test_tables_in_notes_and_textboxes_are_listed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "notes.hwpx")
            foot_table = table(1, 1, "<hp:tr>" + cell(0, 0, "각주표") + "</hp:tr>")
            note = ('<hp:ctrl><hp:footNote number="1"><hp:subList>' + p("", foot_table)
                    + "</hp:subList></hp:footNote></hp:ctrl>")
            make_hwpx(path, [p("본문", note)])
            code, out = run_cli("text", path)
            self.assertIn("각주표", out)
            code, out = run_cli("text", path, "--format", "json")
            self.assertEqual(len(json.loads(out)["other_tables"]), 1)

    def test_tables_bad_number(self):
        code, out = run_cli("tables", fixture("bodojaryo-reference.hwpx"), "--table", "99")
        self.assertEqual(code, 1)
        self.assertIn("1~5", out)


class Preview(unittest.TestCase):
    def test_fixtures_render(self):
        expected = {"bodojaryo-reference.hwpx": (5, 6), "gyehoek-reference.hwpx": (24, 3),
                    "problem-answer-reference.hwpx": (12, 0), "research-school-plan-reference.hwpx": (8, 18)}
        for name, (tables, images) in expected.items():
            html_text, st = hwpx_preview.render(fixture(name))
            self.assertEqual(st["tables"], tables, name)
            self.assertEqual(st["images"] + st["images_skipped"], images, name)
            self.assertNotIn("<script", html_text.lower(), name)
            self.assertTrue(html_text.startswith("<!DOCTYPE html>"), name)
        html_text, _ = hwpx_preview.render(fixture("bodojaryo-reference.hwpx"))
        self.assertIn("철도의 날", html_text)
        self.assertIn('rowspan="', html_text)
        self.assertIn("data:image/", html_text)

    def test_editor_like_frame(self):
        """경고처럼 보이던 상단 띠 대신 제목줄·상태줄을 쓰고, 파일명·경로를 화면에 넣지 않는다."""
        name = "bodojaryo-reference.hwpx"
        html_text, st = hwpx_preview.render(fixture(name))
        self.assertNotIn('class="bar"', html_text)
        self.assertEqual(html_text.count('<header class="top">'), 1)
        status = html_text[html_text.index('<footer class="status">'):]
        self.assertIn("근사치", status)
        self.assertIn(f"{st['pages']}쪽", status)
        self.assertIn(f"표 {st['tables']}", status)
        body = html_text[html_text.index("<body>"):]
        self.assertNotIn(name, body)
        self.assertNotIn(os.path.dirname(fixture(name)), html_text)
        self.assertIn("--w:", html_text)

    def test_no_images_option(self):
        html_text, st = hwpx_preview.render(fixture("bodojaryo-reference.hwpx"), images=False)
        self.assertEqual(st["images"], 0)
        self.assertNotIn("data:image/", html_text)

    def test_escapes_document_text_and_page_breaks(self):
        body = (p("", SEC_PR) + p("&lt;script&gt;alert(1)&lt;/script&gt; &amp; \"따옴표\"")
                + '<hp:p paraPrIDRef="0" pageBreak="1"><hp:run charPrIDRef="0"><hp:t>둘째 쪽</hp:t></hp:run></hp:p>')
        bad_header = HEADER_XML.replace('textColor="#000000"', 'textColor="red;background:url(x)"').replace(
            'face="맑은 고딕"', 'face="x&quot;;}body{display:none}"')
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "escape.hwpx")
            make_hwpx(path, [body], header=bad_header)
            html_text, st = hwpx_preview.render(path)
        self.assertNotIn("<script>alert", html_text)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html_text)
        self.assertNotIn("url(x)", html_text)
        self.assertNotIn("body{display", html_text)
        # style 속성 값 안에는 큰따옴표가 없어야 한다(속성이 중간에 끊기지 않도록)
        for value in re.findall(r'style="([^"]*)"', html_text):
            self.assertNotIn("'';", value)
        self.assertIn("font-family:'x", html_text)
        self.assertEqual(st["pages"], 2)

    def test_cli_preview_writes_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_path = os.path.join(tmp, "sub", "미리보기.html")
            code, out = run_cli("preview", fixture("problem-answer-reference.hwpx"), "-o", out_path,
                                "--format", "json")
            self.assertEqual(code, 0)
            result = json.loads(out)
            self.assertTrue(result["ok"])
            self.assertTrue(os.path.isfile(out_path))
            code, out = run_cli("preview", fixture("problem-answer-reference.hwpx"), "-o", out_path)
            self.assertTrue(out.startswith("# 미리보기 저장"))


if __name__ == "__main__":
    unittest.main()
