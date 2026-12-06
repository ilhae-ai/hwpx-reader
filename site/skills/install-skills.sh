#!/bin/sh
# 한글(HWPX) 문서 스킬 2종(hwpx-reader, hwpx-writer) 설치 — macOS·Linux
#
# Claude Code(~/.claude/skills)와 Codex(~/.codex/skills)에 스킬 폴더를 복사합니다.
# ChatGPT 웹·앱 채팅, claude.ai 채팅은 스킬이 계정에 저장되므로 이 스크립트로 설치되지 않습니다.
# 그쪽은 zip 파일을 화면에서 직접 올려 주세요(맨 끝 안내 참고).
#
# 실행:   curl -fsSL https://hwpx.ilhae.ai/skills/install-skills.sh | zsh
# 대상 지정: curl -fsSL https://hwpx.ilhae.ai/skills/install-skills.sh | zsh -s -- --target codex
#          (--target claude | codex | both)
# 이미 같은 이름의 스킬이 있으면 지우지 않고 skills-backup/<이름>-날짜시각 으로 옮겨 둔 뒤 설치합니다.

[ -n "${ZSH_VERSION:-}" ] && emulate sh   # zsh 로 실행해도 sh 규칙(단어 나누기)대로
set -eu

BASE="https://hwpx.ilhae.ai/skills"
SKILLS="hwpx-reader hwpx-writer"
TARGET=""

while [ $# -gt 0 ]; do
  case "$1" in
    --target) TARGET="${2:-}"; shift 2 ;;
    --target=*) TARGET="${1#--target=}"; shift ;;
    -h|--help) sed -n '2,11p' "$0" 2>/dev/null || true; exit 0 ;;
    *) echo "모르는 옵션: $1 (--target claude|codex|both)"; exit 1 ;;
  esac
done

CLAUDE_DIR="$HOME/.claude"
CODEX_DIR="${CODEX_HOME:-$HOME/.codex}"

say() { printf '%s\n' "$*"; }
ask() { # 파이프로 실행해도 키보드에서 읽는다
  REPLY=""
  if (: < /dev/tty) 2>/dev/null; then printf '%s' "$1" > /dev/tty; read -r REPLY < /dev/tty || REPLY=""; fi
}

say ""
say "== 한글(HWPX) 문서 스킬 설치 =="

# 1. 설치할 곳 정하기
if [ -z "$TARGET" ]; then
  has_claude=0; has_codex=0
  [ -d "$CLAUDE_DIR" ] && has_claude=1
  [ -d "$CODEX_DIR" ] && has_codex=1
  if [ $has_claude = 1 ] && [ $has_codex = 1 ]; then TARGET=both
  elif [ $has_claude = 1 ]; then TARGET=claude
  elif [ $has_codex = 1 ]; then TARGET=codex
  else
    # 둘 다 없으면 묻지 않고 끝낸다 (웹·앱 채팅만 쓰는 사람에게 필요 없는 설치를 하지 않게)
    say "이 컴퓨터에서 Claude Code·Codex 를 찾지 못해 설치하지 않았어요."
    say "  이 명령은 Claude Code·Codex 전용이에요. 웹·앱 채팅에서는 아래처럼 zip 을 올려 쓰세요."
    say "  Claude Code·Codex 를 쓰려면 먼저 설치하세요(각 회사의 계정·요금제가 필요해요):"
    say "    Claude Code: https://code.claude.com/docs/ko/quickstart"
    say "    Codex:       https://developers.openai.com/codex/cli"
    say "  설치한 뒤 이 명령을 다시 실행하세요."
    TARGET=none
  fi
fi

DESTS=""
case "$TARGET" in
  claude) DESTS="$CLAUDE_DIR/skills" ;;
  codex)  DESTS="$CODEX_DIR/skills" ;;
  both)   DESTS="$CLAUDE_DIR/skills
$CODEX_DIR/skills" ;;
  none)   DESTS="" ;;
  *) say "--target 은 claude, codex, both 중 하나로 주세요."; exit 1 ;;
esac

# 2. zip 받기 (스크립트 옆에 zip 이 있으면 그걸 쓴다)
TMP="$(mktemp -d "${TMPDIR:-/tmp}/hwpx-skills.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT INT TERM
HERE=""
case "$0" in */install-skills.sh) HERE="$(cd "$(dirname "$0")" && pwd)" ;; esac

