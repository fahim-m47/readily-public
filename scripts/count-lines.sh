#!/usr/bin/env bash
# Print the size of a Readily checkout by the areas of the refactor plan's
# "What goes, what stays" table, then its test counts, and with --time the
# time the Engine and web test suites take.
#
#   scripts/count-lines.sh [--time] [CHECKOUT]
#
# CHECKOUT is any git checkout (default: this one), so the same command
# measures main before the refactor and the branch after it. Lines are
# `wc -l` of tracked files. "Web source" is tracked .ts/.tsx under src/
# without test files and .d.ts files. "Scripts" is every tracked file under
# scripts/ except the generated licence report. "Engine: other modules" is every
# tracked .py under the Engine's source that no other Engine row holds. Rust tests are counted by
# their #[test] attributes and are never timed: running them builds Tauri.
set -euo pipefail

time_tests=0
if [[ ${1:-} == --time ]]; then time_tests=1; shift; fi
root=$(cd "${1:-.}" && pwd)
cd "$root"

# lines PATHSPEC... : total lines of the tracked files matching them.
lines() {
  git ls-files -z -- "$@" | xargs -0 -r cat | wc -l
}

engine=engine/src/readily_engine
# The packages with a row of their own. "Other modules" is every .py under the
# Engine that none of them holds, nested or new, so no file goes uncounted.
named=(narration audio catalog store download storage server loading)
not_named=()
for package in "${named[@]}"; do not_named+=(":!:$engine/$package/*"); done
rows=(
  "Engine: narration|$(lines "$engine/narration/*.py")"
  "Engine: audio|$(lines "$engine/audio/*.py")"
  "Engine: catalog, store, download|$(lines "$engine/catalog/*.py" "$engine/store/*.py" "$engine/download/*.py")"
  "Engine: storage|$(lines "$engine/storage/*.py")"
  "Engine: server|$(lines "$engine/server/*.py")"
  "Engine: model loaders|$(lines "$engine/loading/*.py")"
  "Engine: other modules|$(lines "$engine/*.py" "${not_named[@]}")"
  "Engine tests|$(lines 'engine/tests/*.py' ':!:engine/tests/fixtures/*')"
  "Web source|$(lines 'src/*.ts' 'src/*.tsx' ':!:*.d.ts' ':!:*.test.ts' ':!:*.test.tsx')"
  "Web tests|$(lines 'src/*.test.ts' 'src/*.test.tsx')"
  "Rust shell, with its tests|$(lines 'src-tauri/*.rs')"
  "Scripts, hand-written|$(lines 'scripts/*' ':!:scripts/uv-third-party-notices/report.txt')"
)

total=0
for row in "${rows[@]}"; do
  printf '%-45s %8d\n' "${row%%|*}" "${row##*|}"
  total=$((total + ${row##*|}))
done
printf '%-45s %8d\n' "Total of the rows above" "$total"
echo

engine_tests=$(uv run --frozen --project engine pytest engine --collect-only -q 2>/dev/null | grep -c '::' || true)
web_tests=$(git ls-files -z -- 'src/*.test.ts' 'src/*.test.tsx' | xargs -0 -r grep -hcE '^\s*(it|test)(\.each\([^)]*\))?\(' | paste -sd+ | bc)
rust_tests=$(git ls-files -z -- 'src-tauri/*.rs' | xargs -0 -r grep -h '#\[test\]' | wc -l)
printf '%-45s %8d\n' "Engine tests (pytest, collected)" "$engine_tests"
printf '%-45s %8d\n' "Web tests (it/test calls, not expanded)" "$web_tests"
printf '%-45s %8d\n' "Rust tests (#[test] attributes)" "$rust_tests"

if (( time_tests )); then
  echo
  start=$(date +%s.%N)
  uv run --frozen --project engine pytest engine -q >/dev/null 2>&1 && status=passed || status=FAILED
  printf '%-45s %7.1fs (%s)\n' "Engine test run" "$(echo "$(date +%s.%N) - $start" | bc)" "$status"
  start=$(date +%s.%N)
  bun run test >/dev/null 2>&1 && status=passed || status=FAILED
  printf '%-45s %7.1fs (%s)\n' "Web test run (vitest)" "$(echo "$(date +%s.%N) - $start" | bc)" "$status"
fi
