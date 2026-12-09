#!/bin/bash
# Remove Sluice (KDE edition).  --purge also deletes ~/.config/sluice
set -euo pipefail
systemctl --user disable --now sluice-engine.service 2>/dev/null || true
rm -f "$HOME/.config/systemd/user/sluice-engine.service"
systemctl --user daemon-reload
pkill -f 'python3 -m sluice.qt_gui' 2>/dev/null || true
rm -f "$HOME/.local/bin/sluice" "$HOME/.local/bin/sluice-engine" "$HOME/.local/bin/sluice-setup" \
      "$HOME/.local/share/applications/io.sluice.Mixer.desktop" \
      "$HOME/.config/autostart/io.sluice.Mixer-tray.desktop" \
      "$HOME/.local/share/icons/hicolor/scalable/apps/io.sluice.Mixer.svg"
rm -rf "$HOME/.local/share/sluice-mixer"
[ "${1:-}" = "--purge" ] && rm -rf "$HOME/.config/sluice"
echo "Sluice removed. The virtual devices stay (~/.config/pipewire/pipewire.conf.d/10-sluice-virtual-devices.conf)."
