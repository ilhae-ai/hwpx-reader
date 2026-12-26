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
import sys
import tempfile
import unittest
import zipfile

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
