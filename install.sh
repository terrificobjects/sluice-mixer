#!/bin/bash
# Install Sluice (KDE edition) for this user. No sudo needed.
#   ./install.sh               install or update
#   ./install.sh --no-restart  update files but leave a running engine alone
#   ./install.sh --yes         don't ask during setup (accept every step)
# Needs: python-gobject, pyside6, gcc, pipewire (all from pacman).
# On Arch and CachyOS the graphical installer is the easier route.
set -euo pipefail
NO_RESTART=0
SETUP_ARGS=()
for a in "$@"; do
    case "$a" in
        --no-restart) NO_RESTART=1 ;;
        --yes) SETUP_ARGS+=(--yes) ;;
    esac
done

SRC="$(cd "$(dirname "$0")" && pwd)"
APPDIR="$HOME/.local/share/sluice-mixer"
BINDIR="$HOME/.local/bin"
UNITDIR="$HOME/.config/systemd/user"
APPS="$HOME/.local/share/applications"
AUTOSTART="$HOME/.config/autostart"
ICONROOT="$HOME/.local/share/icons/hicolor"
say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31mError:\033[0m %s\n' "$*" >&2; exit 1; }

python3 -c 'import gi; from gi.repository import Gio, GLib' 2>/dev/null \
    || die "python-gobject missing: sudo pacman -S python-gobject"
python3 -c 'import PySide6.QtWidgets' 2>/dev/null \
    || die "PySide6 missing: sudo pacman -S pyside6"
for c in pw-dump pw-link pw-cli pw-loopback cc pkg-config systemctl; do
    command -v "$c" >/dev/null || die "'$c' not found"
done
command -v xdg-dbus-proxy >/dev/null \
    || say "xdg-dbus-proxy not found: Sluice will work, but its sandbox will have a gap"

engine_sum() {
    cat "$APPDIR"/sluice/{__init__,common,graph,api,apprules,sandbox,engine}.py "$APPDIR/bin/sluice-engine" \
        "$UNITDIR/sluice-engine.service" 2>/dev/null | sha256sum || true
}

say "Building the level-meter helper"
make -s -C "$SRC/meter"

say "Installing to $APPDIR"
OLD_SUM="$(engine_sum)"
mkdir -p "$APPDIR"/{sluice,bin,meter,data} "$BINDIR" "$UNITDIR" "$APPS" "$AUTOSTART" \
         "$ICONROOT/scalable/apps"
cp "$SRC"/sluice/*.py "$APPDIR/sluice/"
cp "$SRC"/bin/sluice "$SRC"/bin/sluice-engine "$SRC"/bin/sluice-setup \
   "$SRC"/bin/sluice-uninstall "$SRC"/bin/sluicectl "$APPDIR/bin/"
# replace, not overwrite: an open window is still running the old one
cp --remove-destination "$SRC/meter/sluice-meter" "$APPDIR/meter/"
cp -r "$SRC/data/icons" "$APPDIR/data/"
rm -rf "${APPDIR:?}/plasma"; cp -r "$SRC/plasma" "$APPDIR/"
PYTHONPATH="$APPDIR" python3 -P -m sluice.widgets install \
    "${XDG_DATA_HOME:-$HOME/.local/share}/plasma/plasmoids"
rm -f "$APPDIR/data/10-sluice-virtual-devices.conf"   # generated since 2.3
cp "$SRC/README.md" "$APPDIR/" 2>/dev/null || true
cp "$SRC/data/icons/hicolor/scalable/apps/io.sluice.Mixer.svg" "$ICONROOT/scalable/apps/"
ln -sf "$APPDIR/bin/sluice" "$BINDIR/sluice"
ln -sf "$APPDIR/bin/sluice-engine" "$BINDIR/sluice-engine"
ln -sf "$APPDIR/bin/sluice-setup" "$BINDIR/sluice-setup"
ln -sf "$APPDIR/bin/sluice-uninstall" "$BINDIR/sluice-uninstall"
ln -sf "$APPDIR/bin/sluicectl" "$BINDIR/sluicectl"
echo "Sluice app folder" > "$APPDIR/.sluice-app"
sed "s|@BINDIR@|$BINDIR|g; s|@APPDIR@|$APPDIR|g" "$SRC/data/sluice-engine.service.in" \
    > "$UNITDIR/sluice-engine.service"
sed "s|@BINDIR@|$BINDIR|g" "$SRC/data/io.sluice.Mixer.desktop.in" > "$APPS/io.sluice.Mixer.desktop"
update-desktop-database -q "$APPS" 2>/dev/null || true
command -v kbuildsycoca6 >/dev/null && kbuildsycoca6 --noincremental >/dev/null 2>&1 || true

systemctl --user daemon-reload
say "Setup for $USER (asks before each step)"
"$APPDIR/bin/sluice-setup" "${SETUP_ARGS[@]}" || true
if systemctl --user is-active -q sluice-engine.service \
        && [ "$OLD_SUM" != "$(engine_sum)" ] && [ $NO_RESTART = 0 ]; then
    say "Engine code changed; restarting it (short audio drop)"
    systemctl --user restart sluice-engine.service
fi
say "Done. Open 'Sluice' from the app menu; the tray icon starts at every login."
