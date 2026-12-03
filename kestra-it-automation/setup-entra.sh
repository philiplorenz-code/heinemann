#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
command -v az >/dev/null || { echo 'Azure CLI fehlt; bitte installieren und mit dem Testtenant anmelden.' >&2; exit 2; }
exec python3 scripts/setup_entra.py "$@"
