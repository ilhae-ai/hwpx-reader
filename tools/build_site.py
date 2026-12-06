#!/usr/bin/env python3
"""hwpx.ilhae.ai 에 올릴 정적 사이트를 _site/ 에 만든다.

    python3 tools/build_site.py      # build.py 로 zip 을 만든 뒤 site/ + zip → _site/

배포:  cf deploy _site   (Worker 이름·도메인은 cloudflare.config.ts)
GitHub main 에 push 하면 Cloudflare Workers Builds 가 같은 두 명령을 자동으로 실행한다.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "site")
OUT = os.path.join(ROOT, "_site")
ZIPS = ("hwpx-reader.zip", "hwpx-writer.zip")


def main() -> int:
    subprocess.run([sys.executable, os.path.join(ROOT, "build.py")], check=True, cwd=ROOT)
    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    shutil.copytree(SRC, OUT, ignore=shutil.ignore_patterns(".DS_Store"))
    for z in ZIPS:
        shutil.copy2(os.path.join(ROOT, "dist", z), os.path.join(OUT, "skills", z))
    print(f"사이트 준비 완료: {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
