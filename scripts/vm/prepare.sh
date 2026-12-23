#!/usr/bin/env bash
# Builds a checkout of Readily in the Fedora test VM and keeps it beside any other build.
#
#   bash scripts/vm/prepare.sh CHECKOUT NAME [COMMIT]
#
# CHECKOUT is a git checkout on this machine (main, the PR 299 branch, PR 2, any worktree) and
# NAME is what the build is called in the VM, for example "main" or "pr299". COMMIT (default HEAD) is
# what gets built: its `git archive`, so untracked and ignored files and uncommitted changes never
# reach the VM, and the BUILD file names the full commit. The VM cannot reach this machine, so the
# archive is piped over and built there with `bun tauri build`,
# which is what a release does; the rpm it makes is unpacked, not installed, so two builds sit side
# by side and nothing in the VM's system changes:
#
#   ~/rd/src/NAME      the copied tree
#   ~/rd/builds/NAME   the unpacked rpm: usr/bin/readily plus usr/lib/Readily (the Engine's sources)
#   ~/rd/data/NAME     that build's own data folder (the app is started with XDG_DATA_HOME there)
#   ~/rd/models        Voice Models, shared by every build through a link inside each data folder
#   ~/rd/target        one Cargo target folder for all builds, so the second build is incremental
#
# Run it again for the same NAME to rebuild after a change. It needs the VM running and sudo there
# for dnf, which the test-vm skill allows. A first build takes about 7 minutes.
set -euo pipefail

checkout=$(cd "${1:?usage: prepare.sh CHECKOUT NAME [COMMIT]}" && pwd)
name=${2:?usage: prepare.sh CHECKOUT NAME [COMMIT]}
vm=${VM:-devtest}
rev=$(git -C "$checkout" rev-parse --verify "${3:-HEAD}^{commit}")

ssh "$vm" "rm -rf ~/rd/src/$name && mkdir -p ~/rd/src/$name"
git -C "$checkout" archive "$rev" | ssh "$vm" "tar -x -C ~/rd/src/$name"
ssh "$vm" bash -s -- "$name" "$rev" <<'REMOTE'
set -euo pipefail
name=$1 rev=$2
export PATH=$HOME/.cargo/bin:$HOME/.bun/bin:$HOME/.local/bin:$PATH

# System packages Tauri's WebKitGTK shell, the rpm bundler and the webview's audio need.
packages="webkit2gtk4.1-devel openssl-devel libappindicator-gtk3-devel librsvg2-devel libxdo-devel gtk3-devel gcc gcc-c++ make rpm-build dpkg ffmpeg-free gstreamer1-plugins-base gstreamer1-plugins-good unzip rsync pulseaudio-utils python3-numpy"
rpm -q $packages >/dev/null 2>&1 || sudo dnf install -y -q $packages
command -v cargo >/dev/null || curl -sSf https://sh.rustup.rs | sh -s -- -y -q --profile minimal
[ -x ~/.bun/bin/bun ] || curl -fsSL https://bun.sh/install | bash -s "bun-v1.4.0" >/dev/null
[ -x ~/.local/bin/uv ] || curl -LsSf https://astral.sh/uv/install.sh | sh >/dev/null
export PATH=$HOME/.cargo/bin:$HOME/.bun/bin:$HOME/.local/bin:$PATH

cd ~/rd/src/$name
bun install --frozen-lockfile
export CARGO_TARGET_DIR=$HOME/rd/target
rm -rf "$CARGO_TARGET_DIR"/release/bundle/rpm
bun tauri build --bundles rpm

# Unpack the rpm beside the other builds. The shell finds the Engine's sources at ../lib/Readily
# from its own binary, so an unpacked tree runs the way an installed one does.
rm -rf ~/rd/builds/$name
mkdir -p ~/rd/builds/$name ~/rd/data/$name/Readily ~/rd/models
(cd ~/rd/builds/$name && rpm2cpio "$CARGO_TARGET_DIR"/release/bundle/rpm/*.rpm | cpio -idm 2>/dev/null)
[ -e ~/rd/data/$name/Readily/models ] || ln -s ~/rd/models ~/rd/data/$name/Readily/models
echo "$name built from git archive $rev on $(date -u +%FT%TZ)" > ~/rd/builds/$name/BUILD
cat ~/rd/builds/$name/BUILD
REMOTE
