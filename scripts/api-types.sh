#!/usr/bin/env bash
# Render the Engine's OpenAPI document to src/engine/api.gen.ts, the webview's
# one source of wire types. With --check, write nothing and fail when the
# committed file differs from what the Engine's models produce now.
set -euo pipefail

cd "$(dirname "$0")/.."

out=src/engine/api.gen.ts
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT

uv run --project engine python engine/tools/dump_openapi.py > "$scratch/openapi.json"
bunx openapi-typescript "$scratch/openapi.json" -o "$scratch/api.gen.ts" > /dev/null

if [[ "${1:-}" == "--check" ]]; then
  if ! diff -u "$out" "$scratch/api.gen.ts"; then
    echo "$out is stale. Run scripts/api-types.sh and commit the result." >&2
    exit 1
  fi
else
  cp "$scratch/api.gen.ts" "$out"
fi
