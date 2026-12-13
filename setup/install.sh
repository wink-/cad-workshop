#!/usr/bin/env bash
# User-local bootstrap. Supports the Bash 3.2 shipped with macOS.
set -euo pipefail
cd -P "$(dirname "$0")/.."
fail() { echo "Setup failed: $*" >&2; exit 1; }
case "${1:-}" in
    "") offline=false ;;
    --offline) offline=true ;;
    --help|-h) echo "Usage: bash setup/install.sh [--offline]"; exit 0 ;;
    *) fail "Unknown option: $1" ;;
esac
[[ $# -le 1 ]] || fail "Unexpected arguments"
platform="$(uname -s)-$(uname -m)"
while IFS=, read -r target version digest url; do
    if [[ "$target" == "$platform" ]]; then break; fi
done < setup/uv.csv
[[ "${target:-}" == "$platform" ]] || fail "Unsupported platform $platform. See README.md."
[[ ! -L .cad && ! -L .cad/venv ]] || fail "Use a checkout without symlinks for .cad or its venv."
mkdir -p .cad
uv=".cad/uv-$version"
if [[ ! -x "$uv" ]]; then
    if command -v uv >/dev/null && [[ "$(uv --version)" == "uv $version" || "$(uv --version)" == "uv $version "* ]]; then
        uv="$(command -v uv)"
    else
        if "$offline"; then fail "uv $version isn't cached. Run setup online once."; fi
        for tool in curl unzip; do command -v "$tool" >/dev/null || fail "Install $tool first."; done
        tmp="$(mktemp -d .cad/bootstrap.XXXXXXXX)"
        trap 'rm -f "$tmp/uv.whl" "$tmp/uv"; rmdir "$tmp"' EXIT
        echo "Downloading uv $version for $platform"
        curl --fail --show-error --silent --location --retry 3 --proto '=https' "$url" -o "$tmp/uv.whl"
        if command -v sha256sum >/dev/null; then
            hash="$(sha256sum "$tmp/uv.whl")"
        else
            hash="$(shasum -a 256 "$tmp/uv.whl")"
        fi
        [[ "${hash%% *}" == "$digest" ]] || fail "uv checksum mismatch. Download discarded."
        unzip -p "$tmp/uv.whl" "uv-$version.data/scripts/uv" > "$tmp/uv"
        chmod 755 "$tmp/uv"
        mv "$tmp/uv" "$uv"
    fi
fi
unset VIRTUAL_ENV CONDA_PREFIX
export UV_PROJECT_ENVIRONMENT="$PWD/.cad/venv"
export UV_OFFLINE="$offline"
"$uv" sync --locked --no-build --no-dev --python "$(cat .python-version)"
[[ -x cad ]] || chmod u+x cad
./cad doctor --refresh-machine
