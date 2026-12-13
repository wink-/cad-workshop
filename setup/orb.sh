#!/usr/bin/env bash
# Explicitly requested NVIDIA test. No sudo, desktop installs or CPU fallback.
set -euo pipefail
cd -P "$(dirname "$0")/.."
fail() { echo "Orb check failed. $*" >&2; exit 1; }
device="${1:-CUDA}"
case "$device" in CUDA|OPTIX) ;; *) fail 'Choose CUDA or OPTIX.' ;; esac
[[ "$(uname -s)-$(uname -m)" == Linux-x86_64 ]] || fail "Use a Linux x86-64 Orb."
for bin in nvidia-smi bwrap openssl tar zstd python3; do
    command -v "$bin" >/dev/null || fail "Missing $bin."
done
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv
[[ "$(nvidia-smi --query-gpu=name --format=csv,noheader | wc -l)" -eq 1 ]] || fail "Use exactly one GPU."
bwrap --unshare-all --die-with-parent --new-session --ro-bind /usr /usr --symlink usr/lib lib --symlink usr/lib64 lib64 -- /usr/bin/true || fail "Isolated workers are unavailable."
args=()
if [[ -n "${BLENDER_DIR:-}" ]]; then
    args+=(--blender-dir "$BLENDER_DIR")
    blender="$BLENDER_DIR/blender"
else
    blender=/usr/bin/blender
fi
[[ -x "$blender" ]] || fail 'Select a verified CUDA-capable Blender build with BLENDER_DIR.'
"$blender" --version | sed -n '1p'
if [[ -d ../fixtures ]]; then args+=(--frozen ../fixtures);fi
if [[ ! -x .cad/venv/bin/python ]]; then bash setup/install.sh; fi
mkdir -p out
trial="$(mktemp -d out/orb-XXXXXXXX)"
echo "Trial directory $trial"
kit="${BAKU_KIT:-$trial/kit}"
if [[ -z "${BAKU_KIT:-}" ]];then ./cad lab fetch --output "$kit";fi
status=0
./cad lab bench --kit "$kit" --device "$device" --repeats 3 --output "$trial/results" "${args[@]}" || status=$?
if [[ -s "$trial/results/review/decision.json" ]];then
    .cad/venv/bin/python -I -m zipfile -c "$trial/orb-evidence.zip" "$trial/results"
    echo "Review $trial/results/review/index.html and $trial/orb-evidence.zip"
    if [[ "$status" -eq 2 ]];then echo "Technical run complete. Adoption pending.";exit 0;fi
fi
exit "$status"
