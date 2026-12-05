#!/usr/bin/env python3
"""skill/hwpx-reader 폴더를 업로드용 zip으로 묶는다.

    python3 build.py            # 검사 + dist/hwpx-reader.zip 생성
    python3 build.py --check    # 검사만

zip 안에는 최상위 폴더 'hwpx-reader/' 하나만 있고 그 안에 SKILL.md가 있어야 한다
(Claude·ChatGPT 모두 이 구조를 요구한다).
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.join(ROOT, "skill", "hwpx-reader")
DIST = os.path.join(ROOT, "dist")
EXCLUDE_DIRS = {"__pycache__", ".pytest_cache"}
EXCLUDE_FILES = {".DS_Store"}


def read_frontmatter(path: str) -> dict:
    text = open(path, encoding="utf-8").read()
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not m:
        raise SystemExit("SKILL.md 맨 앞에 --- 로 둘러싼 frontmatter가 없습니다.")
    data = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            data[key.strip()] = value.strip().strip('"')
    return data


def check() -> list:
    errors = []
    folder = os.path.basename(SKILL_DIR)
    fm = read_frontmatter(os.path.join(SKILL_DIR, "SKILL.md"))
    name, desc = fm.get("name", ""), fm.get("description", "")
    if name != folder:
        errors.append(f"frontmatter name '{name}'이(가) 폴더 이름 '{folder}'와 다릅니다.")
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name) or len(name) > 64:
        errors.append("name은 64자 이하의 영문 소문자·숫자·하이픈만 쓸 수 있습니다.")
    if not desc or len(desc) > 1024:
        errors.append(f"description은 1~1024자여야 합니다(현재 {len(desc)}자).")
    for required in ("scripts/hwpx_read.py", "scripts/hwpx_core.py", "scripts/hwpx_analyze.py", "LICENSE"):
        if not os.path.exists(os.path.join(SKILL_DIR, required)):
            errors.append(f"{required} 파일이 없습니다.")
    # 링크된 참고 문서가 실제로 있는지
    body = open(os.path.join(SKILL_DIR, "SKILL.md"), encoding="utf-8").read()
    for link in re.findall(r"\]\((references/[^)]+)\)", body):
        if not os.path.exists(os.path.join(SKILL_DIR, link)):
            errors.append(f"SKILL.md가 가리키는 {link}이(가) 없습니다.")
    return errors


def files():
    for base, dirs, names in os.walk(SKILL_DIR):
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDE_DIRS)
        for n in sorted(names):
            if n in EXCLUDE_FILES or n.endswith(".pyc"):
                continue
            yield os.path.join(base, n)


def build() -> str:
    os.makedirs(DIST, exist_ok=True)
    out = os.path.join(DIST, "hwpx-reader.zip")
    folder = os.path.basename(SKILL_DIR)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for path in files():
            arc = folder + "/" + os.path.relpath(path, SKILL_DIR).replace(os.sep, "/")
            info = zipfile.ZipInfo(arc, date_time=(2026, 1, 1, 0, 0, 0))  # 재현 가능한 빌드
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o755 if path.endswith(".py") else 0o644) << 16
            with open(path, "rb") as fh:
                z.writestr(info, fh.read())
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="검사만 하고 zip은 만들지 않음")
    args = ap.parse_args()
    errors = check()
    if errors:
        print("검사 실패:")
        for e in errors:
            print(" -", e)
        return 1
    print("검사 통과: SKILL.md frontmatter·필수 파일·참고 문서 링크")
    if args.check:
        return 0
    out = build()
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
    print(f"생성: {out} ({os.path.getsize(out) // 1024}KB, 파일 {len(names)}개)")
    for n in names:
        print("  ", n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
