"""hwpx-writer(양식 채우기) 테스트.

실행: python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "skill", "hwpx-writer", "scripts"))
sys.path.insert(0, os.path.join(ROOT, "skill", "hwpx-reader", "scripts"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hwpx_core  # noqa: E402
import hwpx_fill  # noqa: E402
from test_hwpx_read import HEADER_XML, NS, cell, fixture, make_hwpx, p, table  # noqa: E402

FIELD_P = ('<hp:p paraPrIDRef="0"><hp:run charPrIDRef="0"><hp:t>신청인: </hp:t>'
           '<hp:ctrl><hp:fieldBegin id="7" type="CLICK_HERE" name="신청인"/></hp:ctrl>'
           '<hp:t>여기에 이름 입력</hp:t>'
           '<hp:ctrl><hp:fieldEnd beginIDRef="7"/></hp:ctrl><hp:t> 님</hp:t></hp:run>'
           '<hp:linesegarray><hp:lineseg textpos="0"/></hp:linesegarray></hp:p>')
SPLIT_P = ('<hp:p paraPrIDRef="0"><hp:run charPrIDRef="1"><hp:t>담당: ○</hp:t></hp:run>'
           '<hp:run charPrIDRef="2"><hp:t>○○ 주무관</hp:t></hp:run>'
           '<hp:linesegarray><hp:lineseg textpos="0"/></hp:linesegarray></hp:p>')
FORM_BODY = (
    p("신청서")
    + p("", table(3, 4,
                  "<hp:tr>" + cell(0, 0, "성명") + cell(0, 1, "") + cell(0, 2, "소속") + cell(0, 3, "", name="소속값") + "</hp:tr>"
                  + "<hp:tr>" + cell(1, 0, "연락처") + cell(1, 1, "", colspan=3) + "</hp:tr>"
                  + "<hp:tr>" + cell(2, 0, "비고") + cell(2, 1, "기존 내용", colspan=2)
                  + cell(2, 3, "", inner='<hp:pic><hc:img binaryItemIDRef="image1"/></hp:pic>') + "</hp:tr>"))
    + FIELD_P
    + SPLIT_P
    + p("동의 여부 □ 예 □ 아니오")
    + p("", table(1, 2, "<hp:tr>" + cell(0, 0, "성명") + cell(0, 1, "") + "</hp:tr>"))
    + p("변하지 않는 문단", '<hp:ctrl><hp:colPr/></hp:ctrl>')
)


def run_fill(*argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = hwpx_fill.main(list(argv))
    return code, buf.getvalue()


class Fill(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = os.path.join(self.tmp.name, "양식.hwpx")
        make_hwpx(self.src, [FORM_BODY, p("둘째 섹션 ○○○")])
        with open(self.src, "rb") as fh:
            self.src_bytes = fh.read()

    def tearDown(self):
        self.tmp.cleanup()

    def fill(self, items, *extra):
        values = os.path.join(self.tmp.name, "values.json")
        with open(values, "w", encoding="utf-8") as fh:
            json.dump(items, fh, ensure_ascii=False)
        out = os.path.join(self.tmp.name, "결과.hwpx")
        if os.path.exists(out):
            os.remove(out)
        code, text = run_fill("fill", self.src, "--values", values, "-o", out, "--format", "json", *extra)
        return code, json.loads(text), out

    def test_fill_targets_and_reopen(self):
        code, rep, out = self.fill([
            {"label": "성명", "table": 1, "value": "홍길동"},
            {"cell": "표 1 (2,2)", "value": "010-0000-0000\n(내선 123)"},
            {"name": "소속값", "value": "행정과"},
            {"name": "신청인", "value": "김일해"},
            {"find": "○○○", "value": "박주무"},
            {"find": "□ 예", "value": "■ 예"},
            {"find": "○○○", "value": "둘째", "all": True},
        ])
        self.assertEqual(code, 0, rep)
        self.assertTrue(rep["ok"])
        doc = hwpx_core.load(out)
        grid = doc.tables[0].grid()
        self.assertEqual(grid[0][1], "홍길동")
        self.assertEqual(grid[0][3], "행정과")
        self.assertEqual(grid[1][1], "010-0000-0000\n(내선 123)")
        texts = [x.text for x in doc.paragraphs]
        self.assertIn("신청인: 김일해 님", texts)
        self.assertIn("담당: 박주무 주무관", texts)
        self.assertIn("동의 여부 ■ 예 □ 아니오", texts)
        self.assertIn("둘째 섹션 둘째", texts)
        self.assertEqual(rep["check"]["values_missing"], [])
        # 원본은 그대로
        with open(self.src, "rb") as fh:
            self.assertEqual(fh.read(), self.src_bytes)

    def test_package_layout_and_untouched_parts(self):
        code, rep, out = self.fill([{"label": "성명", "table": 2, "value": "홍길동"}])
        self.assertEqual(code, 0, rep)
        with zipfile.ZipFile(self.src) as a, zipfile.ZipFile(out) as b:
            self.assertEqual([i.filename for i in a.infolist()], [i.filename for i in b.infolist()])
            first = b.infolist()[0]
            self.assertEqual((first.filename, first.compress_type), ("mimetype", zipfile.ZIP_STORED))
            for name in a.namelist():
                if name != "Contents/section0.xml":
                    self.assertEqual(a.read(name), b.read(name), name)
            new = b.read("Contents/section0.xml").decode()
        self.assertTrue(new.startswith('<?xml version="1.0" encoding="UTF-8"?><hs:sec xmlns:hp='))
        self.assertNotIn("ns0:", new)
        # 손대지 않은 문단의 줄 배치 캐시는 남고, 고친 문단 것만 지워진다
        self.assertEqual(new.count("linesegarray"), 4)  # FIELD_P, SPLIT_P 각각 여닫기

    def test_failures_do_not_save(self):
        code, rep, out = self.fill([
            {"label": "성명", "value": "두 표에 있음"},
            {"cell": "표 1 (3,2)", "value": "x"},
            {"cell": "표 1 (3,4)", "value": "x"},
            {"cell": "표 1 (2,3)", "value": "병합으로 가려진 칸"},
            {"find": "없는 글자", "value": "x"},
            {"label": "성명", "table": 1, "value": "정상"},
        ])
        self.assertEqual(code, 1)
        errors = [r.get("error") for r in rep["results"]]
        self.assertEqual(errors, ["ambiguous", "not_empty", "has_objects", "not_found", "not_found", None])
        self.assertIsNone(rep["saved"])
        self.assertFalse(os.path.exists(out))

    def test_partial_and_overwrite(self):
        code, rep, out = self.fill([
            {"cell": "표 1 (3,2)", "value": "새 내용", "overwrite": True},
            {"find": "없는 글자", "value": "x"},
        ], "--partial")
        self.assertEqual(code, 0)
        self.assertEqual(rep["results"][0]["before"], "기존 내용")
        self.assertEqual(hwpx_core.load(out).tables[0].grid()[2][1], "새 내용")

    def test_refuses_to_overwrite_source(self):
        values = os.path.join(self.tmp.name, "v.json")
        with open(values, "w", encoding="utf-8") as fh:
            json.dump([], fh)
        code, _ = run_fill("fill", self.src, "--values", values, "-o", self.src)
        self.assertEqual(code, 1)

    def test_bad_target_types_are_reported(self):
        code, rep, out = self.fill([
            {"cell": 5, "value": "x"},
            {"label": ["성명"], "value": "x"},
            {"label": "성명", "table": "1", "value": "x"},
            {"cell": "표 1 (3,2)", "value": "x", "overwrite": "false"},
            {"find": "○○○", "value": "x", "all": "true"},
        ])
        self.assertEqual(code, 1)
        self.assertEqual([r.get("error") for r in rep["results"]],
                         ["bad_target", "bad_target", "bad_target", "bad_value", "bad_value"])
        self.assertFalse(os.path.exists(out))

    def test_same_file_through_link_is_refused(self):
        values = os.path.join(self.tmp.name, "v.json")
        with open(values, "w", encoding="utf-8") as fh:
            json.dump([{"find": "○○○", "value": "x"}], fh)
        link = os.path.join(self.tmp.name, "다른이름.hwpx")
        os.symlink(self.src, link)
        code, _ = run_fill("fill", self.src, "--values", values, "-o", link)
        self.assertEqual(code, 1)
        with open(self.src, "rb") as fh:
            self.assertEqual(fh.read(), self.src_bytes)

    def test_saved_file_has_normal_permissions(self):
        code, rep, out = self.fill([{"find": "○○○", "value": "x"}])
        self.assertEqual(code, 0)
        umask = os.umask(0)
        os.umask(umask)
        self.assertEqual(os.stat(out).st_mode & 0o777, 0o666 & ~umask)

    def test_find_does_not_cross_line_break(self):
        hp = "http://www.hancom.co.kr/hwpml/2011/paragraph"
        para = ET.fromstring(f'<hp:p xmlns:hp="{hp}"><hp:run><hp:t>성명<hp:lineBreak/>홍길동 님</hp:t></hp:run></hp:p>')
        self.assertEqual(hwpx_fill.replace_in_paragraph(para, "성명홍길동", "김철수", True), 0)
        self.assertEqual(hwpx_fill.replace_in_paragraph(para, "홍길동", "김철수", True), 1)
        t = para.find(".//{%s}t" % hp)
        self.assertEqual((t.text, t[0].tail), ("성명", "김철수 님"))

    def test_nth_picks_one_of_repeated_placeholders(self):
        body = p("1반 (    )번 이름 (    )") + p("2반 (    )번")
        src = os.path.join(self.tmp.name, "반복.hwpx")
        make_hwpx(src, [body])
        code, text = run_fill("slots", src, "--format", "json")
        marks = [m for m in json.loads(text)["placeholders"] if m["text"] == "(    )"]
        self.assertEqual([m["fill"].get("nth") for m in marks], [1, 2, 3])
        values = os.path.join(self.tmp.name, "v.json")
        with open(values, "w", encoding="utf-8") as fh:
            json.dump([{"find": "(    )", "nth": 2, "value": "홍길동"}, {"find": "(    )", "nth": 3, "value": "7"}], fh)
        out = os.path.join(self.tmp.name, "o.hwpx")
        code, _ = run_fill("fill", src, "--values", values, "-o", out)
        self.assertEqual(code, 0)
        texts = [x.text for x in hwpx_core.load(out).paragraphs if x.text]
        self.assertEqual(texts, ["1반 (    )번 이름 홍길동", "2반 7번"])
        with open(values, "w", encoding="utf-8") as fh:
            json.dump([{"find": "(    )", "nth": 9, "value": "x"}, {"find": "(    )", "nth": 1, "all": True, "value": "x"}], fh)
        code, text = run_fill("fill", src, "--values", values, "-o", out, "--format", "json")
        self.assertEqual([r.get("error") for r in json.loads(text)["results"]], ["not_found", "bad_value"])

    def test_slots_hides_bullets_and_partial_marks(self):
        src = os.path.join(self.tmp.name, "글머리.hwpx")
        make_hwpx(src, [p("□ 추진 배경") + p("동의 여부 □ 예 □ 아니오") + p("성명 ○○○") + p("부서 ○○")])
        code, text = run_fill("slots", src, "--format", "json")
        marks = [(m["text"], m["fill"].get("nth")) for m in json.loads(text)["placeholders"]]
        self.assertEqual(marks, [("□", 2), ("□", 3), ("○○○", None), ("○○", 2)])
        values = os.path.join(self.tmp.name, "v.json")
        with open(values, "w", encoding="utf-8") as fh:
            json.dump([{"find": "○○○", "value": "홍길동"}, {"find": "○○", "nth": 2, "value": "행정과"}], fh)
        out = os.path.join(self.tmp.name, "o.hwpx")
        self.assertEqual(run_fill("fill", src, "--values", values, "-o", out)[0], 0)
        texts = [x.text for x in hwpx_core.load(out).paragraphs if x.text]
        self.assertEqual(texts[-2:], ["성명 홍길동", "부서 행정과"])

    def test_label_with_superscript(self):
        header = HEADER_XML.replace("</hh:charProperties>",
                                    '<hh:charPr id="1" height="1000"><hh:supscript/></hh:charPr></hh:charProperties>')
        label = ('<hp:tc><hp:subList><hp:p paraPrIDRef="0"><hp:run charPrIDRef="0"><hp:t>면적(m</hp:t></hp:run>'
                 '<hp:run charPrIDRef="1"><hp:t>2</hp:t></hp:run><hp:run charPrIDRef="0"><hp:t>)</hp:t></hp:run>'
                 '</hp:p></hp:subList><hp:cellAddr colAddr="0" rowAddr="0"/><hp:cellSpan colSpan="1" rowSpan="1"/></hp:tc>')
        src = os.path.join(self.tmp.name, "면적.hwpx")
        make_hwpx(src, [p("", table(1, 2, "<hp:tr>" + label + cell(0, 1, "") + "</hp:tr>"))], header=header)
        self.src = src
        code, rep, out = self.fill([{"label": "면적(m2)", "value": "100"}])
        self.assertEqual(code, 0, rep)

    def test_slots_lists_ready_to_use_targets(self):
        code, text = run_fill("slots", self.src, "--format", "json")
        self.assertEqual(code, 0)
        slots = json.loads(text)
        cells = [c["fill"]["cell"] for c in slots["empty_cells"]]
        self.assertIn("표 1 (1,2)", cells)
        self.assertIn("신청인", [f["name"] for f in slots["click_fields"]])
        self.assertIn("○○○", [m["text"] for m in slots["placeholders"]])


class Fixtures(unittest.TestCase):
    def test_roundtrip_is_lossless(self):
        for name in ("bodojaryo-reference.hwpx", "gyehoek-reference.hwpx",
                     "problem-answer-reference.hwpx", "research-school-plan-reference.hwpx"):
            path = fixture(name)
            ed = hwpx_fill.Editor(path, hwpx_core.load(path))
            self.assertTrue(ed.tables_match, name)
            for sec in ed.names:
                self.assertEqual(ET.canonicalize(ed.raw[sec].decode()), ET.canonicalize(ed.serialize(sec).decode()),
                                 f"{name} {sec}")

    def test_fill_real_form(self):
        with tempfile.TemporaryDirectory() as tmp:
            values = os.path.join(tmp, "v.json")
            with open(values, "w", encoding="utf-8") as fh:
                json.dump([{"name": "담당자명", "value": "김일해", "overwrite": True},
                           {"cell": "표 4 (2,1)", "value": "디지털행정과"},
                           {"find": "국토교통부(장관 김윤덕)는", "value": "ilhae-ai는"}], fh, ensure_ascii=False)
            out = os.path.join(tmp, "out.hwpx")
            preview = os.path.join(tmp, "out.html")
            code, text = run_fill("fill", fixture("bodojaryo-reference.hwpx"), "--values", values, "-o", out,
                                  "--preview", preview)
            self.assertEqual(code, 0, text)
            doc = hwpx_core.load(out)
            self.assertIn("김일해", doc.tables[3].grid()[1])
            self.assertTrue(any(x.text.startswith("□ ilhae-ai는 6월 24일") for x in doc.paragraphs))
            self.assertTrue(os.path.getsize(preview) > 10000)


if __name__ == "__main__":
    unittest.main()
