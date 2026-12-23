#!/usr/bin/env bash
# Runs the drive in the VM against a prepared build and brings the results back.
#
#   bash scripts/vm/run.sh BUILD [drive.py options]
#   bash scripts/vm/run.sh main --model kokoro --scope full --pass controls
#   bash scripts/vm/run.sh main --model kokoro --pass clean
#   bash scripts/vm/run.sh main --model kokoro --pass timing       # TIMING_LOG=FILE appends its JSON lines to FILE
#   bash scripts/vm/run.sh main --install kokoro
#   bash scripts/vm/run.sh selftest [EXPORT.wav ...]               # the analyser self-test, in the VM
#
# Needs: `prepare.sh CHECKOUT BUILD` has run. The inputs are the fixtures in engine/tests/fixtures/narration
# (check-text.txt, thesis.pdf, thesis-source.txt); INPUTS can name another folder with the same files. Results land in scripts/vm/results/RUN/
# (git-ignored): report.txt, recording.f32 and .times, highlights.jsonl, clicks.jsonl, results.json,
# timing.jsonl for a timing pass.
#
# One drive at a time: the app's unit name and inspector port are fixed, and a second drive would stop
# the first one's app and be heard in its recording. The VM side runs under flock on ~/rd/drive.lock and
# a drive that finds it held starts nothing and exits 75.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
inputs="${INPUTS:-$here/../../engine/tests/fixtures/narration}"
vm="${VM:-devtest}"

what="$1"; shift
run="$(date +%Y%m%d-%H%M%S)-$what"
code="rd/vm-$run"
trap 'ssh "$vm" "rm -rf ~/$code" || true' EXIT

ssh "$vm" "mkdir -p ~/$code/inputs ~/$code/ref"
rsync -a --delete --exclude results --exclude __pycache__ --exclude inputs --exclude ref "$here/" "$vm:$code/"
rsync -a "$inputs/check-text.txt" "$inputs/thesis.pdf" "$inputs/thesis-source.txt" "$vm:$code/inputs/"
locked() { ssh "$vm" "flock -n -E 75 ~/rd/drive.lock bash -c $(printf '%q' "$1")"; }

if [ "$what" = selftest ]; then
  [ $# -eq 0 ] || rsync -a "$@" "$vm:$code/ref/"
  status=0
  locked "cd ~/$code && python3 selftest.py \$(ls ref/*.wav 2>/dev/null) && python3 words.py" || status=$?
  [ $status -ne 75 ] || echo "another drive holds ~/rd/drive.lock in the VM; nothing was started" >&2
  exit $status
fi

args=$(printf ' %q' "$@")
status=0
locked "mkdir -p ~/rd/results/$run && cd ~/$code && python3 drive.py --build $what --out ~/rd/results/$run $args" || status=$?
if [ $status -eq 75 ]; then
  echo "another drive holds ~/rd/drive.lock in the VM; nothing was started" >&2
  exit 75
fi
mkdir -p "$here/results"
rsync -a "$vm:rd/results/$run/" "$here/results/$run/"
ssh "$vm" "rm -rf ~/rd/results/$run"
python3 "$here/report.py" "$here/results/$run" > "$here/results/$run/report.txt" || true
cat "$here/results/$run/report.txt"
if [ -n "${TIMING_LOG:-}" ] && [ -f "$here/results/$run/timing.jsonl" ]; then
  cat "$here/results/$run/timing.jsonl" >> "$TIMING_LOG"
fi
echo "results: $here/results/$run"
exit $status
