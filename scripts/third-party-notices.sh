#!/usr/bin/env bash
# Writes THIRD-PARTY-NOTICES: the licence of every package that ships inside
# a Readily build, with its text, in a fixed order.
#
#   scripts/third-party-notices.sh               # regenerate the file
#   scripts/third-party-notices.sh --check       # fail if the file is stale
#   scripts/third-party-notices.sh --check-rust  # the Rust section only, on any host
#
# Four sections: the Rust shell (cargo-about), the Engine's locked Python
# environment (pip-licenses, in the production-only venv the licence gate
# also uses), the uv binary and its statically linked crates (a vendored
# cargo-about report for the pin in scripts/prepare-bundle.sh), and the
# frontend's runtime packages (license-checker). A package that names a
# licence but ships no text for it gets the text from scripts/licence-texts,
# or fails the run. The committed file is what every build carries in its
# resources; `bun run verify` runs the check, so a dependency bump cannot
# leave it stale. Every build ships this one file, so each section is the
# union of the Apple Silicon Mac, Intel Mac and Linux trees. Generated on
# Apple Silicon, whose tree (MLX's wheels start at macOS 14) uv will not
# install from anywhere else; the other two install for their platforms from
# here.
set -euo pipefail

cd "$(dirname "$0")/.."

target=THIRD-PARTY-NOTICES
check=no
case "$#:${1:-}" in
  0:) ;;
  1:--check) check=yes ;;
  1:--check-rust) check=rust ;;
  *) echo "usage: $0 [--check | --check-rust]" >&2; exit 2 ;;
esac

# about.toml names every target the app ships for, so the Rust section
# renders the same on any host; only the rest needs Apple Silicon.
tools=(cargo)
if [[ $check != rust ]]; then
  if [[ $(uname -s) != Darwin || $(uname -m) != arm64 ]]; then
    echo "the notices start from the Apple Silicon tree; generate them on one" >&2
    exit 1
  fi
  tools+=(python3 shasum uv)
  [[ -x node_modules/.bin/license-checker ]] || { echo "run bun install first" >&2; exit 1; }
fi
for tool in "${tools[@]}"; do
  command -v "$tool" >/dev/null || { echo "$tool is not installed" >&2; exit 1; }
done
# Another cargo-about release can render the Rust section differently, and
# then the check fails on a file that is current. refresh.sh holds the pin.
# Asks `cargo about`, the binary the script runs: cargo looks in ~/.cargo/bin
# first when PATH lacks it, so `cargo-about` can be another install.
cargo_about_version=$(sed -n 's/^cargo_about_version=//p' scripts/uv-third-party-notices/refresh.sh)
found=$(cargo about --version 2>/dev/null) || found='not installed'
[[ $found == "cargo-about $cargo_about_version" ]] || {
  echo "THIRD-PARTY-NOTICES is written with cargo-about $cargo_about_version, but \`cargo about\` is $found; install it with: cargo install cargo-about --version $cargo_about_version --features cli --locked" >&2
  exit 1
}

rule=----------------------------------------------------------------------
# Prints the Rust section's body, as the file carries it.
rust_shell() {
  (cd src-tauri && cargo about generate --offline -c about.toml about.hbs)
}

if [[ $check == rust ]]; then
  out=$(mktemp)
  trap 'rm -f "$out"' EXIT
  { printf 'RUST SHELL\n%s\n\n' "$rule"; rust_shell; printf '%s\nPYTHON ENGINE\n' "$rule"; } > "$out"
  section() { sed -n '/^RUST SHELL$/,/^PYTHON ENGINE$/p' "$target"; }
  if section | cmp -s - "$out"; then
    echo "$target's Rust section is current"
    exit 0
  fi
  section | diff -u - "$out" | head -n 40 || true
  echo "$target's Rust section is stale: run scripts/third-party-notices.sh on an Apple Silicon Mac and commit the result" >&2
  exit 1
fi

render_engine=$(cat <<'PY'
import json, os, sys

# pip-licenses reports the classifier when a wheel ships no licence file.
# Only these two are supplied from scripts/licence-texts; any other name
# without a text stops the run, so a new package cannot slip in unread.
SUPPLIED = {"Apache Software License": "Apache-2.0", "MIT License": "MIT"}

def supplied(name):
    with open(os.path.join("scripts/licence-texts", name), encoding="utf-8") as f:
        return f.read().rstrip()

# One pip-licenses report per shipped tree, each package once per version
# and text any of them carries: the Intel tree pins an older onnxruntime, and
# one numpy version's wheels name different paths for the libraries they
# bundle on Linux and on a Mac.
packages = {}
for path in sys.argv[1:]:
    with open(path, encoding="utf-8") as f:
        for p in json.load(f):
            packages[p["Name"], p["Version"], p["LicenseText"], p["NoticeText"]] = p

for _, p in sorted(packages.items()):
    print(f"{p['Name']} {p['Version']} ({p['License']})")
    print()
    text = p["LicenseText"]
    if text == "UNKNOWN":
        spdx = SUPPLIED.get(p["License"])
        if spdx is None:
            sys.exit(f"{p['Name']} ships no licence file and names {p['License']}: add a case for it")
        print("The package ships no licence file; its authors name the licence above, and the text follows.")
        print()
        text = supplied(spdx)
    print(text.rstrip())
    if p["NoticeText"] != "UNKNOWN":
        print()
        print("NOTICE:")
        print(p["NoticeText"].rstrip())
    print()
    print("-" * 70)
PY
)
render_frontend=$(cat <<'PY'
import glob, json, os, re, sys

# For a package that names MIT but ships no licence file: the MIT text
# itself, so the notice the licence asks for is in the document. The
# copyright line comes from the package's SPDX file when it has one.
with open("scripts/licence-texts/MIT", encoding="utf-8") as f:
    MIT = f.read().rstrip()

def read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read().rstrip()

def licence_files(folder):
    # Licence texts, by name. An SPDX file is metadata about the licence,
    # not the licence, and a README is neither.
    found = []
    for path in sorted(glob.glob(os.path.join(folder, "*"))):
        name = os.path.basename(path).upper()
        if name.startswith(("LICENSE", "LICENCE", "COPYING")) and not name.endswith(".SPDX"):
            found.append(path)
    return found

def copyright_line(folder):
    spdx = os.path.join(folder, "LICENSE.spdx")
    if os.path.exists(spdx):
        match = re.search(r"^PackageCopyrightText:\s*(.+)$", read(spdx), re.M)
        if match:
            return f"Copyright (c) {match.group(1).strip()}"
    return None

for name, p in sorted(json.load(sys.stdin).items()):
    licences = p["licenses"]
    print(f"{name} ({licences})")
    if p.get("repository"):
        print(p["repository"])
    print()
    files = licence_files(p["path"])
    if files:
        for path in files:
            print(read(path))
            print()
    elif "MIT" in licences.split():
        print("The package ships no licence file; Readily uses it under the MIT option.")
        print()
        holder = copyright_line(p["path"])
        if holder:
            print(holder)
            print()
        print(MIT)
        print()
    else:
        sys.exit(f"{name} ships no licence file and is not MIT: add a case for it")
    print("-" * 70)
PY
)

