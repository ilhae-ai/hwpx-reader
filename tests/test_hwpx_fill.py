"""hwpx-writer(양식 채우기) 테스트.

실행: python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import contextlib
import io
import itertools
import json
import os
import re
import sys
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "skill", "hwpx-writer", "scripts"))
sys.path.insert(0, os.path.join(ROOT, "skill", "hwpx-reader", "scripts"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hwpx_analyze  # noqa: E402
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
            json.dump(items, fh)
        out = os.path.join(self.tmp.name, "결과.hwpx")
        if os.path.exists(out):
            os.remove(out)
        code, text = run_fill("fill", self.src, "--values", values, "-o", out, "--format", "json", *extra)
        return code, json.loads(text), out

    def test_cell_inline_before_and_overwrite(self):
        for old, before in (("<hp:hyphen/>", "-"), ("A<hp:tab/>B<hp:nbSpace/>C", "A\tB C"),
                            ("취약<hp:fwSpace/>시설<hp:lineBreak/>A<hp:hyphen/>1", "취약 시설\nA-1"),
                            ("  ", ""), ("<hp:fwSpace/><hp:nbSpace/>", "")):
            row = "<hp:tr>" + cell(0, 0, "비고") + cell(0, 1, old, name="참고") + "</hp:tr>"
            make_hwpx(self.src, [p("", table(1, 2, row))])
            for target in ({"cell": "표 1 (1,2)"}, {"label": "비고"}, {"name": "참고"}):
                item = dict(target, value="교량")
                if before:
                    code, report, out = self.fill([item])
                    self.assertEqual((code, report["results"][0]["error"]), (1, "not_empty"))
                    self.assertFalse(os.path.exists(out))
                code, report, out = self.fill([dict(item, overwrite=bool(before))])
                self.assertEqual((code, report["results"][0]["before"]), (0, before))

    def test_inline_preview_and_search_offsets(self):
        note = "<hp:ctrl><hp:hiddenComment><hp:subList>" + p("비밀 ○○") + "</hp:subList></hp:hiddenComment></hp:ctrl>"
        line = "서울<hp:fwSpace/>A<hp:hyphen/>12<hp:tab/>지하<hp:lineBreak/>층<hp:nbSpace/>○○"
        make_hwpx(self.src, [p(line, note) + p("", table(1, 1, "<hp:tr>" + cell(0, 0, line) + "</hp:tr>"))])
        code, report, out = self.fill([{"find": "○○", "nth": 2, "value": "7"}, {"find": "12", "value": "13"}])
        self.assertEqual(code, 0, report)
        with zipfile.ZipFile(out) as z:
            self.assertEqual(z.read("Preview/PrvText.txt").decode(), "서울 A-13\t지하\n층 ○○\r\n서울 A-12\t지하\n층 7")

    def test_field_guide_after_empty_runs(self):
        note = "<hp:ctrl><hp:hiddenComment><hp:subList>" + p("메모") + "</hp:subList></hp:hiddenComment></hp:ctrl>"
        begin = ('<hp:ctrl><hp:fieldBegin id="7" type="CLICK_HERE" name="신청인">'
                 '<hp:parameters><hp:stringParam name="Direction">○○</hp:stringParam></hp:parameters>'
                 '</hp:fieldBegin></hp:ctrl>')
        for empty in ("<hp:t/>", "<hp:t> </hp:t>", "<hp:t/><hp:t><hp:fwSpace/></hp:t>"):
            body = (begin + empty + '</hp:run><hp:run charPrIDRef="8">' + note +
                    '<hp:t>○</hp:t><hp:t>○</hp:t><hp:ctrl><hp:fieldEnd beginIDRef="7"/></hp:ctrl>')
            make_hwpx(self.src, [p("", body)])
            for target in ({"name": "신청인"}, {"find": "○○"}):
                code, report, out = self.fill([dict(target, value="홍길동")])
                self.assertEqual(code, 0, report)
                with zipfile.ZipFile(out) as z:
                    xml = z.read("Contents/section0.xml").decode()
                self.assertIn('<hp:run charPrIDRef="8">' + note + "<hp:t>홍길동</hp:t>", xml)
                self.assertEqual(xml.count(note), 1)

    def test_fill_cumulative_xml(self):
        for name, raw in (("settings.xml", b"<HWPApplicationSetting/>"), ("Extra/other.rdf", b"<RDF/>")):
            make_hwpx(self.src, [p("○○")])
            with zipfile.ZipFile(self.src, "a") as z:
                z.writestr(name, raw + b"<!--" + b"<" * 50 + b"-->")
            ed = hwpx_fill.Editor(self.src, hwpx_core.load(self.src))
            with mock.patch.object(hwpx_core, "MAX_TOTAL_XML_TAGS", ed.pkg._tag_total + 1):
                code, report, out = self.fill([{"find": "○○", "value": "가\n나\n다"}])
                self.assertEqual((code, report["error"]), (2, "too_complex"))
                self.assertFalse(os.path.exists(out))
            with mock.patch.object(hwpx_core, "MAX_TOTAL_XML_BYTES", ed.pkg._xml_total + 2):
                code, report, out = self.fill([{"find": "○○", "value": "값" * 10}])
                self.assertEqual((code, report["error"]), (2, "too_large"))
                self.assertFalse(os.path.exists(out))

    def test_cell_and_find_linebreaks(self):
        row = "<hp:tr>" + cell(0, 0, "표제") + cell(0, 1, name="칸") + cell(0, 2, "○○") + "</hp:tr>"
        make_hwpx(self.src, [p("", table(1, 3, row))])
        for target in ({"cell": "표 1 (1,2)"}, {"name": "칸"}, {"label": "표제"}):
            code, report, out = self.fill([dict(target, value="가\n나"), {"find": "○○", "value": "가\n나"}])
            self.assertEqual(code, 0, report)
            with zipfile.ZipFile(out) as z:
                root = ET.fromstring(z.read("Contents/section0.xml"))
            counts = [[hwpx_core.local(e.tag) for e in tc.iter()] for tc in root.iter() if hwpx_core.local(tc.tag) == "tc"]
            self.assertEqual([(tags.count("p"), tags.count("lineBreak")) for tags in counts[1:]], [(2, 0), (1, 1)])

    def test_date_v150_stray_day_limitation(self):
        # 1.5.0의 한계: 추천대로 월까지만 채우면 빈 일자의 ‘일’이 남는다.
        make_hwpx(self.src, [p("작성일    년    월    일")])
        mark, = hwpx_fill.collect_slots(hwpx_core.load(self.src), 10)["placeholders"]
        self.assertEqual(mark["fill"], {"find": "    년    월", "value": ""})
        for opts in ({}, {"nth": 1}, {"all": True}):
            code, report, out = self.fill([dict(mark["fill"], value=" 2026. 12. 6.", **opts)])
            self.assertEqual(code, 0, report)
            self.assertEqual(report["warnings"], [])
            self.assertEqual(hwpx_core.load(out).paragraphs[0].text, "작성일 2026. 12. 6.    일")

    def test_date_v150_numbered_labels_and_years(self):
        blank = "년    월    일"
        for prefix in ("신청인1 ", "보호자2 ", "① ", "확정일 2026", "확정일 20   ",
                       "확정일 2026<hp:fwSpace/>", "확정일 2026<hp:nbSpace/>"):
            with self.subTest(prefix=prefix):
                text = prefix + blank + " / 대리인 " + blank
                row = "<hp:tr>" + cell(0, 0, text) + "</hp:tr>"
                make_hwpx(self.src, [p("", table(1, 1, row))])
                slots = hwpx_fill.collect_slots(hwpx_core.load(self.src), 10)["placeholders"]
                self.assertEqual([m["fill"] for m in slots], [dict(find=blank, value="", nth=i) for i in (1, 2)])
                shown = prefix.replace("<hp:fwSpace/>", " ").replace("<hp:nbSpace/>", " ")
                for opts, first, second in (({"nth": 1}, "값", blank), ({"nth": 2}, blank, "값"),
                                            ({"all": True}, "값", "값")):
                    code, report, out = self.fill([dict(opts, find=blank, value="값")])
                    self.assertEqual(code, 0, report)
                    self.assertEqual(hwpx_core.load(out).tables[0].grid(), [[shown + first + " / 대리인 " + second]])

    def test_date_v150_month_nth_and_all(self):
        month = "    년    월"
        make_hwpx(self.src, [p("신청일" + month + "    일 / 정산월" + month)])
        slots = hwpx_fill.collect_slots(hwpx_core.load(self.src), 10)["placeholders"]
        self.assertEqual([m["fill"] for m in slots], [dict(find=month, value="", nth=i) for i in (1, 2)])
        for opts, expected in (({"nth": 1}, "신청일값    일 / 정산월    년    월"),
                               ({"nth": 2}, "신청일    년    월    일 / 정산월값"),
                               ({"all": True}, "신청일값    일 / 정산월값")):
            code, report, out = self.fill([dict(opts, find=month, value="값")])
            self.assertEqual(code, 0, report)
            self.assertEqual(hwpx_core.load(out).paragraphs[0].text, expected)
        # nth는 원문 순번, all은 같은 자리표시 전체만 센다.
        make_hwpx(self.src, [p("신청일 " + month + "    일 / 정산월" + month)])
        for opts, expected in (({"nth": 1}, "신청일 값    일 / 정산월    년    월"),
                               ({"all": True}, "신청일     년    월    일 / 정산월값")):
            code, report, out = self.fill([dict(opts, find=month, value="값")])
            self.assertEqual(code, 0, report)
            self.assertEqual(hwpx_core.load(out).paragraphs[0].text, expected)

    def test_partial_date_legacy_matches(self):
        for prefix, find, suffix, value in (
                ("2026", "년    월    일", "", "년 3월 4일"),
                ("20  ", "년    월    일", "", "년 4월 5일"),
                ("", "      년    3월", "    일", " 2026년 3월"),
                ("", "   년 12 월", "   일", " 2026년 12월")):
            blank = "완료일     년    월    일"
            lines = ["작성일" + prefix + find + suffix, blank, "검토일" + prefix + find + suffix]
            make_hwpx(self.src, ["".join(p(s) for s in lines)])
            marks = hwpx_fill.collect_slots(hwpx_core.load(self.src), 10)["placeholders"]
            self.assertEqual(len(marks), 3)
            for m in marks:
                code, rep, out = self.fill([dict(m["fill"], value="값")])
                self.assertEqual(code, 0, rep)
                self.assertEqual(rep["results"][0]["before"], m["text"])
            for opts in ({"all": True}, {"nth": 3 if find.startswith("년") else 2}):
                code, rep, out = self.fill([dict(opts, find=find, value=value)])
                self.assertEqual(code, 0, rep)
                expected = [s.replace(find, value) if i == 2 or (i == 0 and "all" in opts) else s
                            for i, s in enumerate(lines)]
                self.assertEqual([q.text for q in hwpx_core.load(out).paragraphs], expected)

    def test_date_v150_layout_matrix(self):
        # c95685a에서 가져온 두 갈래로 후보 범위와 all의 필터링을 따로 대조한다.
        old = re.compile(r"년\s{2,}월\s{2,}일|(?<![\d\s])\s{2,}년\s+(?:\d{1,2}\s*)?월")
        spaces = (" ", "  ", "   ", "    ", "　")
        para = ET.fromstring(f"<hs:sec {NS}>" + p("원문") + "</hs:sec>")[0]
        for year, month, day, gap, sep, tail in itertools.product(
                spaces + ("2026", "20    "), ("", "3"), ("일", "15일", ""), spaces, spaces,
                ("", " ", ")", "일자", "일시", "일수", "2026년  월  일")):
            date = year + "년" + gap + month + "월" + (sep + day if day else "")
            text = "가    년" + gap + month + "월 / 나" + date + tail
            if tail == " ":
                text += "/ 다" + date
            para[0][0].text = text
            search = hwpx_fill.ParagraphSearch(para)
            spans = [m.span() for m in old.finditer(text)]
            self.assertEqual(list(search.marks()), spans, text)
            for find in ("년    월    일", "    년    월", "    년    월    일"):
                raw = [m.span() for m in re.finditer(find, text)]
                self.assertEqual(search.hits(find), [a for a, b in raw], text)
                kept = [a for a, b in raw if not old.fullmatch(find) or (a, b) in spans]
                self.assertEqual(search.hits(find, True), kept, text)

    def test_date_v150_ranges(self):
        full = "    년 월 일"
        for sep in ("∼", "～", "~", "〜"):
            make_hwpx(self.src, [p("사업기간" + full + sep + full)])
            slots = hwpx_fill.collect_slots(hwpx_core.load(self.src), 10)["placeholders"]
            self.assertEqual([m["fill"] for m in slots], [dict(find="    년 월", value="", nth=i) for i in (1, 2)])
            for opts, first, second in (({"nth": 1}, "값", full), ({"nth": 2}, full, "값"),
                                        ({"all": True}, "값", "값")):
                code, report, out = self.fill([dict(opts, find=full, value="값")])
                self.assertEqual(code, 0, report)
                self.assertEqual(hwpx_core.load(out).paragraphs[0].text, "사업기간" + first + sep + second)

    def test_date_v150_label_prefix_limitation(self):
        blank = "년    월    일"
        for prefix, label in (("2026", "일자"), ("20   ", "일수"), ("", "일정")):
            make_hwpx(self.src, [p("정산월 " + prefix + blank + label[1:] + ": 미정")])
            slot, = hwpx_fill.collect_slots(hwpx_core.load(self.src), 10)["placeholders"]
            self.assertEqual(slot["fill"], dict(find=blank, value=""))
            code, report, out = self.fill([dict(slot["fill"], value="값")])
            self.assertEqual(code, 0, report)
            self.assertEqual(hwpx_core.load(out).paragraphs[0].text, "정산월 " + prefix + "값" + label[1:] + ": 미정")
        make_hwpx(self.src, [p("납부일 2026" + blank + " / 정산월 " + blank + "자: 미정")])
        code, report, out = self.fill([dict(find=blank, nth=1, value="년 4월 8일")])
        self.assertEqual(code, 0, report)
        self.assertEqual(hwpx_core.load(out).paragraphs[0].text, "납부일 2026년 4월 8일 / 정산월 " + blank + "자: 미정")

    def test_date_v150_inline_boundaries(self):
        for tag, shown in (("tab", "\t"), ("fwSpace", " "), ("nbSpace", " "), ("lineBreak", "\n")):
            sep = "<hp:" + tag + "/>"
            make_hwpx(self.src, [p("신청일    년 월" + sep + "일.") + p("납부    년" + sep + "월    일")])
            slot, = hwpx_fill.collect_slots(hwpx_core.load(self.src), 10)["placeholders"]
            self.assertEqual(slot["fill"], dict(find="    년 월", value=""))
            code, report, out = self.fill([dict(slot["fill"], value="값")])
            self.assertEqual(code, 0, report)
            self.assertEqual(hwpx_core.load(out).paragraphs[0].text, "신청일값" + shown + "일.")
            code, report, _ = self.fill([dict(find="    년 월" + shown + "일", value="값")])
            self.assertEqual((code, report["results"][0]["error"]), (1, "not_found"))

    def test_date_v150_dotted_find_only(self):
        first, second = "2026.  .  .", "2027.  .  ."
        make_hwpx(self.src, [p(first + second)])
        self.assertEqual(hwpx_fill.collect_slots(hwpx_core.load(self.src), 10)["placeholders"], [])
        for i, find in enumerate((first, second)):
            for opts in ({}, {"nth": 1}, {"all": True}):
                code, rep, out = self.fill([dict(find=find, value="값", **opts)])
                self.assertEqual(code, 0, rep)
                self.assertEqual(hwpx_core.load(out).paragraphs[0].text, first + "값" if i else "값" + second)

    def test_cell_spaces_before_controls(self):
        note = "<hp:subList>" + p("설명") + "</hp:subList>"
        controls = {"bookmark": '<hp:bookmark name="서명"/>',
                    "autoNum": '<hp:autoNum numType="PAGE" num="1"><hp:autoNumFormat type="DIGIT"/></hp:autoNum>',
                    "footNote": "<hp:footNote>" + note + "</hp:footNote>",
                    "endNote": "<hp:endNote>" + note + "</hp:endNote>"}
        for space in ("<hp:fwSpace/>", "<hp:nbSpace/>", '<hp:tab width="8607" leader="0" type="1"/>', "　 ", " <hp:tab/> "):
            for old, tag in (("", "bookmark"), ("쪽", "autoNum"), ("내용", "footNote"), ("", "endNote")):
                control = "<hp:ctrl>" + controls[tag] + "</hp:ctrl>"
                inner = "<hp:t>" + space + "</hp:t>" + control
                row = "<hp:tr>" + cell(0, 0, old, inner=inner) + "</hp:tr>"
                make_hwpx(self.src, [p("", table(1, 1, row))])
                code, rep, out = self.fill([dict(cell="표 1 (1,1)", value="새값\n다음", overwrite=bool(old))])
                self.assertEqual(code, 0, rep)
                with zipfile.ZipFile(out) as z:
                    xml = z.read("Contents/section0.xml").decode()
                self.assertLess(xml.index("<hp:" + tag), xml.index("새값"))
                self.assertEqual(xml.count("<hp:" + tag + (" " if tag in ("bookmark", "autoNum") else ">")), 1)

    def test_control_order_tamper(self):
        before = '<hp:ctrl><hp:bookmark name="A"/></hp:ctrl>'
        after = '<hp:ctrl><hp:bookmark name="B"/></hp:ctrl>'
        row = "<hp:tr>" + cell(0, 0, inner=before + "<hp:t>원문</hp:t>" + after) + "</hp:tr>"
        make_hwpx(self.src, [p("", table(1, 1, row))])
        serialize = hwpx_fill.Editor.serialize
        for mode in ("move", "swap"):
            def tamper(ed, name):
                raw = serialize(ed, name)
                if mode == "swap":
                    return raw.replace(b'name="A"', b'name="X"').replace(b'name="B"', b'name="A"').replace(
                        b'name="X"', b'name="B"')
                ctrl = before.replace("/>", " />").encode()
                self.assertIn(ctrl, raw)
                return raw.replace(ctrl, b"").replace(b"</hp:t>", b"</hp:t>" + ctrl, 1)
            with mock.patch.object(hwpx_fill.Editor, "serialize", tamper):
                code, rep, out = self.fill([dict(cell="표 1 (1,1)", value="값", overwrite=True)])
            self.assertEqual((code, rep["error"], rep["saved"]), (2, "save_failed", None))
            self.assertFalse(os.path.exists(out))

    def test_auto_number_format_swap(self):
        number = ('<hp:ctrl><hp:autoNum numType="PAGE" num="1"><hp:autoNumFormat type="DIGIT"/>'
                  '</hp:autoNum></hp:ctrl>')
        serialize = hwpx_fill.Editor.serialize
        for fmt in ('"ROMAN_CAPITAL"', '"DIGIT" prefixChar="제"'):
            after = number.replace('"DIGIT"', fmt)
            row = "<hp:tr>" + cell(0, 0, inner=number + "<hp:t>기존</hp:t>" + after) + "</hp:tr>"
            make_hwpx(self.src, [p("", table(1, 1, row))])

            def swap(ed, name):
                raw = serialize(ed, name)
                a, b = list(re.finditer(rb"<hp:ctrl>.*?</hp:ctrl>", raw))[-2:]
                self.assertNotEqual(a.group(), b.group())
                return raw[:a.start()] + b.group() + raw[a.end():b.start()] + a.group() + raw[b.end():]

            with mock.patch.object(hwpx_fill.Editor, "serialize", swap):
                code, rep, out = self.fill([dict(cell="표 1 (1,1)", value="값", overwrite=True)])
            self.assertEqual((code, rep["error"]), (2, "save_failed"))
            self.assertFalse(os.path.exists(out))

    def test_nth_reuses_matches(self):
        make_hwpx(self.src, [p("○○ ○○○ ○○ " * 100)])
        ed = hwpx_fill.Editor(self.src, hwpx_core.load(self.src))
        items = [dict(find="○○", nth=n, value=str(n)) for n in range(1, 301)]
        with mock.patch.object(ed, "matches", wraps=ed.matches) as matches:
            results = hwpx_fill.apply_items(ed, items)
            self.assertEqual(matches.call_count, 1)
        self.assertTrue(all(r["ok"] for r in results))
        self.assertTrue(hwpx_fill.paragraph_text(next(ed.paragraphs())).endswith("298 299○ 300 "))
        make_hwpx(self.src, [p("○○○ ○○")])
        code, report, _ = self.fill([dict(find="○○", nth=1, value="가"), dict(find="○○", all=True, value="나")])
        self.assertEqual(code, 0, report)

    def test_slots_totals_and_protected_cells(self):
        field = '<hp:ctrl><hp:fieldBegin id="1" type="CLICK_HERE" name="작성"/></hp:ctrl>' + \
                '<hp:ctrl><hp:fieldEnd beginIDRef="1"/></hp:ctrl>'
        rows = ("<hp:tr>" + cell(0, 0, "서명") + cell(0, 1, name="성명", inner=field) + "</hp:tr>"
                "<hp:tr>" + cell(1, 0, "사진") + cell(1, 1, name="사진", inner="<hp:pic/>") + "</hp:tr>"
                "<hp:tr>" + cell(2, 0, "부서") + cell(2, 1, name="부서") + "</hp:tr>")
        make_hwpx(self.src, [p("", table(3, 2, rows)) + p("□ ○○○ ○○ ○○")])
        doc = hwpx_core.load(self.src)
        full = hwpx_fill.collect_slots(doc, 100)
        self.assertEqual(full["totals"]["placeholders"], 3)
        self.assertEqual(full["totals"]["click_fields"], 1)
        self.assertEqual([r.get("has_objects", False) for r in full["named_cells"]], [True, True, False])
        self.assertTrue(full["empty_cells"][0]["has_objects"])
        self.assertIn("누름틀", full["empty_cells"][0]["message"])
        for limit in (0, 1, 2):
            slots = hwpx_fill.collect_slots(doc, limit)
            for key, count in slots["totals"].items():
                self.assertEqual(count, len(full[key]))
                self.assertEqual(slots["omitted"][key], max(0, count - limit))
                self.assertEqual(slots[key], full[key][:limit])

    def test_area_order_and_locations(self):
        def area(tag, body):
            return f"<hp:ctrl><hp:{tag}><hp:subList>{body}</hp:subList></hp:{tag}></hp:ctrl>"

        # XML에서 먼저 나오는 미주·각주와 다음 섹션 본문, 머리말 안의 표도 구분한다.
        rows = "<hp:tr>" + cell(0, 0, "○○", name="기관") + "</hp:tr>"
        ctrl = (area("endNote", p("○○")) + area("footNote", p("○○")) + area("footer", p("○○"))
                + area("header", p("", table(1, 1, rows))))
        make_hwpx(self.src, [p("○○", ctrl), p("○○")])
        slots = hwpx_fill.collect_slots(hwpx_core.load(self.src), 20)
        marks = slots["placeholders"]
        places = ["섹션 1 · 본문", "섹션 2 · 본문", "섹션 1 · 머리말 · 표 1 (1,1)", "섹션 1 · 꼬리말",
                  "섹션 1 · 각주 1", "섹션 1 · 미주 1"]
        self.assertEqual([m["where"] for m in marks], places)
        self.assertEqual(slots["named_cells"][0]["where"], places[2])
        code, report, out = self.fill([dict(m["fill"], value=str(i)) for i, m in enumerate(marks)])
        self.assertEqual(code, 0, report)
        self.assertEqual([r["where"].split(" 글자")[0] for r in report["results"]], places)
        doc = hwpx_core.load(out)
        self.assertEqual([q.text for q in doc.body_paragraphs()][-1], "1")
        self.assertEqual(doc.tables[0].grid(), [["2"]])
        self.assertEqual([n["text"] for n in doc.notes], ["5", "4"])
        make_hwpx(self.src, [p("성명 ○○", area("header", p("성명 ○○"))) + p("", area("footer", FIELD_P))])
        slots = hwpx_fill.collect_slots(hwpx_core.load(self.src), 20)
        self.assertEqual(slots["click_fields"][0]["where"], "꼬리말")
        code, report, out = self.fill([{"find": "○○", "nth": 1, "value": "홍길동"}])
        self.assertEqual(code, 0, report)
        self.assertEqual(report["check"]["placeholders_left"], 1)
        self.assertEqual(hwpx_core.load(out).headers[0]["text"], "성명 ○○")
        self.assertIn("성명 홍길동", [q.text for q in hwpx_core.load(out).body_paragraphs()])

    def test_inline_boundaries_and_xml_order(self):
        tbl = table(1, 1, "<hp:tr>" + cell(0, 0, "○○") + "</hp:tr>")
        box = "<hp:rect><hp:drawText><hp:subList>" + p("○○") + "</hp:subList></hp:drawText></hp:rect>"
        for obj in (tbl, box, "<hp:pic/>", "<hp:ctrl><hp:bookmark/></hp:ctrl>", "<hp:equation/>"):
            with self.subTest(obj=obj):
                make_hwpx(self.src, [p("○ 뒤", "<hp:t>앞 ○</hp:t>" + obj) + p("성명 ○○")])
                code, report, out = self.fill([{"find": "앞 ○○ 뒤", "literal": True, "value": "X"}])
                self.assertEqual((code, report["results"][0]["error"]), (1, "not_found"))
                self.assertFalse(os.path.exists(out))
                marks = hwpx_fill.collect_slots(hwpx_core.load(self.src), 10)["placeholders"]
                self.assertEqual(len(marks), 2 if obj in (tbl, box) else 1)
                code, report, out = self.fill([{"find": "○○", "all": True, "value": "김"}])
                self.assertEqual(code, 0, report)
                self.assertEqual(report["check"]["placeholders_left"], 0)
        make_hwpx(self.src, [p("○○", "<hp:t>○○</hp:t>" + tbl + "<hp:t>○○</hp:t>" + box)])
        marks = hwpx_fill.collect_slots(hwpx_core.load(self.src), 10)["placeholders"]
        self.assertEqual([m["where"] for m in marks], ["본문", "표 1 (1,1)", "본문", "글상자 1", "본문"])
        code, report, out = self.fill([dict(m["fill"], value=str(i)) for i, m in enumerate(marks)])
        self.assertEqual(code, 0, report)
        with zipfile.ZipFile(out) as z:
            root = ET.fromstring(z.read("Contents/section0.xml"))
        self.assertEqual([x.text for x in root.iter() if hwpx_core.local(x.tag) == "t"], list("01234"))

    def test_slots_all_and_nth_share_spans(self):
        def guide(i):
            return (f'<hp:ctrl><hp:fieldBegin id="{i}" type="CLICK_HERE" name="값{i}" fieldid="627272811">'
                    '<hp:parameters><hp:stringParam name="Direction">○○</hp:stringParam></hp:parameters>'
                    '</hp:fieldBegin></hp:ctrl></hp:run><hp:run><hp:t>○○</hp:t></hp:run><hp:run>'
                    f'<hp:ctrl><hp:fieldEnd beginIDRef="{i}" fieldid="627272811"/></hp:ctrl>')

        for body, count in ((p("담당 ○○<hp:tab/>○○ 부서"), 2), (p("○○<hp:tab/>○○") + p("○○"), 3),
                            (p("", guide(1) + guide(2)), 2), (p("○○", guide(1) + guide(2)), 3),
                            (p("○○\t○○<hp:lineBreak/>○○"), 3), (p("○○<hp:tab/><hp:tab/>○○"), 2)):
            with self.subTest(body=body):
                make_hwpx(self.src, [body])
                doc = hwpx_core.load(self.src)
                marks = hwpx_fill.collect_slots(doc, 10)["placeholders"]
                self.assertEqual([m["text"] for m in marks], ["○○"] * count)
                self.assertEqual([m["fill"]["nth"] for m in marks], list(range(1, count + 1)))
                code, report, out = self.fill([dict(m["fill"], value=str(i)) for i, m in enumerate(marks)])
                self.assertEqual(code, 0, report)
                self.assertEqual("".join(c for q in hwpx_core.load(out).paragraphs for c in q.text if c.isdigit()),
                                 "012"[:count])
                code, report, out = self.fill([{"find": "○○", "value": "행정", "all": True}])
                self.assertEqual(code, 0, report)
                self.assertEqual(report["results"][0]["count"], count)
                self.assertEqual(sum(q.text.count("행정") for q in hwpx_core.load(out).paragraphs), count)
        make_hwpx(self.src, [p("○○○<hp:tab/>○○")])
        code, report, out = self.fill([{"find": "○○", "value": "행정", "all": True}])
        self.assertEqual(hwpx_core.load(out).paragraphs[0].text, "○○○\t행정")

    def test_slots_paragraph_context(self):
        labels = ["신청인", "보호자", "대리인"]
        make_hwpx(self.src, ["".join(p(x + "<hp:tab/>○○") for x in labels)])
        code, text = run_fill("slots", self.src, "--format", "json")
        self.assertEqual(code, 0)
        marks = json.loads(text)["placeholders"]
        self.assertEqual([(m["where"], m["nth"], m["context"]) for m in marks],
                         [("본문", i, x + " ○○") for i, x in enumerate(labels, 1)])
        code, md = run_fill("slots", self.src)
        for label in labels:
            self.assertIn(label + " ○○", md)
        code, report, out = self.fill([dict(marks[1]["fill"], value="김")])
        self.assertEqual(code, 0, report)
        self.assertEqual([q.text for q in hwpx_core.load(out).paragraphs], ["신청인\t○○", "보호자\t김", "대리인\t○○"])

    def test_slots_context_boundaries(self):
        tbl = table(1, 1, "<hp:tr>" + cell(0, 0, "안쪽") + "</hp:tr>")
        field = ('<hp:ctrl><hp:fieldBegin id="1" type="HYPERLINK"/></hp:ctrl>'
                 '<hp:t>이름</hp:t><hp:ctrl><hp:fieldEnd beginIDRef="1"/></hp:ctrl>')
        make_hwpx(self.src, [p("담당<hp:lineBreak/>○○<hp:tab/>○○") + p("○○", "<hp:t>소속</hp:t>" + tbl)
                            + p("○○", field) + p("가<hp:tab/>" * 30 + "끝<hp:tab/>○○")])
        marks = hwpx_fill.collect_slots(hwpx_core.load(self.src), 10)["placeholders"]
        self.assertEqual([m["context"] for m in marks[:4]], ["담당 ○○ ○○"] * 2 + ["소속 ○○", "이름 ○○"])
        self.assertTrue(marks[-1]["context"].endswith("끝 ○○"))
        self.assertEqual([m["nth"] for m in marks], [1, 2, 3, 4, 5])
        for find in ("담당 ○○", "○○○○", "소속○○", "이름○○"):
            code, report, out = self.fill([{"find": find, "value": "X"}])
            self.assertEqual((code, report["results"][0]["error"]), (1, "not_found"))

    def test_fill_linesegarray_cost(self):
        seg = '<hp:linesegarray><hp:lineseg textpos="0" vertsize="1000"/></hp:linesegarray>'
        body = p("[안내문]").replace("</hp:p>", seg + "</hp:p>") * 8
        for alias in ("hwp", "para"):
            raw = (f'<hs:sec {NS}>' + body + '</hs:sec>').replace("xmlns:hp=", "xmlns:" + alias + "=")
            raw = raw.replace("hp:", alias + ":")
            make_hwpx(self.src, [""], raw_sections={0: raw})
            value = "연수 안내" * 10 + "\n" * 5
            # v1.5.0의 사전 검사 경계. 접두어 차이를 원본에 더하면 넘지만 캐시는 사라진다.
            limit = len(raw.encode()) + 8 * (len(value.encode()) + 15 * 5 - len("[안내문]".encode()))
            with mock.patch.object(hwpx_fill, "MAX_XML_BYTES", limit):
                code, report, out = self.fill([dict(find="[안내문]", all=True, value=value)])
            self.assertEqual(code, 0, report)
            with zipfile.ZipFile(out) as z:
                section = z.read("Contents/section0.xml")
            self.assertLess(len(section), limit)
            self.assertNotIn(b"linesegarray", section)
            self.assertEqual(section.count(b":lineBreak "), 40)

    def test_fill_prefix_cost_per_section(self):
        raw = f'<hs:sec {NS}>' + p("○○") + "</hs:sec>"
        parts = {i: raw.replace("xmlns:hp=", "xmlns:" + alias + "=").replace("hp:", alias + ":")
                 for i, alias in enumerate(("h", "paragraph"))}
        make_hwpx(self.src, ["", ""], raw_sections=parts)
        item = dict(find="○○", value="가\n나\n다", all=True)
        code, report, out = self.fill([item])
        self.assertEqual(code, 0, report)
        with zipfile.ZipFile(out) as z:
            sizes = [len(z.read(f"Contents/section{i}.xml")) for i in parts]
        with mock.patch.object(hwpx_fill, "MAX_XML_BYTES", max(sizes)):
            self.assertEqual(self.fill([item])[0], 0)
        with mock.patch.object(hwpx_fill, "MAX_XML_BYTES", max(sizes) - 1):
            self.assertEqual(self.fill([item])[1]["error"], "too_large")
        with mock.patch.object(hwpx_fill, "MAX_XML_BYTES", min(sizes)):
            self.assertEqual(self.fill([dict(find="○○", nth=1, value=item["value"])])[0], 0)

    def test_size_preflight_per_section(self):
        make_hwpx(self.src, [p("○○ " * 10000)])
        for value in ("&" * 1700, "<>" * 1100, "한" * 2800, "가\n" * 500):
            with mock.patch.object(hwpx_fill, "replace_ranges", side_effect=AssertionError("치환 전 거부")):
                code, report, out = self.fill([{"find": "○○", "value": value, "all": True}])
            self.assertEqual((code, report["error"]), (2, "too_large"))
            self.assertIn("줄여", report["message"])
            self.assertFalse(os.path.exists(out))
        make_hwpx(self.src, [p("○○ △△")] * 2)
        with zipfile.ZipFile(self.src) as z:
            size = len(z.read("Contents/section0.xml"))
        # 각 섹션에서 6바이트를 빼고 10바이트를 더한다. 두 치환의 증가는 합산한다.
        item = {"find": "○○", "value": "&&", "all": True}
        with mock.patch.object(hwpx_fill, "MAX_XML_BYTES", size + 4):
            self.assertEqual(self.fill([item])[0], 0)
            self.assertEqual(self.fill([item, dict(item, find="△△")])[1]["error"], "too_large")
            self.assertEqual(self.fill([item, dict(item, find="△△", value="")])[0], 0)

    def test_partial_preview_failure_retains_report(self):
        make_hwpx(self.src, [p("○○")], spine_order=[0, 9])
        items = [{"find": "○○", "value": "가"}, {"find": "없음", "value": "나"}]
        normal = self.fill(items, "--partial")[1]
        preview = Path(self.tmp.name, "기존.html")
        preview.write_bytes(b"old")
        mkstemp = tempfile.mkstemp

        def locked(*args, **kwargs):
            if kwargs.get("suffix") == ".html":
                raise PermissionError("임시 파일 권한 없음")
            return mkstemp(*args, **kwargs)

        for dest in (self.tmp.name, str(preview)):
            with mock.patch.object(tempfile, "mkstemp", side_effect=locked if dest == str(preview) else mkstemp):
                code, report, out = self.fill(items, "--partial", "--preview", dest)
            self.assertEqual((code, report["ok"], report["error"]), (2, False, "preview_failed"))
            for key in ("saved", "check", "results", "warnings"):
                self.assertEqual(report[key], normal[key])
            self.assertIn("임시 파일", report["message"])
            self.assertEqual(preview.read_bytes(), b"old")
            self.assertEqual(hwpx_core.load(out).paragraphs[0].text, "가")

    def test_output_real_parent_and_collisions(self):
        root = Path(self.tmp.name).resolve()
        (root / "다른" / "하위").mkdir(parents=True)
        (root / "링크").symlink_to("다른/하위")
        dest = root / "링크" / ".."
        vals = root / "값.json"
        vals.write_text(json.dumps([{"find": "신청서", "value": "완료"}]))
        args = ("fill", self.src, "--values", str(vals), "--format", "json")
        code, text = run_fill(*args, "-o", str(dest / "문서.hwpx"), "--preview", str(dest / "문서.html"))
        report = json.loads(text)
        self.assertEqual(code, 0, report)
        self.assertEqual(report["saved"], str(root / "다른" / "문서.hwpx"))
        self.assertEqual(report["check"]["preview"], str(root / "다른" / "문서.html"))
        self.assertTrue(zipfile.is_zipfile(report["saved"]))
        self.assertIn("완료", Path(report["check"]["preview"]).read_text())
        for link in (os.link, os.symlink):
            link(vals, root / "다른" / link.__name__)
            code, text = run_fill(*args, "-o", str(dest / link.__name__))
            self.assertEqual((code, json.loads(text)["error"]), (1, "path_collision"))

    def test_helper_key_presence(self):
        bad = [{"find": "○○○", "nth": v} for v in (None, False, True, 0, -1, 1.0, "2", [], {})]
        bad += [{"find": "○○○", "nth": n, "all": a} for n in (1, None) for a in (True, False)]
        for v in (None, 0, 1.0, "false", [], {}):
            bad += [{"find": "○○○", key: v} for key in ("all", "literal", "overwrite")]
            bad.extend([{"label": "소속", "table": v}, {"name": "신청인", "kind": v}])
        code, report, out = self.fill([dict(item, value="가") for item in bad])
        self.assertEqual(code, 1)
        self.assertEqual([r["error"] for r in report["results"]], ["bad_target"] * len(bad))
        self.assertFalse(os.path.exists(out))

    def test_preview_collisions(self):
        out = os.path.join(self.tmp.name, "결과.hwpx")
        for link in (os.symlink, os.link):
            alias = os.path.join(self.tmp.name, link.__name__)
            link(self.src, alias)
            code, rep, _ = self.fill([{"find": "신청서", "value": "x"}], "--preview", alias)
            self.assertEqual((code, rep["error"]), (1, "path_collision"))
            self.assertFalse(os.path.exists(out))
        self.assertEqual(self.fill([], "--preview", out)[0], 1)
        with open(self.src, "rb") as fh:
            self.assertEqual(self.src_bytes, fh.read())

    def test_preview_link_swap(self):
        import hwpx_preview
        preview = Path(self.tmp.name, "미리보기.html")
        render = hwpx_preview.render

        def swap(path):
            result = render(path)
            preview.symlink_to(self.src)
            return result

        with mock.patch.object(hwpx_preview, "render", side_effect=swap):
            code, report, out = self.fill([{"find": "신청서", "value": "결과"}], "--preview", str(preview))
        self.assertEqual((code, report["error"], report["saved"]), (2, "preview_failed", os.path.realpath(out)))
        self.assertEqual(Path(self.src).read_bytes(), self.src_bytes)
        preview.unlink()
        replace = os.replace

        def late_swap(tmp, path):
            if path == str(preview):
                self.assertEqual(Path(tmp).parent.resolve(), preview.parent.resolve())
                preview.symlink_to(self.src)
            replace(tmp, path)

        with mock.patch.object(os, "replace", side_effect=late_swap):
            code, report, out = self.fill([{"find": "신청서", "value": "결과"}], "--preview", str(preview))
        self.assertEqual(code, 0, report)
        self.assertFalse(preview.is_symlink())
        self.assertTrue(preview.read_bytes().startswith(b"<!DOCTYPE html>"))
        self.assertEqual(Path(self.src).read_bytes(), self.src_bytes)

    def test_values_path_collisions(self):
        values = Path(self.tmp.name, "values.json")
        data = json.dumps([{"find": "신청서", "value": "이름"}]).encode()
        values.write_bytes(data)
        out = str(Path(self.tmp.name, "결과.hwpx"))
        for link in (None, os.link, os.symlink):
            target = str(values)
            if link:
                target += link.__name__
                link(values, target)
            for args in (("-o", target), ("-o", out, "--preview", target)):
                code, text = run_fill("fill", self.src, "--values", str(values), *args, "--format", "json")
                self.assertEqual((code, json.loads(text)["error"]), (1, "path_collision"))
                self.assertEqual(values.read_bytes(), data)
                self.assertFalse(os.path.exists(out))

    def test_source_warnings(self):
        for header, order, key in ((HEADER_XML.replace("<hh:head ", '<hh:head secCnt="2" '), [0], "secCnt"),
                                   (HEADER_XML, [0, 7], "section7")):
            make_hwpx(self.src, [p("신청서")], header=header, spine_order=order)
            code, text = run_fill("slots", self.src, "--format", "json")
            self.assertEqual(code, 0, text)
            self.assertIn(key, str(json.loads(text)["warnings"]))
            self.assertIn("누락", run_fill("slots", self.src)[1])
            code, report, out = self.fill([{"find": "신청서", "value": "결과"}])
            self.assertEqual(code, 0, report)
            self.assertIn("누락", report["warnings"][0])
            self.assertIn(key, str(report["warnings"]))
            self.assertTrue(zipfile.is_zipfile(out))

    def test_preview_stats(self):
        stats = dict(pages=90, tables=1, images=2, images_skipped=3, textboxes=0, warnings=["머리말 생략"])
        preview = os.path.join(self.tmp.name, "결과.html")
        with mock.patch("hwpx_preview.render", return_value=("html", stats)):
            code, report, out = self.fill([{"find": "신청서", "value": "결과"}], "--preview", preview)
            self.assertEqual(code, 0, report)
            self.assertEqual(report["check"]["preview_stats"], stats)
            self.assertIn("그림 3개", str(report["warnings"]))
            values = os.path.join(self.tmp.name, "values.json")
            code, text = run_fill("fill", self.src, "--values", values, "-o", out, "--preview", preview)
            for expected in ("머리말 생략", "그림 3개", "90쪽"):
                self.assertIn(expected, text)

    def test_verify_before_replace(self):
        ed = hwpx_fill.Editor(self.src, hwpx_core.load(self.src))
        out = os.path.join(self.tmp.name, "기존.hwpx")
        with open(out, "wb") as fh:
            fh.write(self.src_bytes)
        hwpx_fill.apply_items(ed, [{"find": "신청서", "value": "둘째 섹션"}])
        # 잘못된 위치에만 값이 있는 경우도 검증에서 걸러야 한다.
        before = set(os.listdir(self.tmp.name))
        with mock.patch.object(ed, "serialize", side_effect=lambda name: ed.raw[name]):
            with self.assertRaisesRegex(hwpx_core.HwpxError, "위치"):
                ed.save(out)
        with mock.patch.object(hwpx_fill, "load", side_effect=hwpx_core.HwpxError("test", "재독 실패")):
            with self.assertRaisesRegex(hwpx_core.HwpxError, "재독"):
                ed.save(out)
        self.assertEqual(set(os.listdir(self.tmp.name)), before)
        with open(out, "rb") as fh:
            self.assertEqual(fh.read(), self.src_bytes)
        ed.save(out)
        self.assertEqual(hwpx_core.load(out).paragraphs[0].text, "둘째 섹션")

    def test_original_ranges_and_conflicts(self):
        make_hwpx(self.src, [p("지역 (    ) / 기관 (    ) / 담당자 ○○ / 신청인 ○○")])
        code, rep, out = self.fill([{"find": "(    )", "nth": 2, "value": "○○교육청"},
                                    {"find": "○○", "nth": 2, "value": "홍길동"}])
        self.assertEqual(code, 0, rep)
        self.assertEqual(hwpx_core.load(out).paragraphs[0].text, "지역 (    ) / 기관 ○○교육청 / 담당자 ○○ / 신청인 홍길동")
        code, rep, out = self.fill([{"find": "○○", "all": True, "value": "A"},
                                    {"find": "신청인 ○○", "value": "B"},
                                    {"find": "지역", "value": "지구"}], "--partial")
        self.assertEqual(code, 0, rep)
        self.assertEqual([r.get("error") for r in rep["results"]], ["conflict", "conflict", None])
        self.assertEqual(hwpx_core.load(out).paragraphs[0].text, "지구 (    ) / 기관 (    ) / 담당자 ○○ / 신청인 ○○")

    def test_field_and_find_overlap(self):
        field = {"name": "신청인", "overwrite": True, "value": "가\n나"}
        code, rep, out = self.fill([field, {"find": "신청인: ", "value": "이름 "}, {"find": " 님", "value": " 씨"}])
        self.assertEqual(code, 0, rep)
        self.assertIn("이름 가\n나 씨", [q.text for q in hwpx_core.load(out).paragraphs])
        code, rep, out = self.fill([field, {"find": "이름 입력", "value": "중복"}])
        self.assertEqual([r["error"] for r in rep["results"]], ["conflict", "conflict"])
        self.assertFalse(os.path.exists(out))

    def test_disambiguate_name(self):
        make_hwpx(self.src, [FORM_BODY.replace('name="소속값"', 'name="신청인"')])
        code, rep, _ = self.fill([{"name": "신청인", "value": "새 이름"}])
        self.assertEqual((code, rep["results"][0]["error"]), (1, "ambiguous"))
        slots = json.loads(run_fill("slots", self.src, "--format", "json")[1])
        entries = [slots[key][0]["fill"] for key in ("named_cells", "click_fields")]
        self.assertEqual([e["kind"] for e in entries], ["cell", "field"])
        entries[0].update(value="대리인")
        entries[1].update(value="본인", overwrite=True)
        code, rep, out = self.fill(entries)
        self.assertEqual(code, 0, rep)
        doc = hwpx_core.load(out)
        self.assertEqual(doc.tables[0].grid()[0][3], "대리인")
        self.assertIn("신청인: 본인 님", [p.text for p in doc.paragraphs])

    def test_field_overwrite_and_type(self):
        item = {"name": "신청인", "value": "김기존"}
        make_hwpx(self.src, [FIELD_P.replace("CLICK_HERE", "HYPERLINK")])
        self.assertEqual(self.fill([dict(item, overwrite=True)])[1]["results"][0]["error"], "not_found")
        make_hwpx(self.src, [FIELD_P])
        self.assertEqual(self.fill([item])[1]["results"][0]["error"], "not_empty")
        guide = ('<hp:ctrl><hp:fieldBegin id="7" type="CLICK_HERE" name="신청인" dirty="0" fieldid="627272811">'
                 '<hp:parameters cnt="3" name=""><hp:integerParam name="Prop">9</hp:integerParam>'
                 '<hp:stringParam name="Command" xml:space="preserve">Clickhere:set:51:Direction:wstring:9:'
                 '이름을 입력하세요 HelpState:wstring:0:  </hp:stringParam>'
                 '<hp:stringParam name="Direction">이름을 입력하세요</hp:stringParam></hp:parameters>'
                 '</hp:fieldBegin></hp:ctrl></hp:run><hp:run><hp:t> 이름을 입력하세요 </hp:t></hp:run>'
                 '<hp:run><hp:ctrl><hp:fieldEnd beginIDRef="7" fieldid="627272811"/></hp:ctrl>')
        command = guide.replace('<hp:stringParam name="Direction">이름을 입력하세요</hp:stringParam>', '')
        for body in (command, guide.replace('dirty="0"', 'dirty="1"'), guide.replace(" 이름을 입력하세요 ", " ")):
            make_hwpx(self.src, [p("", body)])
            self.assertEqual(self.fill([item])[0], 0)
        memo = guide.replace('name="Direction"', 'name="HelpState"').replace('name="Command"', 'name="Other"')
        make_hwpx(self.src, [p("", memo)])
        self.assertEqual(self.fill([item])[1]["results"][0]["error"], "not_empty")
        make_hwpx(self.src, [p("", guide.replace("> 이름을 입력하세요 <", ">기존 성명<"))])
        self.assertEqual(self.fill([item])[1]["results"][0]["error"], "not_empty")
        make_hwpx(self.src, [p("", guide)])
        code, rep, out = self.fill([item])
        self.assertEqual(code, 0, rep)
        os.replace(out, self.src)
        self.assertEqual(self.fill([dict(item, value="이신규")])[1]["results"][0]["error"], "not_empty")
        self.assertEqual(self.fill([dict(item, value="이신규", overwrite=True)])[0], 0)

    def test_field_inline_direction(self):
        def form(shown, guide):
            begin = ('<hp:ctrl><hp:fieldBegin id="7" type="CLICK_HERE" name="점검대상">'
                     f'<hp:parameters><hp:stringParam name="Direction">{guide}</hp:stringParam></hp:parameters>'
                     '</hp:fieldBegin></hp:ctrl></hp:run><hp:run>')
            end = '</hp:run><hp:run><hp:ctrl><hp:fieldEnd beginIDRef="7"/></hp:ctrl>'
            make_hwpx(self.src, [p("뒤", begin + f"<hp:t>{shown}</hp:t>" + end)])

        item = {"name": "점검대상", "kind": "field", "value": "교량"}
        for space, char in ((" ", " "), ("<hp:fwSpace/>", " "), ("<hp:nbSpace/>", " "),
                            ("<hp:tab/>", "\t"), ("<hp:lineBreak/>", "\n"), ("<hp:hyphen/>", "-")):
            with self.subTest(space=space):
                shown = "취약" + space + "시설"
                before = "취약" + char + "시설"
                form(shown, "취약-시설" if char == "-" else "취약 시설")
                # 표시 글자 수가 달라도 바로 뒤의 글자는 누름틀과 겹치지 않는다.
                code, rep, out = self.fill([item, {"find": "뒤", "value": "옆"}])
                self.assertEqual(code, 0, rep)
                self.assertEqual(rep["results"][0]["before"], before)
                self.assertEqual(hwpx_core.load(out).paragraphs[0].text, "교량옆")
                form(shown, "취약시설")
                for target in (item, {"find": "시설", "value": "지역"}):
                    code, rep, out = self.fill([target])
                    self.assertEqual((code, rep["results"][0].get("error")), (1, "not_empty"))
                    self.assertFalse(os.path.exists(out))
                code, rep, out = self.fill([dict(item, overwrite=True)])
                self.assertEqual(code, 0, rep)
                self.assertEqual(rep["results"][0]["before"], before)
                self.assertEqual(hwpx_core.load(out).paragraphs[0].text, "교량뒤")

    def test_field_whitespace_runs(self):
        field = FIELD_P.replace('name="신청인"/>', 'name="신청인"><hp:parameters>'
                                '<hp:stringParam name="Direction"> 취약   시설 </hp:stringParam>'
                                '</hp:parameters></hp:fieldBegin>')
        make_hwpx(self.src, [field.replace("여기에 이름 입력", " 취약<hp:tab/><hp:nbSpace/>시설  ")])
        code, rep, out = self.fill([{"find": "시설", "value": "지역"}])
        self.assertEqual(code, 0, rep)
        self.assertEqual(hwpx_core.load(out).paragraphs[0].text, "신청인:  취약\t 지역   님")

    def test_find_respects_field_protection(self):
        item = {"find": "여기에 이름 입력", "value": "새 이름"}
        self.assertEqual(self.fill([item])[1]["results"][0]["error"], "not_empty")
        item["overwrite"] = True
        code, rep, out = self.fill([item])
        self.assertEqual(code, 0, rep)
        with zipfile.ZipFile(out) as z:
            root = ET.fromstring(z.read("Contents/section0.xml"))
            self.assertEqual(hwpx_core.first_desc(root, "fieldBegin").get("dirty"), "1")
        make_hwpx(self.src, [FIELD_P.replace("CLICK_HERE", "HYPERLINK")])
        self.assertEqual(self.fill([item])[1]["results"][0]["error"], "unsupported")

    def test_field_stack(self):
        def begin(i):
            return f'<hp:ctrl><hp:fieldBegin id="{i}" type="CLICK_HERE" name="이름"/></hp:ctrl>'

        def end(i):
            return f'<hp:ctrl><hp:fieldEnd beginIDRef="{i}"/></hp:ctrl>'

        starts = "".join(begin(i) for i in range(1000))
        for body in (starts + "<hp:t>x</hp:t>" * 1000, end(1), begin(1) + begin(2) + end(1) + end(2),
                     begin(1) + begin(1) + end(1) + end(1)):
            make_hwpx(self.src, [p("", body)])
            code, text = run_fill("slots", self.src, "--max-items", "1", "--format", "json")
            self.assertEqual((code, json.loads(text)["error"]), (1, "unsupported"))
            self.assertIn("필드", text)
        make_hwpx(self.src, [p("", starts + "<hp:t>x</hp:t>" * 1000 + "".join(end(i) for i in reversed(range(1000))))])
        ed = hwpx_fill.Editor(self.src, hwpx_core.load(self.src))
        self.assertEqual(sum(map(len, ed.field_spans.values())), 1)
        self.assertEqual(self.fill([{"find": "x", "overwrite": True, "value": "Y"}])[1]["results"][0]["error"], "unsupported")

    def test_adjacent_fields_in_document_order(self):
        body = "".join(f'<hp:ctrl><hp:fieldBegin type="CLICK_HERE" name="{name}" id="{i}"/></hp:ctrl>'
                       f'<hp:t/><hp:ctrl><hp:fieldEnd beginIDRef="{i}"/></hp:ctrl>'
                       for i, name in enumerate(("성명", "부서")))
        make_hwpx(self.src, [p("", body + "<hp:t>전화</hp:t>")])
        items = [{"name": "성명", "value": "홍길동"}, {"name": "부서", "value": "총무과"}, {"find": "전화", "value": "연락처"}]
        for order in (items, items[::-1]):
            code, report, out = self.fill(order)
            self.assertEqual(code, 0, report)
            self.assertEqual(hwpx_core.load(out).paragraphs[0].text, "홍길동총무과연락처")

    def test_duplicate_slot_names(self):
        rows = "<hp:tr>" + cell(0, 0, name="성명") + "</hp:tr>"
        make_hwpx(self.src, [p("", table(1, 1, rows)) * 2 + FIELD_P * 2])
        for limit in (1, 2):
            code, text = run_fill("slots", self.src, "--format", "json", "--max-items", str(limit))
            self.assertEqual(code, 0, text)
            slots = json.loads(text)
            items = [c["fill"] for c in slots["named_cells"]]
            self.assertEqual([c["cell"] for c in items], ["표 1 (1,1)", "표 2 (1,1)"][:limit])
            for f in slots["click_fields"]:
                self.assertIsNone(f["fill"])
                self.assertIn("nth", f["message"])
            self.assertEqual(self.fill([dict(c, value="이름") for c in items])[0], 0)
        self.assertIn("이름으로 지정할 수 없습니다", run_fill("slots", self.src)[1])

    def test_refuse_clamped_table(self):
        cells = "".join(cell(0, i, name="신청인" if i == 256 else "") for i in range(257))
        make_hwpx(self.src, [p("", table(1, 257, "<hp:tr>" + cells + "</hp:tr>")) + FORM_BODY])
        code, rep, out = self.fill([{"name": "신청인", "kind": "cell", "value": "x"},
                                    {"cell": "표 1 (1,256)", "value": "y"},
                                    {"label": "성명", "table": 2, "value": "정상"}], "--partial")
        self.assertEqual(code, 0, rep)
        self.assertEqual([r.get("error") for r in rep["results"]], ["table_mismatch", "table_mismatch", None])
        doc = hwpx_core.load(out)
        self.assertEqual([c["text"] for c in doc.tables[0].cells[-2:]], ["", ""])
        self.assertEqual(doc.tables[1].grid()[0][1], "정상")

    def test_illegal_fill_strings(self):
        for key in ("value", "find", "name"):
            code, rep, out = self.fill([{"find": "신청서", "value": "a", key: "\ud800"}])
            self.assertEqual(code, 1)
            self.assertIn(key, rep["message"])
            self.assertIn("U+D800", rep["message"])
            self.assertFalse(os.path.exists(out))

    def test_all_uses_slot_filter(self):
        make_hwpx(self.src, [p("□ 주요 일정") + p("응답 □ 가 □ 나<hp:lineBreak/>□ 주의") + p("이름 ○○○ / 부서 ○○ / 직급 ○○")])
        items = [{"find": "○○", "all": True, "value": "행정"}, {"find": "□", "all": True, "value": "■"}]
        code, rep, out = self.fill(items)
        self.assertEqual(code, 0, rep)
        self.assertEqual([r["count"] for r in rep["results"]], [2, 2])
        self.assertEqual([x.text for x in hwpx_core.load(out).paragraphs],
                         ["□ 주요 일정", "응답 ■ 가 ■ 나\n□ 주의", "이름 ○○○ / 부서 행정 / 직급 행정"])
        self.assertEqual(self.fill([dict(items[0], literal=True)])[1]["results"][0]["count"], 3)

    def test_hyphen_checkbox_and_date_limit(self):
        make_hwpx(self.src, [p("<hp:hyphen/> □ 예 □ 아니오") + p("접수    년    월    일")
                             + p("제목<hp:lineBreak/><hp:fwSpace/>□ 글머리")])
        doc = hwpx_core.load(self.src)
        marks = hwpx_fill.collect_slots(doc, 10)["placeholders"]
        self.assertEqual([(m["kind"], m["nth"]) for m in marks],
                         [("체크박스", 1), ("날짜 빈칸", None), ("체크박스", 2)])
        for n in range(4):
            limited = hwpx_fill.collect_slots(doc, n)
            self.assertEqual(limited["placeholders"], marks[:n])
            self.assertEqual(limited["omitted"]["placeholders"], 3 - n)
        code, report, out = self.fill([{"find": "□", "all": True, "value": "■"}])
        self.assertEqual(code, 0, report)
        self.assertEqual(report["results"][0]["count"], 2)
        self.assertEqual(hwpx_core.load(out).paragraphs[0].text, "- ■ 예 ■ 아니오")

    def test_checkboxes_match_reader(self):
        make_hwpx(self.src, [p("☐ 선택<hp:lineBreak/>  ☑ 확인") + p("✔ 제출") + p("□ 제목") + p("■ 제목") + p("기타 ☐")])
        counts = hwpx_analyze.structure(hwpx_core.load(self.src))["summary"]["placeholders"]
        marks = json.loads(run_fill("slots", self.src, "--format", "json")[1])["placeholders"]
        self.assertEqual(len(marks), counts["체크박스"])
        self.assertCountEqual([m["text"] for m in marks], list("☐☑✔☐"))
        code, report, out = self.fill([{"find": c, "value": "V", "all": True} for c in "☐☑✔"])
        self.assertEqual(code, 0, report)
        self.assertEqual(sum(r["count"] for r in report["results"]), counts["체크박스"])

    def test_all_many_runs(self):
        make_hwpx(self.src, ["<hp:p>" + "<hp:run><hp:t>항목 ○○ </hp:t></hp:run>" * 4000 + "</hp:p>"])
        start = time.monotonic()
        code, report, out = self.fill([{"find": "○○", "all": True, "value": "임시"}])
        self.assertLess(time.monotonic() - start, 5.0)
        self.assertEqual(code, 0, report)
        self.assertEqual(report["results"][0]["count"], 4000)
        self.assertEqual(hwpx_core.load(out).paragraphs[0].text.count("임시"), 4000)

    def test_argument_errors(self):
        for args in (("fill", self.src, "--format", "json"), ("slots", self.src, "--format=json", "--max-items", "-1")):
            code, text = run_fill(*args)
            report = json.loads(text)
            self.assertEqual((code, report["ok"], report["error"]), (1, False, "bad_arguments"))
            self.assertIn("확인", report["message"])
        for items in ([], {"fills": []}):
            code, report, out = self.fill(items, "--partial")
            self.assertEqual((code, report["ok"], report["error"]), (1, False, "bad_values"))
            self.assertFalse(os.path.exists(out))

    def test_target_validation(self):
        cases = [{"label": "성명", "table": 0}, {"label": "성명", "table": -1},
                 {"name": "없음", "find": "신청서"}, {"label": "소속", "cell": "표 1 (1,4)"},
                 {"label": " : ： "}, {}, {"name": "신청인", "kind": "unknown"},
                 {"find": "○○○", "table": 2}, {"cell": "표 1 (1,2)", "table": 2}, {"name": "신청인", "table": 1},
                 {"label": "성명", "nth": 1}, {"name": "신청인", "all": False}, {"cell": "표 1 (1,2)", "literal": True},
                 {"find": "신청서", "kind": "cell"}, {"find": "신청서", "tabel": 2}]
        code, rep, out = self.fill([dict(c, value="x") for c in cases])
        self.assertEqual(code, 1)
        self.assertEqual([r["error"] for r in rep["results"]], ["bad_target"] * len(cases))
        self.assertFalse(os.path.exists(out))

    def test_hidden_comment_cell_nth_and_preview(self):
        # 실제 학습지처럼 이름 앞에 같은 괄호가 든 숨은 설명을 붙인다.
        blank = "(          )"
        note = ("<hp:hiddenComment><hp:subList>" + p("교사용 &#xBA54;모 · 이름 : " + blank)
                + "<!-- 원본 유지 --></hp:subList></hp:hiddenComment>")
        name = cell(0, 1, "이름 : " + blank, inner="<hp:ctrl>" + note + "</hp:ctrl>")
        make_hwpx(self.src, [p("", table(1, 2, "<hp:tr>" + cell(0, 0, "번호 (    )") + name + "</hp:tr>"))])
        marks = hwpx_fill.collect_slots(hwpx_core.load(self.src), 20)["placeholders"]
        self.assertEqual([(m["total"], m["where"]) for m in marks if m["text"] == blank], [(1, "표 1 (1,2)")])
        for find, value, expected in [(blank, "홍길동", "이름 : 홍길동"), ("(    )", "7", "이름 : " + blank)]:
            code, report, out = self.fill([{"find": find, "value": value, "nth": 1}])
            self.assertEqual(code, 0, report)
            self.assertEqual(hwpx_core.load(out).tables[0].grid()[0][1], expected)
            self.assertEqual(report["check"]["placeholders_left"], 1)
            with zipfile.ZipFile(out) as z:
                self.assertEqual(z.read("Contents/section0.xml").count(note.encode()), 1)
                plain = z.read("Preview/PrvText.txt").decode()
                self.assertNotIn("교사용", plain)
                self.assertIn(value, plain)

    def test_hidden_comment_click_field(self):
        begin = ('<hp:ctrl><hp:fieldBegin id="7" type="CLICK_HERE" name="신청인" dirty="0" fieldid="627272811">'
                 '<hp:parameters><hp:stringParam name="Direction">○○</hp:stringParam></hp:parameters>'
                 '</hp:fieldBegin></hp:ctrl></hp:run><hp:run>')
        end = '</hp:run><hp:run><hp:ctrl><hp:fieldEnd beginIDRef="7" fieldid="627272811"/></hp:ctrl>'
        guide = "<hp:t>○○</hp:t>"
        left = ("<hp:ctrl><hp:hiddenComment><hp:subList>" + p("교사용 &#xBA54;모 앞 ○○")
                + "</hp:subList></hp:hiddenComment></hp:ctrl>")
        right = left.replace("앞", "뒤")
        for parts in ((begin, left, guide, end), (begin, guide, right, end), (begin, left, guide, right, end),
                      (left, begin, guide, end), (begin, guide, end, right)):
            make_hwpx(self.src, [p("", "".join(parts))])
            for target in ({"name": "신청인"}, {"find": "○○"}):
                with self.subTest(parts=parts, target=target):
                    code, report, out = self.fill([dict(target, value="홍길동")])
                    self.assertEqual(code, 0, report)
                    with zipfile.ZipFile(out) as z:
                        xml = z.read("Contents/section0.xml").decode()
                        self.assertEqual(z.read("Preview/PrvText.txt").decode(), "홍길동")
                    self.assertEqual(hwpx_core.first_desc(ET.fromstring(xml), "fieldBegin").get("dirty"), "1")
                    keys = {begin: "<hp:fieldBegin ", guide: "<hp:t>홍길동</hp:t>", end: "<hp:fieldEnd "}
                    order = [xml.index(keys.get(part, part)) for part in parts]
                    self.assertEqual(order, sorted(order))
                    self.assertEqual(xml.count("<hp:hiddenComment>"), len(parts) - 3)

    def test_hidden_comment_inside_placeholder(self):
        note = "<hp:ctrl><hp:hiddenComment><hp:subList>" + p("비공개 ○○") + "</hp:subList></hp:hiddenComment></hp:ctrl>"
        make_hwpx(self.src, [p("○ 뒤", "<hp:t>앞 ○</hp:t>" + note)])
        marks = hwpx_fill.collect_slots(hwpx_core.load(self.src), 10)["placeholders"]
        self.assertEqual([m["text"] for m in marks], ["○○"])
        code, report, out = self.fill([dict(marks[0]["fill"], value="홍길동")])
        self.assertEqual(code, 0, report)
        with zipfile.ZipFile(out) as z:
            self.assertIn("<hp:t>앞 홍길동</hp:t>" + note + "<hp:t> 뒤</hp:t>", z.read("Contents/section0.xml").decode())
            self.assertEqual(z.read("Preview/PrvText.txt").decode(), "앞 홍길동 뒤")
        # 같은 부호에 책갈피까지 들어 있으면 여전히 경계다.
        mixed = note.replace("</hp:ctrl>", "<hp:bookmark/></hp:ctrl>")
        make_hwpx(self.src, [p("○ 뒤", "<hp:t>앞 ○</hp:t>" + mixed)])
        self.assertEqual(self.fill([{"find": "○○", "value": "김"}])[1]["results"][0]["error"], "not_found")

    def test_hidden_comment_byte_verification(self):
        note = "<hp:ctrl><hp:hiddenComment><hp:subList>" + p("&#65;") + "</hp:subList></hp:hiddenComment></hp:ctrl>"
        make_hwpx(self.src, [p("번호 ○○", note)])
        serialize = hwpx_fill.Editor.serialize

        def changed(ed, name):
            return serialize(ed, name).replace(b"&#65;", b"A")

        # 다시 읽은 글자가 같아도 숨은 설명의 원본 바이트와 다르면 저장하지 않는다.
        with mock.patch.object(hwpx_fill.Editor, "serialize", changed):
            code, report, out = self.fill([{"find": "○○", "value": "7"}])
        self.assertEqual((code, report["error"], report["saved"]), (2, "save_failed", None))
        self.assertFalse(os.path.exists(out))

    def test_hidden_comment_tables_and_fields(self):
        hidden = table(1, 2, "<hp:tr>" + cell(0, 0, "비공개") + cell(0, 1, name="숨은칸") + "</hp:tr>")
        note = ("<hp:hiddenComment><hp:subList>" + p("○○", hidden) + FIELD_P
                + "</hp:subList></hp:hiddenComment>")
        row = ("<hp:tr>" + cell(0, 0, "성명") + cell(0, 1, name="성명값", inner="<hp:ctrl>" + note + "</hp:ctrl>")
               + "</hp:tr>")
        make_hwpx(self.src, [p("", table(1, 2, row))])
        slots = hwpx_fill.collect_slots(hwpx_core.load(self.src), 20)
        self.assertEqual([c["name"] for c in slots["named_cells"]], ["성명값"])
        self.assertEqual([c["label"] for c in slots["empty_cells"]], ["성명"])
        self.assertFalse(slots["click_fields"] or slots["placeholders"])
        for target in ({"label": "비공개"}, {"cell": "표 2 (1,2)"}, {"name": "숨은칸"}, {"name": "신청인"},
                       {"find": "○○", "all": True, "literal": True}):
            code, report, _ = self.fill([dict(target, value="오입력", overwrite=True)])
            self.assertEqual((code, report["results"][0]["error"]), (1, "not_found"), target)
        for target in ({"label": "성명"}, {"cell": "표 1 (1,2)"}, {"name": "성명값"}):
            code, report, out = self.fill([dict(target, value="홍길동\n김영희")])
            self.assertEqual(code, 0, report)
            self.assertEqual(report["check"]["empty_cells_left"], 0)
            self.assertEqual(report["check"]["placeholders_left"], 0)
            with zipfile.ZipFile(out) as z:
                self.assertEqual(z.read("Contents/section0.xml").count(note.encode()), 1)
                self.assertNotIn("비공개", z.read("Preview/PrvText.txt").decode())

    def test_hidden_comment_nested_areas(self):
        def area(tag, body):
            return f"<hp:ctrl><hp:{tag}><hp:subList>{body}</hp:subList></hp:{tag}></hp:ctrl>"

        note = area("hiddenComment", p("비공개 ○○", area("hiddenComment", p("안쪽 ○○"))
                                        + area("footNote", p("숨은 각주 ○○"))))
        box = "<hp:rect><hp:drawText><hp:subList>" + p("상자 ○○", note) + "</hp:subList></hp:drawText></hp:rect>"
        areas = "".join(area(tag, p("○○", note)) for tag in ("header", "footer", "footNote", "endNote"))
        make_hwpx(self.src, [p("", areas + box)])
        marks = hwpx_fill.collect_slots(hwpx_core.load(self.src), 20)["placeholders"]
        self.assertEqual([m["where"] for m in marks], ["글상자 1", "머리말", "꼬리말", "각주 1", "미주 1"])
        self.assertEqual([m["nth"] for m in marks], [1, 2, 3, 4, 5])
        code, report, out = self.fill([{"find": "○○", "all": True, "value": "완료"}])
        self.assertEqual(code, 0, report)
        self.assertEqual(report["results"][0]["count"], 5)
        self.assertEqual(report["check"]["placeholders_left"], 0)
        with zipfile.ZipFile(out) as z:
            self.assertEqual(z.read("Contents/section0.xml").count(note.encode()), 5)
            plain = z.read("Preview/PrvText.txt").decode()
            self.assertEqual(plain.count("완료"), 5)
            self.assertNotIn("○○", plain)

    def test_refresh_preview(self):
        self.src = fixture("bodojaryo-reference.hwpx")
        code, rep, out = self.fill([{"find": "철도의 날", "all": True, "value": "기념일"}])
        self.assertEqual(code, 0, rep)
        with zipfile.ZipFile(out) as z:
            self.assertNotIn("Preview/PrvImage.png", z.namelist())
            text = z.read("Preview/PrvText.txt").decode()
            self.assertNotIn("철도의 날", text)
            self.assertEqual(text.count("기념일"), 2)
            self.assertIsNone(z.testzip())

    def test_cell_preserves_controls(self):
        def ctrl(body):
            return "<hp:ctrl>" + body + "</hp:ctrl>"

        bookmark = ctrl('<hp:bookmark name="서명"/>')
        number = ctrl('<hp:autoNum numType="PAGE"><hp:autoNumFormat type="DIGIT"/></hp:autoNum>')
        note = ctrl("<hp:footNote><hp:subList>" + p("중복 지원 불가") + "</hp:subList></hp:footNote>")
        for i, (inner, value, order) in enumerate([
                (bookmark, "홍길동", ["bookmark", "t"]), (number, "1", ["autoNum", "t"]),
                (note + "<hp:t>견본</hp:t>", "300원", ["footNote", "t"]),
                ("<hp:t>견본</hp:t>" + note, "500원", ["t", "footNote"]),
                (note, "금액", ["footNote", "t"])]):
            with self.subTest(i=i):
                row = "<hp:tr>" + cell(0, 0, name="값", inner=inner) + "</hp:tr>"
                body = p("", table(1, 1, row))
                if i == 1:
                    body = p("", ctrl("<hp:footer><hp:subList>" + body + "</hp:subList></hp:footer>"))
                make_hwpx(self.src, [body])
                target = {"cell": "표 1 (1,1)"} if i < 2 else {"name": "값", "kind": "cell"}
                code, report, out = self.fill([dict(target, value=value, overwrite=i in (2, 3))])
                self.assertEqual(code, 0, report)
                self.assertEqual(report["results"][0]["before"], "견본" if i in (2, 3) else "")
                with zipfile.ZipFile(out) as z:
                    root = ET.fromstring(z.read("Contents/section0.xml"))
                para = hwpx_core.first_desc(hwpx_core.first_desc(root, "tc"), "p")
                self.assertEqual(hwpx_fill.paragraph_text(para), value)
                self.assertEqual([hwpx_core.local((c[0] if hwpx_core.local(c.tag) == "ctrl" else c).tag)
                                  for run in para for c in run], order)
                if i >= 2:
                    self.assertEqual([n["text"] for n in hwpx_core.load(out).notes], ["중복 지원 불가"])

    def test_multiline_cell_control_order(self):
        start = '<hp:ctrl><hp:newNum/><hp:pageNum/><hp:indexmark/></hp:ctrl>'
        end = ('<hp:ctrl><hp:endNote><hp:subList>' + p("미주 본문") + '</hp:subList></hp:endNote>'
               '<hp:hiddenComment/><hp:futureControl key="보존"/></hp:ctrl>')
        inner = start + '<hp:t>앞</hp:t></hp:run><hp:run charPrIDRef="9">' + end + '<hp:t>뒤</hp:t>'
        row = "<hp:tr>" + cell(0, 0, "항목") + cell(0, 1, inner=inner) + "</hp:tr>"
        make_hwpx(self.src, [p("", table(1, 2, row))])
        code, report, out = self.fill([{"label": "항목", "value": "하나\n둘\n셋", "overwrite": True}])
        self.assertEqual(code, 0, report)
        with zipfile.ZipFile(out) as z:
            root = ET.fromstring(z.read("Contents/section0.xml"))
        tc = hwpx_core.children(hwpx_core.first_desc(root, "tr"), "tc")[1]
        paras = hwpx_core.children(hwpx_core.first_child(tc, "subList"), "p")
        self.assertEqual([hwpx_fill.paragraph_text(q) for q in paras], ["하나", "둘", "셋"])
        self.assertEqual([[hwpx_core.local(n.tag) for r in q for c in r for n in c] for q in paras],
                         [["newNum", "pageNum", "indexmark"], [], ["endNote", "hiddenComment", "futureControl"]])
        self.assertEqual(paras[-1][-1].get("charPrIDRef"), "9")
        self.assertEqual(hwpx_core.first_desc(tc, "futureControl").get("key"), "보존")
        self.assertEqual(hwpx_core.load(out).notes[0]["text"], "미주 본문")

    def test_cell_control_guard_and_verification(self):
        item = {"cell": "표 1 (1,1)", "value": "새 값", "overwrite": True}
        row = "<hp:tr>" + cell(0, 0, "앞<hp:ctrl><hp:bookmark/></hp:ctrl>뒤") + "</hp:tr>"
        make_hwpx(self.src, [p("", table(1, 1, row))])
        code, report, out = self.fill([item])
        self.assertEqual((code, report["results"][0]["error"]), (1, "has_objects"))
        self.assertIn("find", report["results"][0]["message"])
        self.assertFalse(os.path.exists(out))
        # 두 칸 사이에서 종류만 맞바꿔도 전체 개수와 글자는 같다. 칸별로 검증해야 한다.
        row = ("<hp:tr>" + cell(0, 0, inner="<hp:ctrl><hp:bookmark/></hp:ctrl>")
               + cell(0, 1, inner="<hp:ctrl><hp:autoNum/></hp:ctrl>") + "</hp:tr>")
        make_hwpx(self.src, [p("", table(1, 2, row))])
        serialize = hwpx_fill.Editor.serialize

        def swapped(ed, name):
            return serialize(ed, name).replace(b"bookmark", b"TEMP").replace(b"autoNum", b"bookmark").replace(
                b"TEMP", b"autoNum")

        with mock.patch.object(hwpx_fill.Editor, "serialize", swapped):
            code, report, out = self.fill([item, dict(item, cell="표 1 (1,2)")])
        self.assertEqual((code, report["error"], report["saved"]), (2, "save_failed", None))
        self.assertFalse(os.path.exists(out))

    def test_multiline_cell_ids(self):
        make_hwpx(self.src, [p("", table(1, 1, "<hp:tr>" + cell(0, 0).replace("<hp:p ", '<hp:p id="1001" ') + "</hp:tr>"))])
        code, rep, out = self.fill([{"cell": "표 1 (1,1)", "value": "하나\n둘\n셋"}])
        self.assertEqual(code, 0, rep)
        with zipfile.ZipFile(out) as z:
            root = ET.fromstring(z.read("Contents/section0.xml"))
        ids = [e.get("id") for e in root.iter() if hwpx_core.local(e.tag) == "p" and e.get("id")]
        self.assertEqual(len(set(ids)), 3)

    def test_field_ranges_and_breaks(self):
        item = {"name": "신청인", "value": "가\n나", "overwrite": True}
        for body in (FIELD_P.replace('beginIDRef="7"', 'beginIDRef="8"'),
                     FIELD_P.replace("여기에 이름 입력", "첫째</hp:t></hp:run></hp:p><hp:p><hp:run><hp:t>둘째")):
            make_hwpx(self.src, [body])
            self.assertEqual(self.fill([item])[1]["results"][0]["error"], "unsupported")
        make_hwpx(self.src, [FIELD_P])
        code, rep, out = self.fill([item])
        self.assertEqual(code, 0, rep)
        with zipfile.ZipFile(out) as z:
            self.assertIn("가<hp:lineBreak />나", z.read("Contents/section0.xml").decode())

    def test_bad_package_and_io(self):
        args = [{"find": "신청서", "value": "x"}]
        for part, data in (("mimetype", None), ("Contents/header.xml", None), ("Contents/header.xml", b"<bad>"),
                           ("settings.xml", b"<bad>"), ("Contents/content.hpf", b"<bad>"),
                           ("Contents/section0.xml", b"ns0")):
            with zipfile.ZipFile(io.BytesIO(self.src_bytes)) as a, zipfile.ZipFile(self.src, "w") as b:
                for name in a.namelist():
                    if name != part:
                        b.writestr(name, a.read(name))
                if data is not None:
                    b.writestr(part, a.read(part).replace(b"hp:", b"ns0:").replace(b"xmlns:hp=", b"xmlns:ns0=")
                               if data == b"ns0" else data)
            code, rep, out = self.fill(args)
            self.assertEqual(code, 2, (part, rep))
            self.assertIn("결과 파일", rep["message"])
            self.assertFalse(os.path.exists(out))
        make_hwpx(self.src, [FORM_BODY])
        with zipfile.ZipFile(self.src, "a") as z:
            z.writestr("BinData/pic.png", b"binary payload")
        with open(self.src, "rb") as fh:
            data = fh.read()
        # ZIP 중앙 디렉터리의 암호화 플래그와 실제 바이트 손상을 따로 검사한다.
        pos = data.rindex(b"PK\x01\x02") + 8
        for damaged in (data.replace(b"binary payload", b"broken payload"), data[:pos] + b"\x01" + data[pos+1:]):
            with open(self.src, "wb") as fh:
                fh.write(damaged)
            code, rep, out = self.fill(args)
            self.assertEqual(code, 2, rep)
            self.assertFalse(os.path.exists(out))
        make_hwpx(self.src, [FORM_BODY])
        with mock.patch.object(hwpx_fill.tempfile, "mkstemp", side_effect=PermissionError("권한 없음")):
            self.assertEqual(self.fill(args)[0], 2)
        code, rep, out = self.fill(args, "--preview", os.path.join(self.src, "p.html"))
        self.assertEqual((code, rep["error"], rep["saved"]), (2, "preview_failed", os.path.realpath(out)))
        self.assertTrue(zipfile.is_zipfile(out))

    def test_fill_targets_and_reopen(self):
        code, rep, out = self.fill([
            {"label": "성명", "table": 1, "value": "홍길동"},
            {"cell": "표 1 (2,2)", "value": "010-0000-0000\n(내선 123)"},
            {"name": "소속값", "value": "행정과"},
            {"name": "신청인", "value": "김일해", "overwrite": True},
            {"find": "○○○", "value": "박주무"},
            {"find": "□ 예", "value": "■ 예"},
            {"find": "○○○", "value": "둘째", "nth": 2},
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
            self.assertEqual(a.namelist() + ["Preview/PrvText.txt"], b.namelist())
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
        self.assertTrue(rep["ok"])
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
                         ["bad_target"] * 5)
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
        self.assertEqual([r.get("error") for r in json.loads(text)["results"]], ["not_found", "bad_target"])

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
    def test_writer_file_discovery(self):
        guide = Path(ROOT, "skill", "hwpx-writer", "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("-mmin", guide)
        self.assertNotIn("find / ", guide)
        self.assertIn(r'find . -type f \( -iname "*.hwpx" -o -iname "*.hwp" \)', guide)
        self.assertLess(guide.index("find /mnt/user-data/uploads"), guide.index("find . -type f"))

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
