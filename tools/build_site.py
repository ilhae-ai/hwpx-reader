#!/usr/bin/env python3
"""hwpx.ilhae.ai 에 올릴 정적 사이트를 _site/ 에 만든다.

    python3 tools/build_site.py      # build.py 로 zip 을 만든 뒤 site/ + zip → _site/

화면의 버전 번호와 등록 날짜는 저장소 맨 위 VERSION 파일에서 온다(첫 줄 1.2.3, 둘째 줄 2026-12-27).
릴리스할 때 그 파일만 고치면 된다.

배포:  cf deploy _site   (Worker 이름·도메인은 cloudflare.config.ts)
GitHub main 에 push 하면 Cloudflare Workers Builds 가 같은 두 명령을 자동으로 실행한다.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "site")
OUT = os.path.join(ROOT, "_site")
ZIPS = ("hwpx-reader.zip", "hwpx-writer.zip")
VERSIONED = ("index.html", "llms.txt")   # 이 파일들의 {{VERSION}} 을 VERSION 파일 값으로 바꾼다


def main() -> int:
    subprocess.run([sys.executable, os.path.join(ROOT, "build.py")], check=True, cwd=ROOT)
    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    shutil.copytree(SRC, OUT, ignore=shutil.ignore_patterns(".DS_Store"))
    for z in ZIPS:
        shutil.copy2(os.path.join(ROOT, "dist", z), os.path.join(OUT, "skills", z))
    lines = open(os.path.join(ROOT, "VERSION"), encoding="utf-8").read().split()
    version, released = (lines + ["", ""])[:2]
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise SystemExit(f"VERSION 파일 첫 줄이 1.2.3 꼴이 아닙니다: {version!r}")
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", released)
    if not m:
        raise SystemExit(f"VERSION 파일 둘째 줄(등록 날짜)이 2026-12-27 꼴이 아닙니다: {released!r}")
    date_text = f"{int(m.group(1))}. {int(m.group(2))}. {int(m.group(3))}."   # 공문서 날짜 표기
    for name in VERSIONED:
        path = os.path.join(OUT, name)
        text = open(path, encoding="utf-8").read()
        if "{{VERSION}}" not in text:
            raise SystemExit(f"{name} 에 {{{{VERSION}}}} 자리가 없습니다.")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text.replace("{{VERSION}}", version).replace("{{RELEASE_DATE}}", date_text))
    print(f"사이트 준비 완료: {OUT} (v{version}, {date_text})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
