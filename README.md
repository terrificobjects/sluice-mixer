# Sluice – KDE edition

A Voicemeeter-style strip-and-bus mixer for PipeWire, ported from the GNOME
(GTK 4) version (kept in `~/Projects/sluice-mixer-gnome`) to KDE Plasma / Qt 6.

```
 app ──▶ Virtual A1/A2/A3 ──▶ [strip fader] ──A1──▶ [bus A1] ──▶ Arctis
 mic ──▶ [hw strip fader] ──────────────────B1──▶ [bus B1] ──▶ Virtual B1 ──▶ Discord / OBS
```

## The devices

`~/.config/pipewire/pipewire.conf.d/10-sluice-virtual-devices.conf` creates:

| Device | Kind | Use |
|---|---|---|
| Virtual A1, A2, A3 | virtual outputs (`Audio/Sink`) | apps play into these |
| Virtual B1, B2, B3 | virtual inputs (`Audio/Source/Virtual`) | apps record from these |

Hardware buses A1–A5 are your real outputs (picked under *Hardware Out*).

## Choosing input/output per app (like Windows 11)

Three equivalent ways – they all set the same WirePlumber preference, which
is remembered per app:

* **Plasma audio applet** (speaker icon in the panel) → *Applications* tab →
  the device menu next to each app (playback and recording streams).
* **Sluice → Apps** button (or the tray icon → *Apps*).
* `pavucontrol` → *Playback* / *Recording* tabs.

For recording, pick **Virtual B1/B2/B3** as the app's input (e.g. Discord's
input device), and in Sluice press **B1/B2/B3** on the strips you want it to hear.

## Mixer

Same as the original: hardware input strips, virtual input strips (one per
Virtual A device), A/B route buttons, faders (-60…+12 dB; double-click or
Ctrl+click = 0 dB; scroll = fine), Mute/Solo, master section with one fader
per bus, live meters. Closing the window keeps it in the system tray; routing
runs in `sluice-engine.service` and works without the window at all.

## Install / update / remove

```bash
./install.sh
./uninstall.sh        # --purge also removes ~/.config/sluice
journalctl --user -u sluice-engine -f
```

Requires `pyside6` and `python-gobject` (pacman). The engine (`engine.py`,
`graph.py`, `common.py`) and the C meter are unchanged from the GNOME version;
`qt_gui.py` replaces `gui.py`, and the tray icon replaces the GNOME Shell
extension.