if [ -n "$DESTS" ]; then
  for s in $SKILLS; do
    if [ -n "$HERE" ] && [ -f "$HERE/$s.zip" ]; then
      cp "$HERE/$s.zip" "$TMP/$s.zip"
    else
      say "받는 중: $s.zip"
      curl -fsSL "$BASE/$s.zip" -o "$TMP/$s.zip" || { say "받지 못했어요: $BASE/$s.zip (인터넷 연결을 확인해 주세요)"; exit 1; }
    fi
    mkdir -p "$TMP/x/$s"
    unzip -q -o "$TMP/$s.zip" -d "$TMP/x/$s"
    if [ ! -f "$TMP/x/$s/$s/SKILL.md" ]; then say "zip 안에 $s/SKILL.md 가 없어요. 파일이 손상됐을 수 있어요."; exit 1; fi
  done

  # 3. 복사
  STAMP="$(date +%Y%m%d-%H%M%S)"
  say ""
  printf '%s\n' "$DESTS" | while IFS= read -r d; do
    [ -n "$d" ] || continue
    mkdir -p "$d"
    for s in $SKILLS; do
      note="새로 설치"
      if [ -e "$d/$s" ]; then
        bk="$(dirname "$d")/skills-backup"; mkdir -p "$bk"
        mv "$d/$s" "$bk/$s-$STAMP"; note="설치 (이전 것은 $bk/$s-$STAMP 로 보관)"
      fi
      cp -R "$TMP/x/$s/$s" "$d/$s"
      say "  ✓ $d/$s — $note"
    done
  done
fi

# 4. Python 확인 — 스킬을 설치했을 때만 (웹·앱 채팅은 Python 이 필요 없음)
if [ -n "$DESTS" ]; then
# (hwpx-reader·hwpx-writer 가 씀, 3.7 이상)
say ""
if command -v python3 >/dev/null 2>&1 && python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 7) else 1)' 2>/dev/null; then
  say "Python: $(python3 --version 2>&1) — hwpx 스킬을 쓸 수 있어요."
else
  say "Python 3.7 이상이 없어요. hwpx 스킬은 Python 이 있어야 동작해요."
  if [ "$(uname -s)" = "Darwin" ]; then
    if command -v brew >/dev/null 2>&1; then how="Homebrew 로 설치(brew install python)"; else how="Apple 개발 도구 설치 창 열기(Python 3 포함)"; fi
    ask "Python 을 지금 설치할까요? $how (y/N) > "
    case "$REPLY" in
      y|Y|yes|YES|ㅛ|예|네)
        if command -v brew >/dev/null 2>&1; then
          if brew install python && command -v python3 >/dev/null 2>&1; then
            say "Python 설치 완료: $(python3 --version 2>&1). 열려 있는 Claude Code·Codex 는 새로 열어 주세요."
          else
            say "Python 설치를 확인하지 못했어요. https://www.python.org/downloads/ 에서 직접 설치해 주세요."
          fi
        else
          xcode-select --install >/dev/null 2>&1 || true
          say "설치 창이 열렸어요. 창에서 '설치'를 누르고, 끝나면 Claude Code·Codex 를 새로 열어 주세요."
          say "  창이 안 보이면: https://www.python.org/downloads/ 에서 직접 설치"
        fi ;;
      *) say "  직접 설치: https://www.python.org/downloads/ (설치 뒤 Claude Code·Codex 를 새로 여세요)" ;;
    esac
  else
    say "  설치 예: sudo apt install python3  또는  sudo dnf install python3"
  fi
fi
fi

# 5. 안내
say ""
if [ -n "$DESTS" ]; then
  say "끝났어요. Claude Code·Codex 를 새로 열면 스킬 목록에 hwpx-reader, hwpx-writer 가 보여요."
fi
say "ChatGPT 웹·앱 채팅, claude.ai 채팅에서 쓰려면 zip 을 직접 올려야 해요(압축 풀지 않기):"
say "  ChatGPT: 플러그인 › 스킬 › 추가 › 컴퓨터에서 업로드"
say "  claude.ai: 설정 › 기능 › 스킬 › 업로드"
say "  zip 받기: https://hwpx.ilhae.ai/ (첫 화면 '웹·앱 채팅에 올리기')"
