#!/bin/bash
# Remove Sluice, wherever it was installed.  Options: --yes, --purge
set -euo pipefail
app="$(dirname "$(dirname "$(readlink -f "$HOME/.local/bin/sluice" || true)")")"
if [ ! -x "$app/bin/sluice-uninstall" ]; then
    echo "No Sluice found for $USER. If it's older than 2.3, run ./install.sh first." >&2
    exit 1
fi
exec "$app/bin/sluice-uninstall" "$@"
