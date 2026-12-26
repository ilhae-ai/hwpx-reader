"""hwpx-writer 새 문서 만들기(hwpx_new) 테스트.

실행: python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "skill", "hwpx-writer", "scripts"))
sys.path.insert(0, os.path.join(ROOT, "skill", "hwpx-reader", "scripts"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hwpx_core  # noqa: E402
import hwpx_new  # noqa: E402
from test_hwpx_read import HEADER_XML, cell, make_hwpx, p, table  # noqa: E402

REPORT_CONTENT = {
    "title": "시험 보고서",
    "blocks": [
        {"style": "제목", "text": "시험 보고서 제목"},
        {"style": "날짜", "text": "2026. 12."},
        {"style": "쪽나눔"},
        {"style": "장", "text": "Ⅰ. 개요"},
        {"style": "절", "번호": "1", "text": "배경"},
        {"style": "□", "text": "첫째 항목"},
        {"style": "ㅇ", "text": "세부 내용\n둘째 줄"},
        {"style": "-", "text": "하위 내용"},
        {"style": "*", "text": "주석"},
        {"style": "결론", "text": "결론 문장"},
        {"style": "표", "header": ["구분", "내용", "비고"], "rows": [["가", "나", "다"], ["라", "마"]],
         "widths": [1, 3, 1]},
        {"style": "본문", "text": "끝 문단"},
    ],
}


def hwpx_preview_text(path):
    import hwpx_preview
    html_text, _ = hwpx_preview.render(path)
    return html_text


def run_new(*argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = hwpx_new.main(list(argv))
    return code, buf.getvalue()


class BuiltinReport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = os.path.join(self.tmp.name, "보고서.hwpx")

    def tearDown(self):
        self.tmp.cleanup()

    def test_table_cost_before_cloning(self):
        def sparse(rows, cols):
            return {"style": "표", "rows": [["가"] * cols] + [[] for _ in range(rows - 1)]}

        # 축약형 빈칸 64,000개는 실제 태그 한도 안이다. 원래 세 입력의 사전 계산을 모두 확인한다.
        for blocks in ([sparse(1000, 64)], [sparse(500, 64)] * 2,
                       [{"style": "본문", "text": "먼저"}, sparse(250, 256)]):
            builder = hwpx_new.Builder(hwpx_new.Template(hwpx_new.resolve_template("보고서")))
            with mock.patch.object(hwpx_new.copy, "deepcopy", side_effect=AssertionError("검사 전 복제")):
                for block in blocks:
                    builder.plan(block)
            self.assertLessEqual(builder.tags, hwpx_core.MAX_XML_TAGS)
            self.assertGreaterEqual(builder.tags, 64000 * 13)
        # 같은 모양으로 한도를 실제로 넘기는 경우에는 첫 블록도 생성하지 않는다.
        for blocks in ([sparse(1200, 64)], [sparse(600, 64)] * 2,
                       [{"style": "본문", "text": "먼저"}, sparse(301, 256)]):
            with mock.patch.object(hwpx_new.copy, "deepcopy", side_effect=AssertionError("검사 전 복제")):
                with self.assertRaises(hwpx_core.HwpxError) as cm:
                    hwpx_new.make("보고서", {"blocks": blocks}, self.out)
            self.assertEqual(cm.exception.code, "too_complex")
            self.assertIn("줄여", cm.exception.message)
            self.assertFalse(os.path.exists(self.out))
        # 태그가 적어도 큰 속성이 있는 본문 칸은 바이트 한도를 먼저 넘는다.
        tpl = os.path.join(self.tmp.name, "큰칸.hwpx")
        body = cell(1, 0).replace("<hp:tc>", '<hp:tc name="' + "x" * 90000 + '">')
        make_hwpx(tpl, [p("", table(2, 1, "<hp:tr>" + cell(0, 0, "{{@표}}") + "</hp:tr><hp:tr>" +
                                   body + "</hp:tr>"))])
        with mock.patch.object(hwpx_new.copy, "deepcopy", side_effect=AssertionError("검사 전 복제")):
            with self.assertRaises(hwpx_core.HwpxError) as cm:
                hwpx_new.make(tpl, {"blocks": [sparse(100, 10)]}, self.out)
        self.assertEqual(cm.exception.code, "too_large")
        self.assertFalse(os.path.exists(self.out))
        data = {"blocks": [sparse(300, 10)]}
        self.assertTrue(hwpx_new.make("보고서", data, self.out)["ok"])
        grid = hwpx_core.load(self.out).tables[-1].grid()
        self.assertEqual(grid, [["가"] * 10] + [[""] * 10] * 299)

    def test_rich_table_cost(self):
        tpl = os.path.join(self.tmp.name, "여러문단.hwpx")
        runs = "".join(f'<hp:run charPrIDRef="{i}"><hp:t>견본 {i}</hp:t></hp:run>' for i in range(12))
        para = '<hp:p>' + runs + '<hp:linesegarray><hp:lineseg textpos="0"/></hp:linesegarray></hp:p>'
        rich = cell(1, 1).replace(p(), para * 16)
        rows = ("<hp:tr>" + cell(0, 0, "{{@표}}") + "</hp:tr><hp:tr>"
                + cell(1, 0) + rich + cell(1, 2) + "</hp:tr>")
        make_hwpx(tpl, [p("", table(2, 3, rows))])
        block = {"style": "표", "header": ["항목"] * 12,
                 "rows": [["A&B\n값", "병합", "<", "", None, 0, False] + ["내용"] * 5] * 30}
        builder = hwpx_new.Builder(hwpx_new.Template(tpl))
        with mock.patch.object(hwpx_new, "set_cell_text", wraps=hwpx_new.set_cell_text) as clean:
            builder.plan(block)
            builder.plan(block)
            self.assertEqual(clean.call_count, 4)
        self.assertTrue(hwpx_new.make(tpl, {"blocks": [block, block]}, self.out)["ok"])
        with zipfile.ZipFile(self.out) as z:
            raw = z.read("Contents/section0.xml")
        self.assertNotIn(b"linesegarray", raw)
        for estimate, actual in ((builder.tags, raw.count(b"<")), (builder.size, len(raw))):
            self.assertGreaterEqual(estimate, actual)
            self.assertLessEqual(estimate, 1.5 * actual)
        self.assertEqual(hwpx_core.load(self.out).tables[0].grid()[1][:7], ["A&B\n값", "병합", "", "", "", "0", "False"])

    def test_table_cost_matches_empty_and_populated_cells(self):
        for row in ([""] * 12, ["번호", None, "값\n다음", 1, True, "A&B"] * 2):
            block = {"style": "표", "rows": [row] * 20}
            self.assertTrue(hwpx_new.make("보고서", {"blocks": [block]}, self.out)["ok"])
            with zipfile.ZipFile(self.out) as z:
                raw = z.read("Contents/section0.xml")
            builder = hwpx_new.Builder(hwpx_new.Template(hwpx_new.resolve_template("보고서")))
            with mock.patch.object(hwpx_new, "MAX_XML_TAGS", raw.count(b"<")):
                builder.plan(block)
            self.assertEqual(builder.tags, raw.count(b"<"))
            self.assertGreaterEqual(builder.size, len(raw))
            self.assertLessEqual(builder.size, 1.3 * len(raw))

    def test_sample_field_boundaries(self):
        tpl = os.path.join(self.tmp.name, "필드.hwpx")
        begin = '<hp:ctrl><hp:fieldBegin type="HYPERLINK" id="101"/></hp:ctrl>'
        end = '<hp:ctrl><hp:fieldEnd beginIDRef="101"/></hp:ctrl>'
        content = os.path.join(self.tmp.name, "입력.json")
        with open(content, "w", encoding="utf-8") as fh:
            json.dump({"blocks": [{"style": "본문", "text": "가"}]}, fh)
        for bad in (p("고정", begin) + p("{{@설명}}", end), p("{{@설명}}", begin) + p("고정", end),
                    p("{{@설명}}", begin) + p("{{@기타}}", end)):
            make_hwpx(tpl, [bad + p("{{@본문}}")])
            for args in (("roles", tpl), ("new", "--template", tpl, "--content", content, "-o", self.out)):
                code, text = run_new(*args, "--format", "json")
                self.assertEqual((code, json.loads(text)["error"]), (2, "bad_template"))
                self.assertIn("설명", text)
                self.assertFalse(os.path.exists(self.out))
        # 여러 문단에 걸친 바깥 필드와 온전히 남는 중첩 필드는 허용한다.
        intact = p("앞", begin) + p("안", begin.replace("101", "102") + end.replace("101", "102")) + p("뒤", end)
        make_hwpx(tpl, [intact + p("{{@설명}}") + p("{{@본문}}")])
        args = ("new", "--template", tpl, "--content", content, "-o", self.out, "--format", "json")
        self.assertEqual(run_new(*args)[0], 0)
        hwpx_new.Editor(self.out, hwpx_core.load(self.out))
        with open(self.out, "rb") as fh:
            saved = fh.read()

        def break_field(builder, clone):
            ET.SubElement(clone, "fieldEnd", {"beginIDRef": "101"})

        with mock.patch.object(hwpx_new.Builder, "_renumber", break_field):
            code, text = run_new(*args)
            self.assertEqual((code, json.loads(text)["error"]), (2, "bad_template"))
        with open(self.out, "rb") as fh:
            self.assertEqual(fh.read(), saved)

    def test_roles_and_new_discard_same_rows(self):
        tpl = os.path.join(self.tmp.name, "표양식.hwpx")
        data = {"blocks": [{"style": "표", "header": ["구분", "값"], "rows": [["가", "나"]]}]}
        for sep in ("<hp:tab/>", "<hp:lineBreak/>", "\t"):
            bad = "{{기관" + sep + "명}}"
            trs = ("<hp:tr>" + cell(0, 0, "{{@표}}") + cell(0, 1, bad) + "</hp:tr>"
                   + "<hp:tr>" + cell(1, 0, bad) + cell(1, 1, "{{추가}}") + "</hp:tr>")
            tbl = table(2, 2, trs)
            make_hwpx(tpl, [p("", tbl)])
            code, text = run_new("roles", tpl, "--format", "json")
            self.assertEqual(code, 0, text)
            self.assertEqual(json.loads(text)["roles"][0]["keys"], [])
            self.assertTrue(hwpx_new.make(tpl, data, self.out)["ok"])
            self.assertEqual(hwpx_core.load(self.out).tables[0].grid(), [["구분", "값"], ["가", "나"]])
            os.remove(self.out)
            for kept in (p(bad, tbl), p("", tbl) + p(bad), p("", tbl) + p("{{@본문}}" + bad)):
                make_hwpx(tpl, [kept])
                code, text = run_new("roles", tpl, "--format", "json")
                self.assertEqual((code, json.loads(text)["error"]), (2, "bad_template"))
                with self.assertRaises(hwpx_core.HwpxError) as cm:
                    hwpx_new.make(tpl, data, self.out)
                self.assertEqual(cm.exception.code, "bad_template")
                self.assertFalse(os.path.exists(self.out))

    def test_new_preview_failure_and_real_parent(self):
        base = os.path.realpath(self.tmp.name)
        os.makedirs(os.path.join(base, "대상", "하위"))
        os.symlink("대상/하위", os.path.join(base, "링크"))
        out = os.path.join(base, "링크", "..", "새 폴더", "보고서.hwpx")
        preview = out + ".html"
        report = hwpx_new.make("보고서", REPORT_CONTENT, out, preview)
        self.assertTrue(report["ok"])
        self.assertEqual(report["saved"], os.path.join(base, "대상", "새 폴더", "보고서.hwpx"))
        self.assertEqual(report["preview"], report["saved"] + ".html")
        self.assertTrue(os.path.isfile(report["preview"]))
        with mock.patch("hwpx_preview.render", side_effect=OSError("미리보기 실패")):
            failure = hwpx_new.make("보고서", REPORT_CONTENT, out, preview)
        self.assertEqual((failure["ok"], failure["error"]), (False, "preview_failed"))
        for key in ("blocks", "tables", "data_tables", "warnings", "saved", "missing_fields", "leftover_markers"):
            self.assertEqual(failure[key], report[key])

    def test_make_path_collisions(self):
        tpl = os.path.join(self.tmp.name, "원본.hwpx")
        with open(hwpx_new.resolve_template("보고서"), "rb") as fh:
            original = fh.read()
        with open(tpl, "wb") as fh:
            fh.write(original)
        alias = os.path.join(self.tmp.name, "별명.html")
        os.link(tpl, alias)
        for out, preview in ((tpl, None), (alias, None), (self.out, tpl), (self.out, alias), (self.out, self.out)):
            with self.assertRaisesRegex(hwpx_new.FillError, "같은 파일"):
                hwpx_new.make(tpl, REPORT_CONTENT, out, preview)
        self.assertFalse(os.path.exists(self.out))
        with open(tpl, "rb") as fh:
            self.assertEqual(fh.read(), original)
        ed = hwpx_new.Template(tpl).ed
        with self.assertRaises(hwpx_new.FillError):
            ed.save(alias)

    def test_content_path_collisions(self):
        content = os.path.join(self.tmp.name, "내용.json")
        data = json.dumps(REPORT_CONTENT).encode()
        with open(content, "wb") as fh:
            fh.write(data)
        for link in (None, os.link, os.symlink):
            target = content
            if link:
                target += link.__name__
                link(content, target)
            for args in (("-o", target), ("-o", self.out, "--preview", target)):
                code, text = run_new("new", "--template", "보고서", "--content", content, *args, "--format", "json")
                self.assertEqual((code, json.loads(text)["error"]), (1, "path_collision"))
                with open(content, "rb") as fh:
                    self.assertEqual(fh.read(), data)
                self.assertFalse(os.path.exists(self.out))

    def test_new_warnings_and_preview(self):
        tpl = os.path.join(self.tmp.name, "견본.hwpx")
        make_hwpx(tpl, [p("{{@본문}}")], header=HEADER_XML.replace("<hh:head ", '<hh:head secCnt="2" '), spine_order=[0, 3])
        content = os.path.join(self.tmp.name, "내용.json")
        with open(content, "w", encoding="utf-8") as fh:
            json.dump({"blocks": [{"style": "본문", "text": "보고"}]}, fh)
        args = ("new", "--template", tpl, "--content", content, "-o", self.out, "--preview", self.out + ".html")
        stats = dict(pages=90, tables=1, images=2, images_skipped=3, textboxes=0, warnings=["꼬리말 생략"])
        with mock.patch("hwpx_preview.render", return_value=("html", stats)):
            code, text = run_new(*args, "--format", "json")
            self.assertEqual(code, 0, text)
            report = json.loads(text)
            self.assertEqual(report["preview_stats"], stats)
            code, md = run_new(*args)
            self.assertEqual(code, 0, md)
            self.assertIn("90쪽", md)
            for expected in ("누락", "secCnt", "section3", "꼬리말 생략", "그림 3개"):
                self.assertIn(expected, str(report["warnings"]))
                self.assertIn(expected, md)

    def test_new_arguments(self):
        for args in (("new", "--template", "보고서", "--content", "내용.json"), ("roles",), ("templates", "--unknown")):
            code, text = run_new(*args, "--format", "json")
            report = json.loads(text)
            self.assertEqual((code, report["ok"], report["error"]), (1, False, "bad_arguments"))
            self.assertIn("확인", report["message"])

    def test_new_verifies_temp_and_changed_xml(self):
        with open(self.out, "wb") as fh:
            fh.write(b"old")
        with mock.patch.object(hwpx_new._CharShapes, "patched", return_value="<bad>"):
            with self.assertRaisesRegex(hwpx_core.HwpxError, "header.xml"):
                hwpx_new.make("보고서", REPORT_CONTENT, self.out)
        with mock.patch.object(hwpx_new, "escape", return_value="<bad>"):
            with self.assertRaisesRegex(hwpx_core.HwpxError, "content.hpf"):
                hwpx_new.make("보고서", REPORT_CONTENT, self.out)
        self.assertEqual(os.listdir(self.tmp.name), [os.path.basename(self.out)])
        with open(self.out, "rb") as fh:
            self.assertEqual(fh.read(), b"old")
        self.assertTrue(hwpx_new.make("보고서", REPORT_CONTENT, self.out)["ok"])

    def test_xml_char_validation(self):
        cases = [({"title": "정상\x01제목"}, "title"), ({"fields": {"기관": "\ud800"}}, "기관"),
                 ({"blocks": [{"style": "표", "rows": [["\ufffe"]]}]}, "rows"),
                 ({"blocks": [{"style": "절", "번호": "\x0b"}]}, "번호"), ({"\ud800": "a"}, "키")]
        for extra, key in cases:
            with self.assertRaisesRegex(hwpx_new.FillError, key):
                hwpx_new.make("보고서", dict(REPORT_CONTENT, **extra), self.out)
            self.assertFalse(os.path.exists(self.out))

    def test_clone_field_and_paragraph_ids(self):
        body = ('<hp:ctrl><hp:fieldBegin id="1001" fieldid="627272811" type="CLICK_HERE" name="신청인"/></hp:ctrl>'
                '<hp:t>{{@본문}}</hp:t><hp:ctrl><hp:fieldEnd beginIDRef="1001" fieldid="627272811"/></hp:ctrl>')
        tpl = os.path.join(self.tmp.name, "견본.hwpx")
        make_hwpx(tpl, [p("", body).replace("<hp:p ", '<hp:p id="1002" ')])
        result = hwpx_new.make(tpl, {"blocks": [{"style": "본문", "text": "새 값"}] * 2}, self.out)
        self.assertTrue(result["ok"], result)
        with zipfile.ZipFile(self.out) as z:
            root = ET.fromstring(z.read("Contents/section0.xml"))
        ids = []
        for para in root:
            begin, end = (hwpx_core.first_desc(para, k) for k in ("fieldBegin", "fieldEnd"))
            self.assertEqual(begin.get("id"), end.get("beginIDRef"))
            self.assertEqual(begin.get("fieldid"), end.get("fieldid"))
            self.assertEqual(begin.get("fieldid"), "627272811")
            ids.extend([para.get("id"), begin.get("id")])
        self.assertEqual(len(set(ids) - {"1001", "1002", None}), 4)

    def test_fit_body_and_mixed_runs(self):
        tpl = os.path.join(self.tmp.name, "혼합.hwpx")
        with zipfile.ZipFile(hwpx_new.resolve_template("보고서")) as a, zipfile.ZipFile(tpl, "w") as b:
            for name in a.namelist():
                data = a.read(name)
                if name == "Contents/section0.xml":
                    key = "{{@제목}}</hp:t></hp:run>"
                    data = data.replace(key.encode(), (key + '<hp:run charPrIDRef="9"><hp:t>(안)</hp:t></hp:run>').encode())
                b.writestr(name, data)
        blocks = [{"style": "절", "text": "가"*30}, {"style": "장", "text": "나"*40},
                  {"style": "제목", "text": "다"*18}]
        self.assertTrue(hwpx_new.make(tpl, {"blocks": blocks}, self.out)["ok"])
        width = hwpx_new._body_width(hwpx_new.Template(tpl))
        with zipfile.ZipFile(self.out) as z:
            root = ET.fromstring(z.read("Contents/section0.xml"))
            header = ET.fromstring(z.read("Contents/header.xml"))
        sizes = {e.get("id"): int(e.get("height")) for e in header.iter() if hwpx_core.local(e.tag) == "charPr"}
        widths = [int(hwpx_core.first_child(t, "sz").get("width")) for t in root.iter() if hwpx_core.local(t.tag) == "tbl"]
        self.assertEqual(max(widths), width)
        runs = [r for r in root.iter() if hwpx_core.local(r.tag) == "run" and any(
            t.text == "(안)" for t in hwpx_core.children(r, "t"))]
        self.assertEqual(len(runs), 1)
        self.assertGreaterEqual(sizes[runs[0].get("charPrIDRef")], 1300)

    def test_table_readback_limits(self):
        wide = {"style": "표", "rows": [["x"] * (hwpx_core.MAX_TABLE_COLS + 1)]}
        tall = {"style": "표", "header": ["항목"], "rows": [["x"]] * hwpx_core.MAX_TABLE_ROWS}
        with mock.patch.object(hwpx_new.Builder, "_table", side_effect=AssertionError("크기 확인 전 표 생성")):
            result = hwpx_new.make("보고서", {"blocks": [wide, tall]}, self.out)
        self.assertEqual([e["error"] for e in result["errors"]], ["bad_value", "bad_value"])
        self.assertFalse(os.path.exists(self.out))
        row = [str(i) for i in range(hwpx_core.MAX_TABLE_COLS)]
        data = {"blocks": [{"style": "제목", "text": "확인"}, {"style": "표", "rows": [row]}]}
        self.assertTrue(hwpx_new.make("보고서", data, self.out)["ok"])
        self.assertEqual(hwpx_core.load(self.out).tables[-1].grid(), [row])

        def truncated(path):
            doc = hwpx_core.load(path)
            doc.tables[-1].cols -= 1
            return doc

        with mock.patch("hwpx_fill.load", side_effect=truncated):
            with self.assertRaisesRegex(hwpx_core.HwpxError, "크기"):
                hwpx_new.make("보고서", {"blocks": [{"style": "표", "rows": [["새 값"]]}]}, self.out)
        self.assertEqual(hwpx_core.load(self.out).tables[-1].grid(), [row])

    def test_unused_block_keys(self):
        blocks = [{"style": "표", "text": "설명", "rows": [["값"]]}, {"style": "표", "rows": [["값"]], "fit": False},
                  {"style": "본문", "번호": "2"}, {"style": "쪽나눔", "text": ""}, {"style": "절", "typo": 1}]
        result = hwpx_new.make("보고서", {"blocks": blocks}, self.out)
        self.assertEqual([e["index"] for e in result["errors"]], [1, 2, 3, 4, 5])
        for e, key in zip(result["errors"], ["text", "fit", "번호", "text", "typo"]):
            self.assertEqual(e["error"], "bad_value")
            self.assertIn(key, e["message"])
        self.assertFalse(os.path.exists(self.out))

    def test_roles_rejects_broken_fixed_markers(self):
        tpl = os.path.join(self.tmp.name, "고정.hwpx")
        for sep in ("<hp:tab/>", "<hp:lineBreak/>", "\t"):
            make_hwpx(tpl, [p("{{기관" + sep + "명}}") + p("{{@본문}}")])
            code, text = run_new("roles", tpl, "--format", "json")
            self.assertEqual((code, json.loads(text)["error"]), (2, "bad_template"))
            self.assertIn("탭", text)
            with self.assertRaisesRegex(hwpx_core.HwpxError, "탭"):
                hwpx_new.make(tpl, {"blocks": [{"style": "본문", "text": "글"}]}, self.out)
            self.assertFalse(os.path.exists(self.out))

    def test_widths_and_scalar_cells(self):
        blocks = [{"style": "표", "rows": [["a", "b"]], "widths": w} for w in
                  (2, [], None, [True, 1], [1e308, 1e308], [1, 100000], [0, 1], [float("nan"), 1],
                   [float("inf"), 1], [10**400, 2])]
        blocks += [{"style": "표", "rows": [[v]]} for v in ({"금액": 100}, ["이름", None])]
        report = hwpx_new.make("보고서", {"blocks": blocks}, self.out)
        self.assertEqual([e["index"] for e in report["errors"]], list(range(1, len(blocks)+1)))
        self.assertFalse(os.path.exists(self.out))

    def test_hidden_comment_template_and_preview(self):
        tpl = os.path.join(self.tmp.name, "숨은 설명.hwpx")
        text = p("교사용 검토 의견 {{비밀}} {{기관}} {{@예시}}").replace("<hp:p ", "<hp:p id='1001' ")
        note = "<hp:hiddenComment><hp:subList>" + text + "</hp:subList></hp:hiddenComment>"
        ctrl = "<hp:ctrl>" + note + "</hp:ctrl>"
        header = "<hp:ctrl><hp:header><hp:subList>" + p("머리말 {{기관}}", ctrl) + "</hp:subList></hp:header></hp:ctrl>"
        make_hwpx(tpl, [p("", header) + p("{{@본문}}", ctrl)])
        template = hwpx_new.Template(tpl)
        self.assertEqual(template.fields, ["기관"])
        self.assertEqual(template.keys, {"본문": set()})
        data = {"fields": {"기관": "교육원"}, "blocks": [{"style": "본문", "text": "공개 문구"}]}
        report = hwpx_new.make(tpl, data, self.out)
        self.assertTrue(report["ok"], report)
        self.assertFalse(report["missing_fields"] or report["leftover_markers"])
        with zipfile.ZipFile(self.out) as z:
            self.assertEqual(z.read("Contents/section0.xml").count(note.encode()), 2)
            self.assertEqual(z.read("Preview/PrvText.txt").decode(), "머리말 교육원\r\n공개 문구")

    def test_hidden_comment_inside_template_markers(self):
        tpl = os.path.join(self.tmp.name, "견본.hwpx")
        note = "<hp:ctrl><hp:hiddenComment><hp:subList>" + p("비공개") + "</hp:subList></hp:hiddenComment></hp:ctrl>"
        make_hwpx(tpl, [p("관}}", "<hp:t>{{기</hp:t>" + note) + p("문}}", "<hp:t>{{@본</hp:t>" + note)])
        data = {"fields": {"기관": "교육원"}, "blocks": [{"style": "본문", "text": "공개 문구"}]}
        report = hwpx_new.make(tpl, data, self.out)
        self.assertTrue(report["ok"], report)
        with zipfile.ZipFile(self.out) as z:
            self.assertEqual(z.read("Contents/section0.xml").count(note.encode()), 2)
            self.assertEqual(z.read("Preview/PrvText.txt").decode(), "교육원\r\n공개 문구")

    def test_fixed_fields_before_blocks(self):
        tpl = os.path.join(self.tmp.name, "견본.hwpx")
        make_hwpx(tpl, [p("기관 {{ 기관명 }} {{기관명}} {{담당}}") + p("{{@본문}}")])
        data = {"fields": {"기관명": "A기관", "담당": "{{기관명}}"},
                "blocks": [{"style": "본문", "text": "입력 예시 {{기관명}}"}]}
        self.assertTrue(hwpx_new.make(tpl, data, self.out)["ok"])
        self.assertEqual([q.text for q in hwpx_core.load(self.out).paragraphs],
                         ["기관 A기관 A기관 {{기관명}}", "입력 예시 {{기관명}}"])

    def test_empty_cell_linebreaks(self):
        tpl = os.path.join(self.tmp.name, "견본.hwpx")
        make_hwpx(tpl, [p("", table(2, 1, "<hp:tr>" + cell(0, 0, "{{@표}}") + "</hp:tr><hp:tr>" +
                                     cell(1, 0) + "</hp:tr>"))])
        data = {"blocks": [{"style": "표", "rows": [["가\n나", "A\nB"]]}]}
        self.assertTrue(hwpx_new.make(tpl, data, self.out)["ok"])
        with zipfile.ZipFile(self.out) as z:
            self.assertEqual(z.read("Contents/section0.xml").count(b"<hp:lineBreak"), 2)

    def test_template_roles_and_table_shape(self):
        tpl = os.path.join(self.tmp.name, "견본.hwpx")
        for marker in ("쪽나눔", "page_break", "본<hp:lineBreak/>문", "본<hp:tab/>문"):
            make_hwpx(tpl, [p("{{@" + marker + "}}")])
            code, text = run_new("roles", tpl, "--format", "json")
            self.assertEqual((code, json.loads(text)["error"]), (2, "bad_template"))
        for body in (p("{{@표}}"), p("", table(1, 1, "<hp:tr>" + cell(0, 0, "{{@표}}") + "</hp:tr>")),
                     p("", table(2, 1, "<hp:tr>" + cell(0, 0, "{{@표}}") + "</hp:tr><hp:tr/>"))):
            make_hwpx(tpl, [body])
            result = hwpx_new.make(tpl, {"blocks": [{"style": "표", "rows": [["데이터"]]}]}, self.out)
            self.assertEqual(result["errors"][0]["index"], 1)
            self.assertFalse(os.path.exists(self.out))

    def test_new_io_errors(self):
        content = os.path.join(self.tmp.name, "c.json")
        with open(content, "w", encoding="utf-8") as fh:
            json.dump(REPORT_CONTENT, fh)
        args = ("new", "--format", "json", "--template", "보고서", "--content", content)
        code, text = run_new(*args, "-o", self.tmp.name)
        self.assertEqual(code, 2, text)
        self.assertIsNone(json.loads(text)["saved"])
        code, text = run_new(*args, "-o", self.out, "--preview", os.path.join(content, "p.html"))
        self.assertEqual(code, 2, text)
        self.assertEqual(json.loads(text)["saved"], os.path.realpath(self.out))
        self.assertTrue(zipfile.is_zipfile(self.out))

    def test_templates_lists_roles(self):
        code, text = run_new("templates", "--format", "json")
        self.assertEqual(code, 0)
        roles = {r["style"]: r for r in json.loads(text)["templates"][0]["roles"]}
        for style in ("제목", "장", "절", "□", "ㅇ", "-", "*", "본문", "결론", "표"):
            self.assertIn(style, roles)
        self.assertEqual(roles["표"]["kind"], "표")
        self.assertEqual(roles["제목"]["kind"], "문단")   # 표 상자 안 견본은 일반 문단 견본
        self.assertEqual(roles["절"]["keys"], ["번호"])

    def test_make_report(self):
        report = hwpx_new.make("보고서", REPORT_CONTENT, self.out, os.path.join(self.tmp.name, "p.html"))
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["leftover_markers"], [])
        doc = hwpx_core.load(self.out)
        texts = [x.text for x in doc.paragraphs]
        self.assertIn("시험 보고서 제목", texts)
        self.assertIn("□ 첫째 항목", texts)
        self.assertIn(" ㅇ 세부 내용\n둘째 줄", texts)
        self.assertIn("1", texts)
        self.assertNotIn("{{", "\n".join(texts))
        data = doc.tables[-1]
        self.assertEqual(data.grid(), [["구분", "내용", "비고"], ["가", "나", "다"], ["라", "마", ""]])
        with zipfile.ZipFile(self.out) as z:
            xml = z.read("Contents/section0.xml").decode()
            self.assertEqual(z.infolist()[0].filename, "mimetype")
            self.assertNotIn("Preview/PrvImage.png", z.namelist())
            self.assertIn("<opf:title>시험 보고서</opf:title>", z.read("Contents/content.hpf").decode())
        ids = re.findall(r'<hp:tbl id="(\d+)"', xml)
        self.assertEqual(len(ids), len(set(ids)), "표 개체 번호가 겹치면 안 된다")
        self.assertEqual(xml.count('pageBreak="1"'), 1)
        # 데이터 표 본문 칸은 모든 열이 가운데 정렬
        with zipfile.ZipFile(self.out) as z:
            header = z.read("Contents/header.xml").decode()
        body = re.findall(r"<hp:tr>.*?</hp:tr>", xml[xml.rindex("<hp:tbl "):], re.S)[1]
        for pp in re.findall(r'<hp:p [^>]*paraPrIDRef="(\d+)"', body):
            align = re.search(r'<hh:paraPr id="%s".*?<hh:align horizontal="(\w+)"' % pp, header, re.S).group(1)
            self.assertEqual(align, "CENTER")
        # 첫 열(굵게)을 뺀 본문 칸은 글자 모양이 같다(가운데 열 = 끝 열)
        cells = re.findall(r"<hp:tc .*?</hp:tc>", body, re.S)
        chars = {re.search(r'charPrIDRef="(\d+)"', tc).group(1) for tc in cells[1:]}
        self.assertEqual(len(chars), 1)
        self.assertTrue(os.path.getsize(os.path.join(self.tmp.name, "p.html")) > 5000)

    def test_bad_blocks_do_not_save(self):
        bad = {"blocks": [{"style": "없는스타일", "text": "x"}, {"style": "표", "rows": "문자열"},
                          {"style": "표", "header": ["a", "b"], "widths": [1]}]}
        report = hwpx_new.make("보고서", bad, self.out)
        self.assertFalse(report["ok"])
        self.assertEqual([e["error"] for e in report["errors"]], ["unknown_style", "bad_value", "bad_value"])
        self.assertFalse(os.path.exists(self.out))

    def test_box_text_fits_one_line(self):
        long_title = "2027년 AI 기반 업무혁신 추진계획(안)"
        report = hwpx_new.make("보고서", {"blocks": [
            {"style": "제목", "text": long_title},
            {"style": "절", "번호": "2", "text": "추진 목표 및 기대 효과"},
            {"style": "제목", "text": "짧은 제목"},
            {"style": "제목", "text": "아주 긴 제목 " * 8},      # 많이 줄여야 하면 원래 크기로 두고 줄을 바꾼다
            {"style": "결론", "text": "가나다라마바사아자차" * 5},   # 긴 결론 문장도 작게 줄이지 않는다
        ]}, self.out)
        self.assertTrue(report["ok"], report)
        with zipfile.ZipFile(self.out) as z:
            xml = z.read("Contents/section0.xml").decode()
            header = z.read("Contents/header.xml").decode()
        count = len(re.findall(r"<hh:charPr ", header))
        self.assertIn(f'<hh:charProperties itemCnt="{count}"', header)

        def height_of(text):
            cid = re.search(r'charPrIDRef="(\d+)"[^>]*>\s*<hp:t>' + re.escape(text), xml).group(1)
            return int(re.search(r'<hh:charPr id="%s"[^>]*height="(\d+)"' % cid, header).group(1))
        self.assertLess(height_of(long_title), 3200)
        self.assertEqual(height_of("짧은 제목"), 3200)
        self.assertEqual(height_of("아주 긴 제목"), 3200)
        self.assertEqual(height_of("가나다라마바사아자차"), 1400)
        # 절 상자(1행 표)는 글자 크기 대신 칸을 넓힌다
        self.assertEqual(height_of("추진 목표 및 기대 효과"), 1600)
        widths = [int(w) for w in re.findall(r'<hp:tbl [^>]*>.*?<hp:sz width="(\d+)"', xml, re.S)]
        self.assertGreater(widths[1], 14230)
        hwpx_core.load(self.out)

    def test_merged_cells(self):
        block = {"style": "표", "widths": [1, 2, 1, 1],
                 "header": [["구분", "내용", "일정", "<"],
                            ["^", "^", "상반기", "하반기"]],
                 "rows": [["교육", "기초 과정", "○", ""],
                          ["^", "심화 과정", "", "○"],
                          ["합계", "<", "2회", "<"]]}
        report = hwpx_new.make("보고서", {"blocks": [block]}, self.out)
        self.assertTrue(report["ok"], report)
        t = hwpx_core.load(self.out).tables[-1]
        self.assertEqual((t.rows, t.cols), (5, 4))
        spans = {(c["row"], c["col"]): (c["rowspan"], c["colspan"]) for c in t.cells}
        self.assertEqual(len(spans), 14)      # 3+2+4+3+2칸
        self.assertEqual(spans[(0, 0)], (2, 1))      # 구분: 머리행 두 줄
        self.assertEqual(spans[(0, 2)], (1, 2))      # 일정: 두 열
        self.assertEqual(spans[(2, 0)], (2, 1))      # 교육: 두 행
        self.assertEqual(spans[(4, 0)], (1, 2))      # 합계
        self.assertEqual(spans[(4, 2)], (1, 2))
        self.assertEqual(t.grid(fill_merged=True)[3][:2], ["교육", "심화 과정"])
        with zipfile.ZipFile(self.out) as z:
            xml = z.read("Contents/section0.xml").decode()
        tbl = xml[xml.rindex("<hp:tbl "):]
        sizes = re.findall(r'<hp:cellSpan colSpan="(\d+)" rowSpan="(\d+)"\s*/><hp:cellSz width="(\d+)" height="(\d+)"', tbl)
        total = int(re.search(r'<hp:sz width="(\d+)"', tbl).group(1))
        first_row = [int(w) for cs, rs, w, h in sizes[:3]]
        self.assertEqual(sum(first_row), total, "첫 행 칸 너비 합이 표 너비와 같아야 한다")
        self.assertIn("구분", hwpx_preview_text(self.out))

    def test_bad_merges(self):
        cases = [
            {"header": ["<", "a"]},                                   # 첫 칸에 '<'
            {"rows": [["^", "a"]]},                                   # 첫 행에 '^'
            {"rows": [["a", "b"], ["^", "<"]]},                       # 직사각형 아님
            {"rows": [["a", "b"], ["^", "^"]]},                       # 행 전체가 합쳐짐
            {"header": [["a", "b"], "c"]},                            # 목록과 값 섞임
        ]
        for case in cases:
            with self.subTest(case=case):
                report = hwpx_new.make("보고서", {"blocks": [{"style": "표", **case}]}, self.out)
                self.assertFalse(report["ok"])
                self.assertEqual(report["errors"][0]["error"], "bad_value")
        self.assertFalse(os.path.exists(self.out))

    def test_bad_content_types(self):
        for content in ({"title": 2027, "blocks": [{"style": "본문", "text": "x"}]},
                        {"fields": ["x"], "blocks": [{"style": "본문", "text": "x"}]}):
            with self.subTest(content=content):
                with self.assertRaises(hwpx_new.FillError):
                    hwpx_new.make("보고서", content, self.out)
        for bad in ({"style": "본문", "text": "x", "header": 5}, {"style": "쪽나눔", "text": "사라질 내용"}):
            result = hwpx_new.make("보고서", {"blocks": [bad]}, self.out)
            self.assertEqual(result["errors"][0]["error"], "bad_value")
        report = hwpx_new.make("보고서", {"blocks": [{"style": "본문", "text": "x"},
                                                      {"style": "절", "번호": None, "text": "{{그대로}} 둔다"}]}, self.out)
        self.assertTrue(report["ok"], report)
        texts = [x.text for x in hwpx_core.load(self.out).paragraphs]
        self.assertNotIn("None", texts)
        self.assertIn("{{그대로}} 둔다", texts)
        self.assertEqual(report["leftover_markers"], ["{{그대로}}"])

    def test_repeated_bullets_unused_fields_and_counts(self):
        report = hwpx_new.make("보고서", {"fields": {"기관명": "x"}, "blocks": [
            {"style": "□", "text": "□ 중복"}, {"style": "-", "text": "-5% 감소"},
            {"style": "표", "header": ["a"], "rows": [["b"]]}, {"style": "결론", "text": "끝"}]}, self.out)
        self.assertTrue(report["ok"], report)
        texts = [x.text for x in hwpx_core.load(self.out).paragraphs]
        self.assertIn("□ 중복", texts)
        self.assertIn("   - -5% 감소", texts)            # 기호가 아닌 '-'는 그대로
        self.assertTrue(any("기관명" in w for w in report["warnings"]))
        self.assertTrue(any("'□'" in w for w in report["warnings"]))
        self.assertEqual(report["data_tables"], 1)
        self.assertGreater(report["tables"], 1)        # 결론 상자도 표 개체

    def test_cli_refuses_to_overwrite_builtin_template(self):
        content = os.path.join(self.tmp.name, "c.json")
        with open(content, "w", encoding="utf-8") as fh:
            json.dump(REPORT_CONTENT, fh, ensure_ascii=False)
        target = hwpx_new.resolve_template("보고서")
        with open(target, "rb") as fh:
            before = fh.read()
        code, _ = run_new("new", "--template", "보고서", "--content", content, "-o", target)
        self.assertEqual(code, 1)
        with open(target, "rb") as fh:
            self.assertEqual(fh.read(), before)

    def test_cli(self):
        content = os.path.join(self.tmp.name, "c.json")
        with open(content, "w", encoding="utf-8") as fh:
            json.dump(REPORT_CONTENT, fh, ensure_ascii=False)
        code, text = run_new("new", "--template", "보고서", "--content", content, "-o", self.out)
        self.assertEqual(code, 0, text)
        self.assertTrue(text.startswith("# 새 문서 만들기 결과"))
        code, text = run_new("new", "--template", "없는템플릿", "--content", content, "-o", self.out)
        self.assertEqual(code, 1)


class CustomTemplate(unittest.TestCase):
    def test_user_template_with_fields(self):
        body = (p("{{기관명}} 알림")
                + p("□ {{@항목}}")
                + p("", table(2, 2, "<hp:tr>" + cell(0, 0, "{{@일정표}}") + cell(0, 1, "") + "</hp:tr>"
                              + "<hp:tr>" + cell(1, 0, "") + cell(1, 1, "") + "</hp:tr>"))
                + p("작성: {{작성자}}"))
        with tempfile.TemporaryDirectory() as tmp:
            tpl = os.path.join(tmp, "우리양식.hwpx")
            make_hwpx(tpl, [body])
            code, text = run_new("roles", tpl, "--format", "json")
            info = json.loads(text)
            self.assertEqual([r["style"] for r in info["roles"]], ["항목", "일정표"])
            self.assertEqual(info["fields"], ["기관명", "작성자"])
            out = os.path.join(tmp, "결과.hwpx")
            report = hwpx_new.make(tpl, {"fields": {"기관명": "ilhae-ai"}, "blocks": [
                {"style": "항목", "text": "하나"}, {"style": "항목", "text": "둘"},
                {"style": "일정표", "header": ["날짜", "할 일", "담당"], "rows": [["1일", "준비", "김"]]}]}, out)
            self.assertTrue(report["ok"], report)
            self.assertEqual(report["missing_fields"], ["작성자"])
            doc = hwpx_core.load(out)
            texts = [x.text for x in doc.body_paragraphs()]
            self.assertEqual(texts[0], "ilhae-ai 알림")
            self.assertEqual(texts[1:3], ["□ 하나", "□ 둘"])
            self.assertEqual(texts[-1], "작성: ")
            self.assertEqual(doc.tables[0].grid(), [["날짜", "할 일", "담당"], ["1일", "준비", "김"]])

    def test_template_problems_are_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            many = os.path.join(tmp, "모음.hwpx")
            make_hwpx(many, [p("", table(1, 2, "<hp:tr>" + cell(0, 0, "□ {{@□}}") + cell(0, 1, "ㅇ {{@ㅇ}}") + "</hp:tr>"))])
            code, text = run_new("roles", many)
            self.assertEqual(code, 2)
            self.assertIn("{{@ㅇ}}", text)
            first = os.path.join(tmp, "첫줄.hwpx")
            make_hwpx(first, [p("□ {{@□}}", "<hp:secPr/><hp:ctrl><hp:header><hp:subList/></hp:header></hp:ctrl>")])
            code, text = run_new("roles", first)
            self.assertEqual(code, 2)
            self.assertIn("첫 줄", text)
            twice = os.path.join(tmp, "두번.hwpx")
            make_hwpx(twice, [p("□ {{@□}}") + p("□ {{@□}}")])
            info = hwpx_new.Template(twice).describe()
            self.assertEqual(len(info["warnings"]), 1)
            report = hwpx_new.make(twice, {"blocks": [{"style": "□", "text": "x"}, {"style": "쪽나눔"}]},
                                   os.path.join(tmp, "o.hwpx"))
            self.assertEqual(len(report["warnings"]), 2)

    def test_template_without_samples(self):
        with tempfile.TemporaryDirectory() as tmp:
            tpl = os.path.join(tmp, "t.hwpx")
            make_hwpx(tpl, [p("견본 없음")])
            code, text = run_new("roles", tpl)
            self.assertEqual(code, 2)
            self.assertIn("bad_template", text)


if __name__ == "__main__":
    unittest.main()