uv_version=$(sed -n 's/^UV_VERSION=//p' scripts/prepare-bundle.sh)
[[ -n $uv_version ]] || { echo "UV_VERSION is not set in scripts/prepare-bundle.sh" >&2; exit 1; }
uv_notices=scripts/uv-third-party-notices/report.txt
[[ -f $uv_notices ]] || {
  echo "$uv_notices is missing: run scripts/uv-third-party-notices/refresh.sh" >&2
  exit 1
}
# refresh.sh records a hash of the report and what it generated the report
# from; an edited report, template, config or refresh script therefore fails
# here until the report is redone. The report is pasted in verbatim below,
# so this hash is what stands between a hand-edited crate list and the
# shipped notices.
uv_hash=$(scripts/uv-third-party-notices/report-hash.sh)
[[ $uv_hash == "$(cat scripts/uv-third-party-notices/report.hash 2>/dev/null)" ]] || {
  echo "$uv_notices does not match its recorded hash: run scripts/uv-third-party-notices/refresh.sh" >&2
  exit 1
}
uv run --quiet --no-project --python 3.12 python \
  scripts/uv-third-party-notices/validate.py \
  "$uv_notices" scripts/uv-about.toml \
  scripts/uv-third-party-notices/license-exceptions.toml src-tauri/deny.toml "$uv_version"
# Always written to a temporary file first: a generator that failed halfway
# must not leave a truncated THIRD-PARTY-NOTICES in the tree.
out=$(mktemp)
engine_reports=$(mktemp -d)
trap 'rm -rf "$out" "$engine_reports"' EXIT

{
  cat <<'HEADER'
THIRD-PARTY NOTICES

Readily is built from the open-source packages below, each under the
licence its authors chose. Their texts follow, in four sections: the Rust
shell, the Python Engine, the uv runtime that installs the Engine, and the
frontend. Generated by scripts/third-party-notices.sh; do not edit by hand.

Model weights are not listed here. Each Voice's licence is shown in the
app before it is downloaded and travels with the weights.

HEADER

  echo "$rule"
  echo "RUST SHELL"
  echo "$rule"
  echo
  rust_shell

  echo "$rule"
  echo "PYTHON ENGINE"
  echo "$rule"
  echo
  UV_PROJECT_ENVIRONMENT=.venv-licenses uv sync -q --locked --no-dev --project engine
  UV_PROJECT_ENVIRONMENT=.venv-licenses-x86_64 uv sync -q --locked --no-dev --project engine \
    --python-platform x86_64-apple-darwin
  UV_PROJECT_ENVIRONMENT=.venv-licenses-linux uv sync -q --locked --no-dev --project engine \
    --python-platform x86_64-unknown-linux-gnu
  for venv in .venv-licenses .venv-licenses-x86_64 .venv-licenses-linux; do
    uvx pip-licenses@5.5.5 --python "engine/$venv/bin/python" \
      --with-license-file --with-notice-file --no-license-path \
      --format=json --ignore-packages readily-engine \
      --output-file "$engine_reports/${venv#.}.json" >/dev/null
  done
  python3 -c "$render_engine" "$engine_reports"/*.json

  echo
  echo "$rule"
  echo "UV RUNTIME CRATES"
  echo "$rule"
  echo
  echo "uv $uv_version and its statically linked Rust dependencies"
  echo "https://github.com/astral-sh/uv/tree/$uv_version"
  echo
  cat "$uv_notices"
  echo "$rule"
  echo "FRONTEND"
  echo "$rule"
  echo
  node_modules/.bin/license-checker --production --excludePrivatePackages --json \
    | python3 -c "$render_frontend"
} > "$out"

if [[ $check == no ]]; then
  chmod 644 "$out" # mktemp made it 0600
  mv "$out" "$target"
  exit 0
fi
if [[ ! -f $target ]]; then
  echo "$target is missing: run scripts/third-party-notices.sh and commit the result" >&2
  exit 1
fi
if cmp -s "$target" "$out"; then
  echo "$target is current"
else
  # The whole diff of an eleven-thousand-line file would bury every other
  # verify lane; the first screen says which package moved.
  diff -u "$target" "$out" | head -n 40 || true
  echo "$target is stale: run scripts/third-party-notices.sh and commit the result" >&2
  exit 1
fi
