#!/usr/bin/env bash
# The Mac check for PR 2: does the player in the webview lose sound while the
# Engine generates, on a base M1 MacBook Air? Run from the root of a checkout
# of refactor/2-narration, with Readily quit and no arguments:
#
#   ./scripts/mac-check.sh
#
# It checks what it needs, builds it, plays three ten-minute Narrations (a quiet
# machine, then 4 and 8 busy threads) and writes one report. The last line it
# prints is the report's path. Options are listed by --help.
set -u
root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root" || exit 2

if [ "$(uname -s)" != "Darwin" ] && [[ " $* " != *" --self-test "* ]] && [[ " $* " != *" --help "* ]]; then
  echo "MAC-CHECK BLOCKED: this check runs on macOS (uname says $(uname -s))."
  exit 2
fi

missing=()
for tool in uv bun; do
  command -v "$tool" >/dev/null 2>&1 || missing+=("$tool")
done
if [ "$(uname -s)" = "Darwin" ]; then
  for tool in swiftc log system_profiler caffeinate; do
    command -v "$tool" >/dev/null 2>&1 || missing+=("$tool")
  done
fi
if [ ${#missing[@]} -gt 0 ]; then
  echo "MAC-CHECK BLOCKED: missing ${missing[*]}. uv: https://docs.astral.sh/uv/ ; bun: https://bun.sh ; swiftc comes with: xcode-select --install"
  exit 2
fi

echo "MAC-CHECK installing the Engine's locked packages (uv sync --locked) ..."
if ! (cd engine && uv sync --locked) ; then
  echo "MAC-CHECK BLOCKED: uv sync --locked failed in engine/ (output above)."
  exit 2
fi
exec engine/.venv/bin/python scripts/mac-check/check.py "$@"
