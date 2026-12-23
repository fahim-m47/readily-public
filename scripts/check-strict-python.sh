#!/usr/bin/env bash
# The stricter gates for every Python file in the Engine, under two rule sets:
#   app   src and tools: basedpyright strict, the added Ruff rules, and a
#         file-length cap
#   test  tests: the rules that catch real mistakes, without the annotation
#         and style rules (see [tool.basedpyright] in pyproject.toml and
#         per-file-ignores in ruff-strict.toml)
set -uo pipefail

cd "$(dirname "$0")/../engine"

MAX_LINES=500

# Files already over the cap. Each may only shrink: lower the number as the
# file is split, and delete the entry once it is under the cap.
declare -A over_cap=(
  [src/readily_engine/catalog/manifest.py]=754
  [src/readily_engine/store/store.py]=559
)

status=0

while IFS= read -r file; do
  limit=${over_cap[$file]:-$MAX_LINES}
  lines=$(wc -l < "$file")
  if (( lines > limit )); then
    echo "$file has $lines lines; the cap is $limit." >&2
    status=1
  fi
done < <(find src tools -name '*.py' -not -path '*/__pycache__/*')

# Every suppression carries its reason on the same line, after ` -- `: each
# `noqa`, `pyright: ignore` and `type: ignore`, and the file-wide `ruff: noqa`
# and `flake8: noqa`, each one on a line that holds several. A file-wide
# `# pyright:` setting refuses any text after its value, so its reason is the
# comment line directly above it. Ruff reads `noqa` in any case, but the
# words before it and every pyright comment only in lower case, so only
# `noqa` is matched in any case.
unreasoned=$(find src tools tests -name '*.py' -not -path '*/__pycache__/*' -exec awk '
  BEGIN {
    noqa = "[nN][oO][qQ][aA]"
    suppression = "#[[:space:]]*(" noqa "|(ruff|flake8):[[:space:]]*" noqa "|(pyright|type):[[:space:]]*ignore)"
    reasoned = suppression "[^#]*[[:space:]]--[[:space:]]+[^[:space:]][^#]*"
  }
  FNR == 1 { above = "" }
  {
    rest = $0
    gsub(reasoned, "", rest)
    setting = rest ~ /#[[:space:]]*pyright:/ && above !~ /^[[:space:]]*#[[:space:]]*[^[:space:]]/
    if (rest ~ suppression || setting) print FILENAME ":" FNR ":" $0
    above = $0
  }' {} +)
if [[ -n $unreasoned ]]; then
  echo "A suppression needs a reason after ' -- ' (a file-wide '# pyright:' setting, on the comment line above it):" >&2
  echo "$unreasoned" >&2
  status=1
fi

uv run ruff check --config ruff-strict.toml src tools tests || status=1
uv run basedpyright || status=1

exit $status
