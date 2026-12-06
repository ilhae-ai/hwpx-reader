#!/usr/bin/env python3
"""스킬 폴더를 업로드용 zip으로 묶는다.

    python3 build.py            # 검사 + dist/hwpx-reader.zip, dist/hwpx-writer.zip 생성
    python3 build.py --check    # 검사만

zip 안에는 스킬 이름과 같은 최상위 폴더 하나만 있고 그 안에 SKILL.md가 있어야 한다
(Claude·ChatGPT 모두 이 구조를 요구한다).
hwpx-writer는 읽기 스킬의 공통 코드(scripts/*.py)와 LICENSE·고지를 함께 넣어 혼자서도 동작하게 한다.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
DIST = os.path.join(ROOT, "dist")
EXCLUDE_DIRS = {"__pycache__", ".pytest_cache"}
EXCLUDE_FILES = {".DS_Store"}
READER = os.path.join(ROOT, "skill", "hwpx-reader")

SKILLS = {
    "hwpx-reader": {
        "required": ["scripts/hwpx_read.py", "scripts/hwpx_core.py", "scripts/hwpx_analyze.py",
                     "scripts/hwpx_preview.py", "LICENSE"],
        "shared": {},
    },
    "hwpx-writer": {
        "required": ["scripts/hwpx_fill.py", "scripts/hwpx_new.py", "templates/report.hwpx",
                     "references/template-guide.md"],
        # zip 안 경로 → 읽기 스킬의 원본 파일
        "shared": {
            **{f"scripts/{n}": os.path.join(READER, "scripts", n)
               for n in ("hwpx_core.py", "hwpx_analyze.py", "hwpx_preview.py", "hwpx_read.py")},
            "LICENSE": os.path.join(READER, "LICENSE"),
            "THIRD_PARTY_NOTICES.md": os.path.join(READER, "THIRD_PARTY_NOTICES.md"),
        },
    },
}


def skill_dir(name: str) -> str:
    return os.path.join(ROOT, "skill", name)


def read_frontmatter(path: str) -> dict:
    text = open(path, encoding="utf-8").read()
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not m:
        raise SystemExit(f"{path} 맨 앞에 --- 로 둘러싼 frontmatter가 없습니다.")
    data = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            data[key.strip()] = value.strip().strip('"')
    return data


def check(name: str) -> list:
    errors = []
    base = skill_dir(name)
    spec = SKILLS[name]
    fm = read_frontmatter(os.path.join(base, "SKILL.md"))
    fname, desc = fm.get("name", ""), fm.get("description", "")
    if fname != name:
        errors.append(f"[{name}] frontmatter name '{fname}'이(가) 폴더 이름과 다릅니다.")
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", fname) or len(fname) > 64:
        errors.append(f"[{name}] name은 64자 이하의 영문 소문자·숫자·하이픈만 쓸 수 있습니다.")
    if not desc or len(desc) > 1024:
        errors.append(f"[{name}] description은 1~1024자여야 합니다(현재 {len(desc)}자).")
    for required in spec["required"]:
        if not os.path.exists(os.path.join(base, required)):
            errors.append(f"[{name}] {required} 파일이 없습니다.")
    for arc, src in spec["shared"].items():
        if not os.path.exists(src):
            errors.append(f"[{name}] 공통 파일 {src}이(가) 없습니다.")
        if os.path.exists(os.path.join(base, arc)):
            errors.append(f"[{name}] {arc}는 읽기 스킬에서 복사해 넣으므로 이 폴더에 두지 마세요.")
    body = open(os.path.join(base, "SKILL.md"), encoding="utf-8").read()
    for link in re.findall(r"\]\((references/[^)]+)\)", body):
        if not os.path.exists(os.path.join(base, link)):
            errors.append(f"[{name}] SKILL.md가 가리키는 {link}이(가) 없습니다.")
    for script in re.findall(r"scripts/([\w]+\.py)", body):
        if not (os.path.exists(os.path.join(base, "scripts", script)) or f"scripts/{script}" in spec["shared"]):
            errors.append(f"[{name}] SKILL.md가 언급한 scripts/{script}이(가) zip에 들어가지 않습니다.")
    return errors


def files(name: str):
    """(zip 안 상대 경로, 실제 파일 경로) 목록."""
    base = skill_dir(name)
    found = {}
    for folder, dirs, names in os.walk(base):
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDE_DIRS)
        for n in sorted(names):
            if n in EXCLUDE_FILES or n.endswith(".pyc"):
                continue
            path = os.path.join(folder, n)
            found[os.path.relpath(path, base).replace(os.sep, "/")] = path
    found.update(SKILLS[name]["shared"])
    return sorted(found.items())


def build(name: str) -> str:
    os.makedirs(DIST, exist_ok=True)
    out = os.path.join(DIST, f"{name}.zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for rel, path in files(name):
            info = zipfile.ZipInfo(f"{name}/{rel}", date_time=(2026, 1, 1, 0, 0, 0))  # 재현 가능한 빌드
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o755 if path.endswith(".py") else 0o644) << 16
            with open(path, "rb") as fh:
                z.writestr(info, fh.read())
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="검사만 하고 zip은 만들지 않음")
    args = ap.parse_args()
    errors = [e for name in SKILLS for e in check(name)]
    if errors:
        print("검사 실패:")
        for e in errors:
            print(" -", e)
        return 1
    print("검사 통과: SKILL.md frontmatter·필수 파일·참고 문서·스크립트 링크")
    if args.check:
        return 0
    for name in SKILLS:
        out = build(name)
        with zipfile.ZipFile(out) as z:
            names = z.namelist()
        print(f"생성: {out} ({os.path.getsize(out) // 1024}KB, 파일 {len(names)}개)")
        for n in names:
            print("  ", n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
