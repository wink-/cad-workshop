#!/usr/bin/env bash
# Run explicitly or via a user's scheduler. No installation, upload or messaging.
set -euo pipefail
cd -P "$(dirname "$0")/.."
store="out/tool-radar"
mkdir -p "$store"
args=()
if [[ -f "$store/latest.json" ]];then args+=(--previous "$store/latest.json");fi
run="$(mktemp -d "$store/scan-XXXXXXXX")"
code=0
./cad lab scan --online --output "$run/records" "${args[@]}" "$@" || code=$?
if [[ "$code" == 0 || "$code" == 2 ]];then
    cp "$run/records/scan.json" "$run/last-good.json"
    mv "$run/last-good.json" "$store/latest.json"
fi
exit "$code"
