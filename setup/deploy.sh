#!/usr/bin/env bash
# Run from the deployment kit or setup directory. The destination is a checkout.
set -eu
tool="$(cd -P "$(dirname "$0")" && pwd)/release.py"
target="${1:-cad-workshop}"
if [ "$#" -gt 1 ] || [ -z "$target" ]; then
    echo "Usage: bash deploy.sh [checkout]" >&2
    exit 1
fi
if [ ! -e "$target" ]; then
    git clone --branch v0.18.0 -- https://github.com/wink-/cad-workshop.git "$target"
    cd -P -- "$target"
    bash setup/install.sh
else
    cd -P -- "$target"
    if [ ! -f setup/install.sh ] || [ ! -e .git ]; then
        echo "Choose a new destination or a cad-workshop Git checkout." >&2
        exit 1
    fi
    if [ ! -x .cad/venv/bin/python ]; then bash setup/install.sh; fi
    .cad/venv/bin/python -I -S "$tool" update
fi
