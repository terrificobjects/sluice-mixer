#!/bin/bash
# Sluice installer for CachyOS and Arch Linux. Run it as your normal user:
#   bash sluice-installer.run
# This is a small script with the app packed at the end. To only unpack it:
#   bash sluice-installer.run --extract FOLDER
main() {
set -euo pipefail
local self tmp code=0
self="$(readlink -f "$0")"
say() { printf '%s\n' "$*"; }
fail() {
    say "$*" >&2
    if [ ! -t 2 ] && [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
        if command -v kdialog >/dev/null; then kdialog --error "$*"
        elif command -v zenity >/dev/null; then zenity --error --text "$*"; fi
    fi
    exit 1
}
unpack() { tail -n "+$PAYLOAD_LINE" "$self" | tar -xJ -C "$1"; }

if [ "${1:-}" = "--extract" ]; then
    [ -n "${2:-}" ] || fail "Use: bash $0 --extract FOLDER"
    mkdir -p "$2"; unpack "$2"; say "Unpacked to $2"; exit 0
fi
[ "$(id -u)" != 0 ] || fail "Run this as your normal user, without sudo. It asks for your password only if it needs it."
[ "$(uname -m)" = x86_64 ] || fail "This installer is for 64-bit Intel and AMD computers."
command -v pacman >/dev/null || fail "This installer is for CachyOS and Arch Linux. On other systems, use install.sh from the Sluice source."
[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] || fail "Open this from your desktop; it needs a window."
[ -S "${XDG_RUNTIME_DIR:-/nonexistent}/bus" ] || fail "Log in to your desktop normally first, then run this again."

if ! /usr/bin/python3 -I -c 'import PySide6.QtWidgets' 2>/dev/null; then
    say "The installer's window needs one package: pyside6."
    if [ -t 0 ]; then
        sudo pacman -S --needed pyside6 || fail "pyside6 was not installed. Update your system (sudo pacman -Syu), then run this again."
    else
        pkexec pacman -S --needed --noconfirm pyside6 || fail "pyside6 was not installed. Update your system (sudo pacman -Syu), then run this again."
    fi
fi
tmp="$(mktemp -d)"
[ -n "$tmp" ] || fail "Could not create a temporary folder."
# shellcheck disable=SC2064
trap "rm -rf -- '${tmp:?}'" EXIT
unpack "$tmp"
/usr/bin/env -u PYTHONPATH -u PYTHONHOME /usr/bin/python3 -B "$tmp/installer/wizard.py" || code=$?
exit $code
}
PAYLOAD_LINE=@LINE@
main "$@"
exit
