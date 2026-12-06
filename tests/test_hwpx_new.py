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
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "skill", "hwpx-writer", "scripts"))
sys.path.insert(0, os.path.join(ROOT, "skill", "hwpx-reader", "scripts"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hwpx_core  # noqa: E402
import hwpx_new  # noqa: E402
from test_hwpx_read import cell, make_hwpx, p, table  # noqa: E402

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
        report = hwpx_new.make("보고서", {"blocks": [{"style": "본문", "text": "x", "header": 5},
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
