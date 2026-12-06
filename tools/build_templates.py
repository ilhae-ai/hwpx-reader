#!/usr/bin/env python3
"""내장 템플릿 만들기: tests/fixtures의 한컴 저장 문서에서 견본 문단을 골라 템플릿 .hwpx로 저장한다.

    python3 tools/build_templates.py

결과: skill/hwpx-writer/templates/report.hwpx (보고서)
원본 gyehoek-reference.hwpx는 jkf87/hwpx-skill(MIT)의 샘플이다. 본문 글은 모두 역할 표시로 바꾸고,
그림·미리보기 이미지는 빼서 서식(글꼴·문단 모양·표 테두리)만 남긴다.
"""

from __future__ import annotations

import copy
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "skill", "hwpx-writer", "scripts"))
sys.path.insert(0, os.path.join(ROOT, "skill", "hwpx-reader", "scripts"))

from hwpx_core import children, first_child, load, local  # noqa: E402
from hwpx_fill import Editor, drop_linesegs  # noqa: E402
from hwpx_new import set_cell_text, set_para_text, subtree_text  # noqa: E402

SOURCE = os.path.join(ROOT, "tests", "fixtures", "gyehoek-reference.hwpx")
OUT = os.path.join(ROOT, "skill", "hwpx-writer", "templates", "report.hwpx")
SECTION = "Contents/section0.xml"


def nested(p, text: str):
    """p 아래(표 안 포함)에서 글자가 text로 시작하는 문단."""
    for q in p.iter():
        if local(q.tag) == "p" and q is not p and subtree_text(q).strip().startswith(text):
            return q
    raise SystemExit(f"견본 문단을 찾지 못했습니다: {text!r}")


def main() -> int:
    ed = Editor(SOURCE, load(SOURCE))
    root = ed.roots[SECTION]
    tops = children(root, "p")
    tables = [el for el in root.iter() if local(el.tag) == "tbl"]

    def top_of(el):
        node = el
        while ed.parents.get(node) is not root:
            node = ed.parents[node]
        return node

    samples = []

    def take(index_or_el, role, fn):
        p = tops[index_or_el] if isinstance(index_or_el, int) else index_or_el
        fn(p)
        p.set("pageBreak", "0")
        drop_linesegs(p)
        if "{{@" + role + "}}" not in subtree_text(p):
            raise SystemExit(f"{role} 견본에 표시가 들어가지 않았습니다.")
        samples.append(p)

    take(8, "제목", lambda p: set_para_text(nested(p, "2025년 주요업무"), "{{@제목}}", keep_bullet=False))
    take(13, "날짜", lambda p: set_para_text(p, "{{@날짜}}", keep_bullet=False))
    take(21, "장", lambda p: set_para_text(nested(p, "Ⅰ. 2025년"), "{{@장}}", keep_bullet=False))

    def section_box(p):
        set_para_text(nested(p, "기본 방향"), "{{@절}}", keep_bullet=False)
        set_para_text(nested(p, "1"), "{{번호}}", keep_bullet=False)
    take(23, "절", section_box)
    take(28, "□", lambda p: set_para_text(p, "{{@□}}"))
    take(24, "ㅇ", lambda p: set_para_text(p, "{{@ㅇ}}"))
    take(32, "-", lambda p: set_para_text(p, "{{@-}}"))
    take(38, "*", lambda p: set_para_text(p, "{{@*}}"))
    plain = copy.deepcopy(tops[25])
    take(plain, "본문", lambda p: set_para_text(p, "{{@본문}}", keep_bullet=False))
    take(33, "결론", lambda p: set_para_text(nested(p, "⇒"), "{{@결론}}"))

    # 표 견본: 일정표(표 22)의 머리행 + 본문 1행
    tbl = tables[21]
    holder = top_of(tbl)

    def table_sample(p):
        trs = children(tbl, "tr")
        for tr in trs[2:]:
            tbl.remove(tr)
        body_cells = children(trs[1], "tc")
        heights = [int(first_child(tc, "cellSz").get("height")) for tc in body_cells
                   if first_child(tc, "cellSz") is not None and int(first_child(tc, "cellSz").get("height")) > 0]
        for tc in body_cells:
            span = first_child(tc, "cellSpan")
            if span is not None:
                span.set("rowSpan", "1")
            size = first_child(tc, "cellSz")
            if size is not None and heights:
                size.set("height", str(min(heights)))
        for k, tc in enumerate(children(trs[0], "tc")):
            set_cell_text(tc, "{{@표}}" if k == 0 else "")
        for tc in children(trs[1], "tc"):
            set_cell_text(tc, "")
        # 가운데 열(원본은 긴 설명용 양쪽 정렬)도 끝 열과 같은 가운데 정렬 문단 모양을 쓴다.
        # 두 문단 모양은 정렬·줄 나눔만 다르고 여백·줄 간격은 같다.
        body = children(trs[1], "tc")
        last_p = children(first_child(body[-1], "subList"), "p")[0]
        center = last_p.get("paraPrIDRef")
        # 글자 모양도 끝 열(11pt)에 맞춘다. 원본 가운데 열(12pt)과는 크기만 다르다.
        last_char = first_child(last_p, "run").get("charPrIDRef")
        for tc in body[1:-1]:
            for q in children(first_child(tc, "subList"), "p"):
                q.set("paraPrIDRef", center)
                for run in children(q, "run"):
                    run.set("charPrIDRef", last_char)
        tbl.set("rowCnt", "2")
        # 표를 담은 문단의 다른 글자는 지운다
        for run in children(p, "run"):
            for t in children(run, "t"):
                run.remove(t)
    take(holder, "표", table_sample)
    take(22, "빈줄", lambda p: set_para_text(p, "{{@빈줄}}", keep_bullet=False))

    first = tops[0]
    for p in tops:
        root.remove(p)
    root.append(first)
    for p in samples:
        root.append(p)
    ed.dirty.add(SECTION)

    hpf = ed.pkg.read_bytes("Contents/content.hpf").decode("utf-8")
    hpf = re.sub(r'<opf:item id="image\d+"[^>]*/>', "", hpf)
    hpf = re.sub(r"<opf:title>.*?</opf:title>", "<opf:title>보고서 템플릿</opf:title>", hpf, flags=re.S)
    hpf = re.sub(r'(<opf:meta name="(?:creator|lastsaveby)" content="text">)[^<]*(</opf:meta>)', r"\1ilhae-ai\2", hpf)
    drop = {n for n in ed.pkg.infos if n.startswith("BinData/")} | {"Preview/PrvImage.png"}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    ed.save(OUT, extra={"Contents/content.hpf": hpf.encode("utf-8"),
                        "Preview/PrvText.txt": "보고서 템플릿".encode("utf-8")}, drop=drop)
    doc = load(OUT)
    print(f"생성: {OUT} ({os.path.getsize(OUT) // 1024}KB) 문단 {len(doc.sections[0]['body'])}개, 표 {len(doc.tables)}개")
    return 0


if __name__ == "__main__":
    sys.exit(main())
