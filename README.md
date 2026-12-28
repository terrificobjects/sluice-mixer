# Sluice

A Voicemeeter-style strip-and-bus audio mixer for **PipeWire** on **KDE Plasma**
(Qt 6). Route every app, mic and virtual device where you want it, with faders,
mute/solo and live meters.

```
 app ──▶ Virtual A1/A2/A3 ──▶ [strip] ──A1──▶ [bus A1] ──▶ headphones
                                     ──A2──▶ [bus A2] ──▶ speakers
 mic ──▶ [hardware strip] ──────────B1──▶ [bus B1] ──▶ Virtual B1 ──▶ Discord / OBS
```

by nissanalgaib

## Install (Arch Linux)

```bash
git clone https://github.com/terrificobjects/sluice-mixer.git
cd sluice-mixer/packaging/arch
makepkg -si
```

Then open **Sluice** from the app menu. A setup window asks before each step,
and none of them need admin rights:

1. **Create the virtual devices**: Virtual A1–A3 (outputs apps play into) and
   Virtual B1–B3 (microphones apps record from). Restarts the audio system
   once, about 2 seconds of silence.
2. **Run the routing engine** (`sluice-engine`, a systemd *user* service) now and
   at every login.
3. **Tray icon at login.**
4. **Make Virtual A1 the default output**, so app sound goes through Sluice.

Prefer the terminal? Run `sluice-setup` (or `sluice-setup --yes`).
Check with `sluice-setup --status`; undo with `sluice-setup --undo`.

Other distros: `./install.sh` installs for your user only (needs
`python-gobject`, `pyside6`, `gcc`, `pkg-config` and PipeWire development files),
then runs the same setup.

## Using it

* **Mixer tab**: hardware inputs (mics), virtual inputs (Virtual A1–A3), and the
  master section. The A/B buttons on a strip send it to buses; A buses are your
  real outputs (pick them under *Hardware Out*), B buses are the virtual mics.
* **Apps tab**: add installed apps with **Add app…** and choose each app's
  output and input. Sluice applies the choice every time the app plays or
  records, also after a reboot. When two or more windows of an app play at once
  (two browser tabs, say), each gets its own row with its own device.
  Uninstalled apps drop off the list by themselves.
* **⟳ Reset** on any strip or bus reopens its device, for when a USB interface
  goes silent. ☰ → *Reset all devices* does all of them.
* ☰ → **Reset USB…** (also in the tray menu) restarts a USB controller that
  stopped responding, for when a headset or interface is plugged in but shows as
  unplugged. It asks for your admin password (needs `polkit`). Sluice shows a
  warning by itself when it sees this happen.
* ☰ → **Settings…**: number of strips and buses, and how long a stopped
  window keeps its row.
* Only one Sluice runs at a time: opening it again brings up the window you have.
* The window follows Plasma's light or dark colour scheme.

Routing lives in the engine, so closing the window (or quitting) keeps your sound
working. ☰ → *Restart routing engine* if something looks stuck.

## Files

| What | Where |
|---|---|
| Your mixer settings | `~/.config/sluice/state.json` |
| Virtual devices | `~/.config/pipewire/pipewire.conf.d/10-sluice-virtual-devices.conf` |
| Engine log | `journalctl --user -u sluice-engine` |

## Uninstall

```bash
sluice-setup --undo        # per user: devices, engine, tray icon
sudo pacman -R sluice-mixer
```
