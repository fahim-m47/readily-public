#!/usr/bin/env bash
# Runs one driveb.py scenario in the VM and brings the results back to RESULTS (default scripts/vm/results).
#
#   bash scripts/vm/runb.sh LABEL --build pr2b3 --scenario models
#
# LABEL names the result folder. Everything after it goes to driveb.py. One drive at a time (flock on
# ~/rd/drive.lock, exit 75 when held), as run.sh does.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
inputs="${INPUTS:-$here/../../engine/tests/fixtures/narration}"
vm="${VM:-devtest}"
results="${RESULTS:-$here/results}"
label="$1"; shift
run="$(date +%Y%m%d-%H%M%S)-$label"
code="rd/vm-$run"
trap 'ssh "$vm" "rm -rf ~/$code" || true' EXIT
ssh "$vm" "mkdir -p ~/$code/inputs"
rsync -a --delete --exclude results --exclude __pycache__ --exclude inputs "$here/" "$vm:$code/"
rsync -a "$inputs/" "$vm:$code/inputs/"
args=$(printf ' %q' "$@")
status=0
ssh "$vm" "flock -n -E 75 ~/rd/drive.lock bash -c $(printf '%q' "mkdir -p ~/rd/results/$run && cd ~/$code && python3 driveb.py --out ~/rd/results/$run $args")" || status=$?
if [ $status -eq 75 ]; then echo "another drive holds ~/rd/drive.lock; nothing started" >&2; exit 75; fi
mkdir -p "$results"
rsync -a "$vm:rd/results/$run/" "$results/$run/"
ssh "$vm" "rm -rf ~/rd/results/$run"
echo "results: $results/$run"
exit $status
