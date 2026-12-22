#!/usr/bin/env bash
set -euo pipefail
BASE="$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")"
if (( EUID == 0 )); then
    exec /usr/bin/python3 -I "$BASE/installer.py" "$@"
fi
exec sudo /usr/bin/python3 -I "$BASE/installer.py" "$@"
